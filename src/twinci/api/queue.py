import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import AwareDatetime

from twinci.models.events import NetBoxEvent
from twinci.models.expectations import ValidationExpectations
from twinci.models.jobs import PipelineJob, RunContext
from twinci.models.report import PipelineRun, RunStatus, ValidationReport

logger = logging.getLogger(__name__)

JobRunner = Callable[[PipelineJob], PipelineRun]


def utc_now() -> datetime:
    return datetime.now(UTC)


def new_run_id(at: datetime) -> str:
    return f"{at.astimezone(UTC):%Y%m%dt%H%M%Sz}-{uuid.uuid4().hex[:8]}"


@dataclass(frozen=True)
class SubmitResult:
    run_id: str
    coalesced: bool


@dataclass
class PendingJob:
    job: PipelineJob
    first_event_at: float
    last_event_at: float
    ready_at: float
    coalescible: bool


class JobQueue:
    def __init__(
        self,
        debounce_s: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        if debounce_s < 0:
            raise ValueError("debounce_s must be non-negative")
        self._debounce_s = debounce_s
        self._clock = clock
        self._now = now
        self._cond = threading.Condition()
        self._pending: list[PendingJob] = []
        self._runs: dict[str, PipelineRun] = {}
        self._worker: threading.Thread | None = None
        self._stopping = False

    @property
    def depth(self) -> int:
        with self._cond:
            return len(self._pending)

    def submit(self, event: NetBoxEvent, expectations: ValidationExpectations) -> SubmitResult:
        with self._cond:
            t = self._clock()
            for pending in reversed(self._pending):
                if self._can_coalesce(pending, expectations, t):
                    pending.job.trigger.append(event)
                    pending.last_event_at = t
                    pending.ready_at = max(pending.ready_at, t + self._debounce_s)
                    self._runs[pending.job.run_id] = self._queued_run(pending.job)
                    self._cond.notify_all()
                    return SubmitResult(pending.job.run_id, coalesced=True)
            created_at = self._now()
            job = PipelineJob(
                run_id=new_run_id(created_at),
                created_at=created_at,
                trigger=[event],
                context=RunContext(correlation_id=uuid.uuid4().hex),
                expectations=expectations,
            )
            self._enqueue(job, t, ready_at=t + self._debounce_s, coalescible=True)
            return SubmitResult(job.run_id, coalesced=False)

    def submit_manual(
        self,
        reason: str,
        expectations: ValidationExpectations,
        context: RunContext | None = None,
    ) -> str:
        with self._cond:
            t = self._clock()
            created_at = self._now()
            job = PipelineJob(
                run_id=new_run_id(created_at),
                created_at=created_at,
                trigger_reason=reason,
                context=context or RunContext(correlation_id=uuid.uuid4().hex),
                expectations=expectations,
            )
            self._enqueue(job, t, ready_at=t, coalescible=False)
            return job.run_id

    def _can_coalesce(
        self,
        pending: PendingJob,
        expectations: ValidationExpectations,
        now: float,
    ) -> bool:
        return (
            pending.coalescible
            and pending.job.context.scenario_id is None
            and pending.job.expectations == expectations
            and now - pending.last_event_at < self._debounce_s
        )

    def get(self, run_id: str) -> PipelineRun | None:
        with self._cond:
            run = self._runs.get(run_id)
            return None if run is None else run.model_copy(deep=True)

    def runs(self, triggered_after: AwareDatetime | None = None) -> list[PipelineRun]:
        with self._cond:
            selected = [
                run.model_copy(deep=True)
                for run in self._runs.values()
                if triggered_after is None or run.created_at >= triggered_after
            ]
        return sorted(selected, key=lambda run: (run.created_at, run.run_id))

    def pop_ready(self) -> PipelineJob | None:
        with self._cond:
            return self._pop_ready_locked()

    def complete(self, job: PipelineJob, result: PipelineRun) -> None:
        with self._cond:
            finished_at = result.finished_at or self._now()
            self._runs[job.run_id] = result.model_copy(
                update={"status": RunStatus.DONE, "finished_at": finished_at}
            )

    def fail(self, job: PipelineJob, exc: BaseException) -> None:
        detail = f"{type(exc).__name__}: {exc}"
        with self._cond:
            started_at = self._runs[job.run_id].started_at
            self._runs[job.run_id] = PipelineRun(
                **job.model_dump(),
                status=RunStatus.DONE,
                started_at=started_at,
                finished_at=self._now(),
                report=ValidationReport.error(detail),
                error=detail,
            )

    def execute(self, runner: JobRunner, job: PipelineJob) -> None:
        try:
            result = runner(job)
        except Exception as exc:
            logger.exception("run %s crashed outside the orchestrator", job.run_id)
            self.fail(job, exc)
        else:
            self.complete(job, result)

    def start_worker(self, runner: JobRunner) -> None:
        with self._cond:
            if self._worker is not None and self._worker.is_alive():
                raise RuntimeError("worker already running")
            self._stopping = False
            self._worker = threading.Thread(
                target=self._work, args=(runner,), name="twinci-worker", daemon=True
            )
            self._worker.start()

    def stop_worker(self, timeout: float | None = None) -> None:
        with self._cond:
            self._stopping = True
            worker = self._worker
            self._cond.notify_all()
        if worker is not None:
            worker.join(timeout)

    def _work(self, runner: JobRunner) -> None:
        while True:
            with self._cond:
                job = self._pop_ready_locked()
                while job is None and not self._stopping:
                    self._cond.wait(self._wait_timeout_locked())
                    job = self._pop_ready_locked()
                if job is None:
                    return
            self.execute(runner, job)

    def _enqueue(self, job: PipelineJob, t: float, *, ready_at: float, coalescible: bool) -> None:
        self._pending.append(
            PendingJob(
                job=job,
                first_event_at=t,
                last_event_at=t,
                ready_at=ready_at,
                coalescible=coalescible,
            )
        )
        self._runs[job.run_id] = self._queued_run(job)
        self._cond.notify_all()

    def _pop_ready_locked(self) -> PipelineJob | None:
        if self._stopping or not self._pending or self._clock() < self._pending[0].ready_at:
            return None
        pending = self._pending.pop(0)
        job = pending.job.model_copy(deep=True)
        self._runs[job.run_id] = PipelineRun(
            **job.model_dump(), status=RunStatus.RUNNING, started_at=self._now()
        )
        return job

    def _wait_timeout_locked(self) -> float | None:
        if not self._pending:
            return None
        return max(self._pending[0].ready_at - self._clock(), 0.01)

    @staticmethod
    def _queued_run(job: PipelineJob) -> PipelineRun:
        return PipelineRun(**job.model_dump(), status=RunStatus.QUEUED)

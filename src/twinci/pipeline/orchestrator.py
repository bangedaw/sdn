"""P4: synchronous pipeline composition, finalization and durable local results."""

import logging
import os
import re
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock

from pydantic import BaseModel

from twinci.config import Settings
from twinci.errors import ConfigurationError
from twinci.interfaces import (
    LabManager,
    LabRenderer,
    MetricsWriter,
    ProbeFactory,
    ResourceSampler,
    ResultReporter,
    TopologySource,
    Validator,
)
from twinci.models.jobs import PipelineJob
from twinci.models.lab import LabBundle, LabHandle
from twinci.models.metrics import ResourceSample, Stage, StageTiming
from twinci.models.report import (
    CleanupStatus,
    ConvergenceResult,
    PipelineRun,
    ReportingOutcome,
    ReportingStatus,
    RunStatus,
    Status,
    ValidationReport,
)
from twinci.pipeline.timing import StageTimer, utc_now

logger = logging.getLogger(__name__)


def _detail(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


def _metric_error(run: PipelineRun, label: str, exc: BaseException) -> None:
    detail = f"{label}: {_detail(exc)}"
    run.metrics_error = f"{run.metrics_error}\n{detail}" if run.metrics_error else detail
    logger.warning("run %s %s", run.run_id, detail)


class PipelineOrchestrator:
    def __init__(
        self,
        *,
        source: TopologySource,
        renderer: LabRenderer,
        lab: LabManager,
        probe_factory: ProbeFactory,
        validator: Validator,
        reporter: ResultReporter,
        sampler: ResourceSampler,
        metrics: MetricsWriter,
        settings: Settings,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self.source = source
        self.renderer = renderer
        self.lab = lab
        self.probe_factory = probe_factory
        self.validator = validator
        self.reporter = reporter
        self.sampler = sampler
        self.metrics = metrics
        self.settings = settings.model_copy(deep=True)
        self._runs_dir = settings.runs_dir.resolve()
        self._clock = clock
        self._now = now
        self._run_lock = Lock()
        self._pending_cleanup: LabHandle | LabBundle | None = None

    @property
    def pending_cleanup(self) -> LabHandle | LabBundle | None:
        with self._run_lock:
            return (
                None
                if self._pending_cleanup is None
                else self._pending_cleanup.model_copy(deep=True)
            )

    def cleanup_pending_lab(self) -> None:
        """Explicit recovery after inspecting a retained/failed-cleanup lab.

        Never called automatically: KEEP_LAB_ON_FAIL must preserve debugging
        state until the operator chooses to remove it. Failed recovery keeps
        subsequent runs blocked on this instance.
        """
        with self._run_lock:
            if self._pending_cleanup is not None:
                self.lab.destroy(self._pending_cleanup.model_copy(deep=True))
                self._pending_cleanup = None

    def _utc_now(self) -> datetime:
        stamp = self._now()
        if stamp.utcoffset() is None:
            raise ValueError("pipeline timestamp must have a timezone")
        return stamp.astimezone(UTC)

    def run(self, job: PipelineJob) -> PipelineRun:
        # Defensive serialization per instance. C7 still requires one worker
        # and one orchestrator for the host, not competing service instances.
        with self._run_lock:
            return self._run(job)

    def _run(self, job: PipelineJob) -> PipelineRun:
        run = PipelineRun(**job.model_dump(), status=RunStatus.RUNNING, started_at=self._utc_now())
        timer = StageTimer(clock=self._clock, now=self._now)
        run_dir: Path | None = None
        bundle: LabBundle | None = None
        handle: LabHandle | None = None
        convergence: ConvergenceResult | None = None
        deploy_attempted = False
        sampler_attempted = False
        try:
            wait = (run.started_at - run.created_at).total_seconds()
            if wait < 0:
                _metric_error(run, "queue_wait", ValueError("negative clock skew; timing omitted"))
            else:
                timer.record(
                    StageTiming(stage=Stage.QUEUE_WAIT, started_at=run.created_at, duration_s=wait)
                )
            key = run.run_id
            # Preserve ordinary queue IDs verbatim. Encode other opaque IDs in
            # full, reserving the prefix to keep this mapping injective.
            if re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", key) is None or key.startswith("encoded-"):
                key = "encoded-" + key.encode("utf-8").hex()
            candidate_dir = self._runs_dir / key
            candidate_dir.mkdir(parents=True, exist_ok=False)
            run_dir = candidate_dir
            if run.context.mode != "pipeline":
                raise ConfigurationError(
                    "P4 executes pipeline jobs; baselines use separate runners"
                )
            if self._pending_cleanup is not None:
                raise ConfigurationError(
                    f"lab {self._pending_cleanup.lab_name} "
                    "requires explicit cleanup before another run"
                )
            sampler_attempted = True  # stop must also handle partially failed start.
            try:
                self.sampler.start(run.run_id, timer)
            except Exception as exc:
                _metric_error(run, "sampler.start", exc)
            with timer.stage(Stage.API_FETCH):
                topo = self.source.fetch()
            with timer.stage(Stage.RENDER):
                bundle = self.renderer.render(topo, run_dir / "lab", f"twin-{key}")
            with timer.stage(Stage.LAB_DEPLOY):
                deploy_attempted = True
                run.cleanup_status = CleanupStatus.PENDING
                handle = self.lab.deploy(bundle)
            probe = self.probe_factory(handle)
            with timer.stage(Stage.BGP_CONVERGENCE):
                convergence = ConvergenceResult.model_validate(
                    self.validator.wait_converged(
                        topo,
                        probe,
                        self.settings.convergence_timeout_s,
                    ).model_dump()
                )
            with timer.stage(Stage.TEST_EXEC):
                run.report = ValidationReport.model_validate(
                    self.validator.validate(
                        topo,
                        probe,
                        convergence,
                        run.expectations.model_copy(deep=True),
                    ).model_dump()
                )
                if run.report.convergence != convergence:
                    raise ValueError("validator report does not preserve the measured convergence")
                if run.report.verdict == Status.ERROR:
                    run.error = run.report.error_detail
        except BaseException as exc:
            run.error = _detail(exc)
            run.report = ValidationReport.error(run.error, convergence=convergence)
            if not isinstance(exc, Exception):
                raise  # KeyboardInterrupt/SystemExit still pass through finalization.
        finally:
            try:
                self._report(run, timer, run_dir)
            finally:
                try:
                    self._cleanup(run, timer, bundle, handle, deploy_attempted)
                finally:
                    self._finish(run, timer, run_dir, sampler_attempted)
        return run

    def _report(self, run: PipelineRun, timer: StageTimer, run_dir: Path | None) -> None:
        run.timings = timer.timings()
        if run_dir is not None:
            self._save(run, run_dir / "report.json", run.report)
            self._save(run, run_dir / "run.json", run)
        try:
            with timer.stage(Stage.REPORT):
                outcome = self.reporter.report(run.model_copy(deep=True))
                run.reporting = ReportingOutcome.model_validate(outcome.model_dump())
                if run.reporting.status == ReportingStatus.NOT_ATTEMPTED:
                    raise ValueError("reporter returned not_attempted after report() was called")
        except BaseException as exc:
            run.reporting = ReportingOutcome(status=ReportingStatus.FAILED, errors=[_detail(exc)])
            if not isinstance(exc, Exception):
                raise
        finally:
            duration = (self._utc_now() - run.validation_started_from).total_seconds()
            if duration < 0:
                _metric_error(
                    run, "time_to_validation", ValueError("negative clock skew; value null")
                )
            else:
                run.time_to_validation_s = duration

    def _cleanup(
        self,
        run: PipelineRun,
        timer: StageTimer,
        bundle: LabBundle | None,
        handle: LabHandle | None,
        deploy_attempted: bool,
    ) -> None:
        if not deploy_attempted:
            return
        target = handle if handle is not None else bundle
        if run.should_retain_lab(self.settings.keep_lab_on_fail):
            run.cleanup_status = CleanupStatus.RETAINED
            if target is not None:
                self._pending_cleanup = target.model_copy(deep=True)
            return
        try:
            with timer.stage(Stage.TEARDOWN):
                if target is None:
                    raise RuntimeError("deploy was attempted without a cleanup target")
                self.lab.destroy(target)
            run.cleanup_status = CleanupStatus.SUCCEEDED
        except BaseException as exc:
            run.cleanup_status = CleanupStatus.FAILED
            run.cleanup_error = _detail(exc)
            if target is not None:
                self._pending_cleanup = target.model_copy(deep=True)
            if not isinstance(exc, Exception):
                raise

    def _finish(
        self,
        run: PipelineRun,
        timer: StageTimer,
        run_dir: Path | None,
        sampler_attempted: bool,
    ) -> None:
        samples: list[ResourceSample] = []
        try:
            try:
                if sampler_attempted:
                    samples = [
                        ResourceSample.model_validate(s.model_dump()) for s in self.sampler.stop()
                    ]
                    if any(sample.run_id != run.run_id for sample in samples):
                        raise ValueError("sampler returned samples belonging to another run")
            except BaseException as exc:
                samples = []
                _metric_error(run, "sampler.stop", exc)
                if not isinstance(exc, Exception):
                    raise
        finally:
            try:
                run.timings = timer.timings()
                # Writers receive completed-run snapshots, not the mutable
                # authoritative result. Final finished_at is set after writers.
                for label, write in (
                    (
                        "metrics.write_samples",
                        lambda: self.metrics.write_samples(
                            [s.model_copy(deep=True) for s in samples]
                        ),
                    ),
                    (
                        "metrics.write_timings",
                        lambda: self.metrics.write_timings(self._completed_snapshot(run)),
                    ),
                    (
                        "metrics.write_result",
                        lambda: self.metrics.write_result(
                            self._completed_snapshot(run),
                            [s.model_copy(deep=True) for s in samples],
                        ),
                    ),
                ):
                    try:
                        write()
                    except BaseException as exc:
                        _metric_error(run, label, exc)
                        if not isinstance(exc, Exception):
                            raise
            finally:
                run.status = RunStatus.DONE
                run.finished_at = self._utc_now()
                if run_dir is not None:
                    self._save(run, run_dir / "run.json", run)

    def _completed_snapshot(self, run: PipelineRun) -> PipelineRun:
        snapshot = run.model_copy(deep=True)
        snapshot.status = RunStatus.DONE
        snapshot.finished_at = self._utc_now()
        return snapshot

    @staticmethod
    def _save(run: PipelineRun, path: Path, model: BaseModel | None) -> None:
        """Atomically replace only our run's JSON file; no recursive deletion."""
        temporary: Path | None = None
        try:
            if model is None:
                raise ValueError("cannot persist a missing report")
            payload = model.model_dump_json(indent=2) + "\n"
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                dir=path.parent,
                prefix=f".{path.stem}-",
                suffix=".tmp",
                delete=False,
            ) as stream:
                temporary = Path(stream.name)
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        except Exception as exc:
            _metric_error(run, f"persistence.{path.name}", exc)
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    logger.warning("cannot remove temporary artifact %s", temporary, exc_info=True)

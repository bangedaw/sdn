"""P5 measured config baseline. ResourceSampler/MetricsWriter are supplied by M4."""

import time
from collections.abc import Callable
from datetime import UTC, datetime
from threading import Lock

from twinci.baselines.ansible import AnsibleConfigApplier, BaselineTarget
from twinci.config import Settings
from twinci.errors import BaselineError
from twinci.interfaces import LabRenderer, MetricsWriter, ResourceSampler, TopologySource
from twinci.models.jobs import PipelineJob
from twinci.models.metrics import ResourceSample, Stage
from twinci.models.report import PipelineRun, RunStatus
from twinci.pipeline.artifacts import (
    exception_detail,
    record_metrics_error,
    save_snapshot,
    storage_key,
)
from twinci.pipeline.timing import StageTimer, utc_now


class AnsibleBaselineRunner:
    def __init__(
        self,
        *,
        source: TopologySource,
        renderer: LabRenderer,
        target: BaselineTarget,
        applier: AnsibleConfigApplier,
        sampler: ResourceSampler,
        metrics: MetricsWriter,
        settings: Settings,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self.source, self.renderer, self.applier = source, renderer, applier
        self.target = BaselineTarget.model_validate(target.model_dump())
        self.sampler, self.metrics = sampler, metrics
        self._root = settings.runs_dir.resolve()
        self._clock, self._now = clock, now
        self._lock = Lock()

    def _utc_now(self) -> datetime:
        stamp = self._now()
        if stamp.utcoffset() is None:
            raise ValueError("baseline timestamp requires a timezone")
        return stamp.astimezone(UTC)

    def run(self, job: PipelineJob) -> PipelineRun:
        with self._lock:
            return self._run(job)

    def _run(self, job: PipelineJob) -> PipelineRun:
        run = PipelineRun(**job.model_dump(), status=RunStatus.RUNNING, started_at=self._utc_now())
        timer = StageTimer(clock=self._clock, now=self._now)
        root = None
        sampler_attempted = False
        try:
            if run.context.mode != "baseline_ansible":
                raise BaselineError("P5 requires context.mode=baseline_ansible")
            directory = self._root / storage_key(run.run_id)
            directory.mkdir(parents=True, exist_ok=False)
            root = directory
            sampler_attempted = True
            try:
                self.sampler.start(run.run_id, timer)
            except Exception as exc:
                record_metrics_error(run, "sampler.start", exc)
            with timer.stage(Stage.API_FETCH):
                topo = self.source.fetch()
                self.target.check_candidate(topo)
            with timer.stage(Stage.RENDER):
                bundle = self.renderer.render(topo, root / "lab", self.target.handle.lab_name)
            with timer.stage(Stage.CONFIG_APPLY):
                self.applier.apply(bundle, self.target.model_copy(deep=True), root / "ansible")
        except BaseException as exc:
            run.error = exception_detail(exc)
            if not isinstance(exc, Exception):
                raise
        finally:
            samples = []
            try:
                if sampler_attempted:
                    try:
                        samples = [
                            ResourceSample.model_validate(s.model_dump())
                            for s in self.sampler.stop()
                        ]
                        if any(s.run_id != run.run_id for s in samples):
                            raise ValueError("sampler returned samples for another run")
                    except Exception as exc:
                        samples = []
                        record_metrics_error(run, "sampler.stop", exc)
            finally:
                try:
                    run.timings = timer.timings()
                    for label, write in (
                        (
                            "metrics.write_samples",
                            lambda: self.metrics.write_samples(
                                [s.model_copy(deep=True) for s in samples]
                            ),
                        ),
                        (
                            "metrics.write_timings",
                            lambda: self.metrics.write_timings(self._snapshot(run)),
                        ),
                        (
                            "metrics.write_result",
                            lambda: self.metrics.write_result(
                                self._snapshot(run), [s.model_copy(deep=True) for s in samples]
                            ),
                        ),
                    ):
                        try:
                            write()
                        except Exception as exc:
                            record_metrics_error(run, label, exc)
                finally:
                    run.status, run.finished_at = RunStatus.DONE, self._utc_now()
                    if root is not None:
                        save_snapshot(run, root / "run.json", run)
        return run

    def _snapshot(self, run: PipelineRun) -> PipelineRun:
        snapshot = run.model_copy(deep=True)
        snapshot.status, snapshot.finished_at = RunStatus.DONE, self._utc_now()
        return snapshot

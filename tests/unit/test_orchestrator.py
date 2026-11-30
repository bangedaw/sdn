"""P4 composition with explicit test fakes; no service/lab/FRR execution."""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

from twinci.api.queue import JobQueue
from twinci.config import Settings
from twinci.errors import LabError, ProbeError
from twinci.models.events import NetBoxEvent
from twinci.models.jobs import PipelineJob, RunContext
from twinci.models.lab import LabBundle, LabHandle
from twinci.models.metrics import ResourceSample, Stage
from twinci.models.report import (
    CheckResult,
    ConvergenceResult,
    PipelineRun,
    ReportingOutcome,
    Status,
    ValidationReport,
)
from twinci.pipeline.orchestrator import PipelineOrchestrator
from twinci.synth.renderer import JinjaLabRenderer

NOW = datetime(2026, 12, 1, tzinfo=UTC)


class Clock:
    def __init__(self):
        self.value = 0

    def clock(self):
        self.value += 1
        return float(self.value)

    def now(self):
        return NOW + timedelta(seconds=self.value)


class Components:
    def __init__(self, topology, expectations, tmp_path):
        self.clock = Clock()
        self.failures = {}
        self.trace = []
        self.timer = None
        self.verdict = "PASS"
        self.converged = True
        self.reporting = ReportingOutcome(status="succeeded")
        self.source = Mock(
            fetch=Mock(side_effect=lambda: self.call("fetch", topology.model_copy(deep=True)))
        )
        self.renderer = Mock(render=Mock(side_effect=self.render))
        self.lab = Mock(
            deploy=Mock(side_effect=self.deploy), destroy=Mock(side_effect=self.destroy)
        )
        self.probe = Mock(name="test-only-probe")
        self.probe_factory = Mock(side_effect=lambda handle: self.call("probe", self.probe))
        self.validator = Mock(
            wait_converged=Mock(side_effect=self.converge),
            validate=Mock(side_effect=self.validate),
        )
        self.reporter = Mock(report=Mock(side_effect=self.report))
        self.sampler = Mock(start=Mock(side_effect=self.start), stop=Mock(side_effect=self.stop))
        self.metrics = Mock(
            write_samples=Mock(side_effect=lambda samples: self.call("samples")),
            write_timings=Mock(side_effect=lambda run: self.call("timings")),
            write_result=Mock(side_effect=lambda run, samples: self.call("result")),
        )
        self.settings = Settings(_env_file=None, runs_dir=tmp_path / "runs")
        self.job = PipelineJob(
            run_id="run-001",
            created_at=NOW - timedelta(seconds=5),
            trigger=[
                NetBoxEvent(
                    event="deleted",
                    timestamp=NOW - timedelta(seconds=10),
                    object_type="dcim.device",
                    object_id=4,
                    request_id="request-1",
                )
            ],
            trigger_reason="synthetic test",
            context=RunContext(
                correlation_id="correlation-1",
                scenario_id="CR16",
                repetition=2,
                expected_verdict="FAIL",
            ),
            expectations=expectations,
        )

    def orchestrator(self):
        return PipelineOrchestrator(
            source=self.source,
            renderer=self.renderer,
            lab=self.lab,
            probe_factory=self.probe_factory,
            validator=self.validator,
            reporter=self.reporter,
            sampler=self.sampler,
            metrics=self.metrics,
            settings=self.settings,
            now=self.clock.now,
            clock=self.clock.clock,
        )

    def call(self, name, result=None):
        self.trace.append((name, self.timer.current_stage if self.timer else None))
        if name in self.failures:
            raise self.failures[name]
        return result

    def start(self, run_id, timer):
        self.timer, self.sample_run_id = timer, run_id
        self.call("start")

    def stop(self):
        self.call("stop")
        return [
            ResourceSample(
                run_id=self.sample_run_id,
                ts=self.clock.now(),
                stage=None,
                cpu_percent=2,
                mem_used_mb=10,
                mem_percent=1,
            )
        ]

    def render(self, topo, out_dir, lab_name):
        self.call("render")
        self.bundle = LabBundle(
            lab_name=lab_name, root_dir=out_dir, topology_file=out_dir / "topology.clab.yml"
        )
        return self.bundle

    def deploy(self, bundle):
        self.call("deploy")
        self.handle = LabHandle(
            lab_name=bundle.lab_name,
            topology_file=bundle.topology_file,
            containers={"r1": "synthetic-r1"},
            deployed_at=self.clock.now(),
        )
        return self.handle

    def destroy(self, target):
        self.call("destroy")

    def converge(self, topo, probe, timeout):
        self.call("converge")
        return ConvergenceResult(
            converged=self.converged, timed_out=not self.converged, duration_s=4
        )

    def validate(self, topo, probe, convergence, expectations):
        self.call("validate")
        if self.verdict == "ERROR":
            return ValidationReport.error("synthetic validator error", convergence=convergence)
        return ValidationReport(
            verdict=self.verdict,
            convergence=convergence,
            checks=[
                CheckResult(
                    check_id="default_route", node="r2", target="0.0.0.0/0", status=self.verdict
                ),
            ],
        )

    def report(self, run):
        self.call("report")
        return self.reporting

    def saved(self):
        return PipelineRun.model_validate_json(
            (self.settings.runs_dir / self.job.run_id / "run.json").read_text(encoding="utf-8")
        )


@pytest.fixture
def components(topology, expectations, tmp_path):
    return Components(topology, expectations, tmp_path)


def test_success_stage_order_metadata_and_local_results(components):
    c = components
    run = c.orchestrator().run(c.job)
    assert [name for name, _ in c.trace] == [
        "start",
        "fetch",
        "render",
        "deploy",
        "probe",
        "converge",
        "validate",
        "report",
        "destroy",
        "stop",
        "samples",
        "timings",
        "result",
    ]
    assert [timing.stage for timing in run.timings] == [s for s in Stage if s != Stage.CONFIG_APPLY]
    assert run.timings[0].duration_s == 5
    assert all(t.duration_s == 1 for t in run.timings[1:])
    assert dict(c.trace)["render"] == Stage.RENDER
    assert dict(c.trace)["report"] == Stage.REPORT
    assert dict(c.trace)["destroy"] == Stage.TEARDOWN
    assert dict(c.trace)["stop"] is None
    assert run.report.verdict == Status.PASS
    assert run.status == "done" and run.reporting.status == "succeeded"
    assert run.cleanup_status == "succeeded" and run.metrics_error is None
    assert (
        run.time_to_validation_s < (run.finished_at - run.validation_started_from).total_seconds()
    )
    assert run.context == c.job.context and run.trigger == c.job.trigger
    assert run.expectations == c.job.expectations
    assert c.saved() == run
    assert c.renderer.render.call_args.args[2] == "twin-run-001"
    reported = c.reporter.report.call_args.args[0]
    assert reported.status == "running" and reported.finished_at is None
    assert reported.context == run.context
    assert c.metrics.write_result.call_args.args[0].status == "done"
    assert run.finished_at >= c.metrics.write_result.call_args.args[0].finished_at


@pytest.mark.parametrize(
    "component,cleanup",
    [
        ("fetch", False),
        ("render", False),
        ("deploy", True),
        ("probe", True),
        ("converge", True),
        ("validate", True),
    ],
)
def test_execution_errors_form_error_report_and_finalize(components, component, cleanup):
    c = components
    c.failures[component] = ProbeError(f"synthetic {component} failure")
    run = c.orchestrator().run(c.job)
    assert run.report.verdict == "ERROR" and component in run.error
    assert (run.report.convergence is not None) is (component == "validate")
    assert run.status == "done" and run.finished_at is not None
    assert c.reporter.report.call_count == 1 and c.sampler.stop.call_count == 1
    assert bool(c.lab.destroy.call_count) is cleanup
    assert run.cleanup_status == ("succeeded" if cleanup else "not_needed")
    if component == "deploy":
        assert c.lab.destroy.call_args.args[0] is c.bundle
    assert c.saved() == run


@pytest.mark.parametrize(
    "verdict,keep,retained",
    [
        ("PASS", False, False),
        ("PASS", True, False),
        ("FAIL", False, False),
        ("FAIL", True, True),
        ("ERROR", False, False),
        ("ERROR", True, True),
    ],
)
def test_keep_lab_policy_uses_validation_verdict(components, verdict, keep, retained):
    c = components
    c.verdict, c.settings.keep_lab_on_fail = verdict, keep
    run = c.orchestrator().run(c.job)
    assert run.report.verdict == verdict
    assert run.cleanup_status == ("retained" if retained else "succeeded")
    assert c.lab.destroy.call_count == (0 if retained else 1)
    assert (Stage.TEARDOWN in [t.stage for t in run.timings]) is not retained


def test_partial_deploy_can_be_retained_for_debugging(components):
    c = components
    c.settings.keep_lab_on_fail = True
    c.failures["deploy"] = LabError("partial deploy")
    run = c.orchestrator().run(c.job)
    assert run.report.verdict == "ERROR" and run.cleanup_status == "retained"
    c.lab.destroy.assert_not_called()
    c.sampler.stop.assert_called_once()


def test_convergence_timeout_still_runs_checks(components):
    c = components
    c.converged, c.verdict = False, "FAIL"
    run = c.orchestrator().run(c.job)
    assert run.report.verdict == "FAIL" and run.report.convergence.timed_out
    c.validator.validate.assert_called_once()
    assert run.error is None


@pytest.mark.parametrize("verdict", ["PASS", "FAIL", "ERROR"])
def test_reporter_failure_does_not_replace_verdict_or_skip_cleanup(components, verdict):
    c = components
    c.verdict = verdict
    c.failures["report"] = RuntimeError("NetBox reporting unavailable")
    run = c.orchestrator().run(c.job)
    assert run.report.verdict == verdict and run.reporting.status == "failed"
    assert "reporting unavailable" in run.reporting.errors[0]
    c.lab.destroy.assert_called_once_with(c.handle)
    assert run.cleanup_status == "succeeded"


def test_pass_still_cleans_up_when_retention_enabled_and_reporter_fails(components):
    c = components
    c.settings.keep_lab_on_fail = True
    c.failures["report"] = RuntimeError("offline")
    run = c.orchestrator().run(c.job)
    assert run.report.verdict == "PASS" and run.cleanup_status == "succeeded"


def test_primary_reporting_cleanup_and_metrics_errors_are_preserved(components):
    c = components
    c.failures.update(
        validate=ProbeError("primary"),
        report=RuntimeError("report failure"),
        destroy=LabError("destroy failure"),
        stop=RuntimeError("stop failure"),
        samples=OSError("samples failure"),
        timings=OSError("timings failure"),
        result=OSError("result failure"),
    )
    run = c.orchestrator().run(c.job)
    assert run.error == "ProbeError: primary"
    assert run.report.verdict == "ERROR" and run.report.convergence.converged
    assert run.reporting.status == "failed" and run.cleanup_status == "failed"
    assert "destroy failure" in run.cleanup_error
    assert all(
        text in run.metrics_error
        for text in (
            "stop failure",
            "samples failure",
            "timings failure",
            "result failure",
        )
    )
    assert run.status == "done" and c.saved() == run
    assert c.metrics.write_result.call_count == 1


def test_sampler_start_failure_is_telemetry_failure_and_stop_is_attempted(components):
    c = components
    c.failures["start"] = RuntimeError("thread partially started")
    run = c.orchestrator().run(c.job)
    assert run.report.verdict == "PASS"
    assert "sampler.start" in run.metrics_error
    c.sampler.stop.assert_called_once()
    c.lab.destroy.assert_called_once()


def test_foreign_resource_samples_are_not_written(components):
    c = components
    original = c.stop

    def stop():
        samples = original()
        samples[0].run_id = "another-run"
        return samples

    c.sampler.stop.side_effect = stop
    run = c.orchestrator().run(c.job)
    assert "another run" in run.metrics_error
    c.metrics.write_samples.assert_called_once_with([])
    assert c.metrics.write_result.call_args.args[1] == []


@pytest.mark.parametrize("status", ["partial", "failed"])
def test_reporting_outcome_preserves_skipped_targets(components, status):
    c = components
    c.reporting = ReportingOutcome(
        status=status, skipped_targets=["dcim.device:4"], errors=["deleted"]
    )
    run = c.orchestrator().run(c.job)
    assert run.reporting == c.reporting and run.report.verdict == "PASS"


@pytest.mark.parametrize("outcome", [None, ReportingOutcome()])
def test_missing_or_unattempted_reporter_result_is_not_success(components, outcome):
    c = components
    c.reporting = outcome
    run = c.orchestrator().run(c.job)
    assert run.reporting.status == "failed" and run.cleanup_status == "succeeded"


def test_report_is_on_disk_before_reporter_runs(components):
    c = components

    def report(run):
        root = c.settings.runs_dir / run.run_id
        data = json.loads((root / "report.json").read_text())
        assert data["verdict"] == "PASS"
        assert (
            PipelineRun.model_validate_json((root / "run.json").read_text()).context
            == c.job.context
        )
        return c.report(run)

    c.reporter.report.side_effect = report
    c.orchestrator().run(c.job)


def test_components_cannot_mutate_authoritative_metadata_or_result(components):
    c = components

    def report(run):
        run.trigger.clear()
        run.context.correlation_id = "tampered"
        run.report.verdict = "ERROR"
        return c.report(run)

    c.reporter.report.side_effect = report

    def result(run, samples):
        run.report.verdict = "ERROR"
        run.timings.clear()
        samples.clear()

    c.metrics.write_result.side_effect = result
    run = c.orchestrator().run(c.job)
    assert run.report.verdict == "PASS" and run.timings
    assert run.trigger == c.job.trigger and run.context == c.job.context
    assert c.saved() == run


def test_existing_run_directory_is_not_overwritten_or_deployed(components):
    c = components
    root = c.settings.runs_dir / c.job.run_id
    root.mkdir(parents=True)
    (root / "run.json").write_text("existing evidence")
    run = c.orchestrator().run(c.job)
    assert run.report.verdict == "ERROR"
    assert (root / "run.json").read_text() == "existing evidence"
    c.source.fetch.assert_not_called()
    c.lab.deploy.assert_not_called()
    c.lab.destroy.assert_not_called()


@pytest.mark.parametrize("run_id", ["../escape", "RUN_001", "encoded-4142"])
def test_opaque_run_ids_are_encoded_without_path_escape(components, run_id):
    c = components
    c.job.run_id = run_id
    run = c.orchestrator().run(c.job)
    key = "encoded-" + run_id.encode().hex()
    assert run.run_id == run_id
    assert (c.settings.runs_dir / key / "run.json").is_file()
    assert c.renderer.render.call_args.args[2] == f"twin-{key}"


def test_negative_wall_clock_skew_is_not_clamped_to_zero(components):
    c = components
    c.job.created_at = NOW + timedelta(days=1)
    c.job.trigger[0].timestamp = NOW + timedelta(days=1)
    run = c.orchestrator().run(c.job)
    assert Stage.QUEUE_WAIT not in [t.stage for t in run.timings]
    assert run.time_to_validation_s is None
    assert "queue_wait" in run.metrics_error and "time_to_validation" in run.metrics_error
    assert run.report.verdict == "PASS"


def test_failed_atomic_persistence_does_not_skip_reporting_or_cleanup(components, monkeypatch):
    c = components

    def denied(*args):
        raise PermissionError("synthetic disk failure")

    monkeypatch.setattr("twinci.pipeline.artifacts.os.replace", denied)
    run = c.orchestrator().run(c.job)
    assert run.report.verdict == "PASS" and "persistence" in run.metrics_error
    assert run.reporting.status == "succeeded" and run.cleanup_status == "succeeded"
    assert not list(c.settings.runs_dir.rglob("*.tmp"))


@pytest.mark.parametrize("component", ["validate", "report", "destroy"])
def test_keyboard_interrupt_propagates_after_finalization(components, component):
    c = components
    c.failures[component] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        c.orchestrator().run(c.job)
    saved = c.saved()
    assert saved.status == "done"
    c.sampler.stop.assert_called_once()
    c.lab.destroy.assert_called_once()


def test_queue_can_execute_orchestrator_without_losing_context(components):
    c = components
    queue = JobQueue(0, now=c.clock.now)
    run_id = queue.submit_manual("test integration", c.job.expectations, c.job.context)
    job = queue.pop_ready()
    queue.execute(c.orchestrator().run, job)
    run = queue.get(run_id)
    assert run.status == "done" and run.report.verdict == "PASS"
    assert run.context == c.job.context and run.trigger_reason == "test integration"


def test_baseline_mode_does_not_run_validation_pipeline(components):
    c = components
    c.job.context.mode = "baseline_ansible"
    run = c.orchestrator().run(c.job)
    assert run.report.verdict == "ERROR" and "baselines" in run.error
    c.source.fetch.assert_not_called()
    c.lab.deploy.assert_not_called()


def test_real_renderer_bundle_is_compatible_with_orchestration(components):
    c = components
    c.renderer = JinjaLabRenderer("quay.io/frrouting/frr:10.7.1")  # Synthetic image argument only.
    run = c.orchestrator().run(c.job)
    assert run.report.verdict == "PASS"
    bundle = c.lab.deploy.call_args.args[0]
    assert bundle.root_dir == c.settings.runs_dir / c.job.run_id / "lab"
    assert bundle.topology_file.is_file()
    assert len(bundle.node_dirs) == 4
    assert (bundle.node_dirs["r1"] / "frr.conf").is_file()
    c.lab.destroy.assert_called_once_with(c.handle)


def test_validator_cannot_replace_measured_convergence(components):
    c = components
    original = c.validate

    def wrong(topo, probe, convergence, expectations):
        report = original(topo, probe, convergence, expectations)
        report.convergence = ConvergenceResult(converged=False, timed_out=True, duration_s=999)
        return report

    c.validator.validate.side_effect = wrong
    run = c.orchestrator().run(c.job)
    assert run.report.verdict == "ERROR"
    assert run.report.convergence.converged
    assert "measured convergence" in run.error


def test_manual_run_uses_created_at_when_there_are_no_events(components):
    c = components
    c.job.trigger.clear()
    run = c.orchestrator().run(c.job)
    assert run.validation_started_from == c.job.created_at
    assert run.time_to_validation_s is not None
    assert run.trigger == [] and run.trigger_reason == c.job.trigger_reason


def test_final_write_failure_keeps_previous_valid_json_and_returns_diagnostic(
    components, monkeypatch
):
    import os

    c = components
    original = os.replace
    run_writes = 0

    def replace(source, destination):
        nonlocal run_writes
        if destination.name == "run.json":
            run_writes += 1
            if run_writes == 2:
                raise PermissionError("synthetic final snapshot failure")
        original(source, destination)

    monkeypatch.setattr("twinci.pipeline.artifacts.os.replace", replace)
    run = c.orchestrator().run(c.job)
    assert run.status == "done" and "final snapshot failure" in run.metrics_error
    assert c.saved().status == "running"  # Earlier snapshot stays valid; never truncated JSON.
    assert run.cleanup_status == "succeeded" and run.reporting.status == "succeeded"
    assert not list(c.settings.runs_dir.rglob("*.tmp"))


@pytest.mark.parametrize("blocked_by", ["retained", "cleanup_failed"])
def test_pending_lab_blocks_next_deploy_until_explicit_recovery(components, blocked_by):
    c = components
    if blocked_by == "retained":
        c.verdict, c.settings.keep_lab_on_fail = "FAIL", True
    else:
        c.failures["destroy"] = LabError("cleanup failed")
    pipeline = c.orchestrator()
    pipeline.run(c.job)
    assert pipeline.pending_cleanup.lab_name == "twin-run-001"
    pipeline.pending_cleanup.lab_name = "twin-unrelated"
    another = c.job.model_copy(deep=True, update={"run_id": "run-002"})
    blocked = pipeline.run(another)
    assert blocked.report.verdict == "ERROR" and "requires explicit cleanup" in blocked.error
    assert c.source.fetch.call_count == 1 and c.lab.deploy.call_count == 1
    assert pipeline.pending_cleanup.lab_name == "twin-run-001"
    c.failures.pop("destroy", None)
    pipeline.cleanup_pending_lab()
    assert pipeline.pending_cleanup is None
    c.verdict = "PASS"
    third = c.job.model_copy(deep=True, update={"run_id": "run-003"})
    assert pipeline.run(third).report.verdict == "PASS"
    assert c.lab.deploy.call_count == 2


def test_failed_recovery_keeps_pending_target(components):
    c = components
    c.failures["destroy"] = LabError("cannot clean lab")
    pipeline = c.orchestrator()
    pipeline.run(c.job)
    with pytest.raises(LabError, match="cannot clean lab"):
        pipeline.cleanup_pending_lab()
    assert pipeline.pending_cleanup.lab_name == "twin-run-001"


def test_recovery_without_pending_lab_is_noop(components):
    c = components
    pipeline = c.orchestrator()
    pipeline.cleanup_pending_lab()
    assert pipeline.pending_cleanup is None
    c.lab.destroy.assert_not_called()

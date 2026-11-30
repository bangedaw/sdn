import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from twinci.api.queue import JobQueue
from twinci.models.events import NetBoxEvent
from twinci.models.expectations import ValidationExpectations
from twinci.models.jobs import PipelineJob, RunContext
from twinci.models.lab import LabBundle
from twinci.models.report import (
    CheckResult,
    ConvergenceResult,
    PipelineRun,
    RunStatus,
    Status,
    ValidationReport,
)

T0 = datetime(2026, 12, 1, 3, 15, tzinfo=UTC)


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def now(self) -> datetime:
        return T0 + timedelta(seconds=self.t - 1000.0)

    def advance(self, seconds: float) -> None:
        self.t += seconds


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def queue(clock):
    return JobQueue(3, clock=clock, now=clock.now)


def event(object_type="ipam.ipaddress", object_id=17, request_id="req-1") -> NetBoxEvent:
    return NetBoxEvent(
        event="updated",
        timestamp=T0,
        object_type=object_type,
        object_id=object_id,
        user="operator",
        request_id=request_id,
    )


def passing_run(job: PipelineJob) -> PipelineRun:
    return PipelineRun(
        **job.model_dump(),
        status=RunStatus.DONE,
        report=ValidationReport(
            verdict=Status.PASS,
            checks=[CheckResult(check_id="bgp_established", node="r1", target="r2", status="PASS")],
            convergence=ConvergenceResult(converged=True, duration_s=4.2, timed_out=False),
        ),
    )


def test_close_events_share_one_job(queue, clock, expectations):
    first = queue.submit(event(), expectations)
    clock.advance(1)
    second = queue.submit(event("netbox_bgp.bgpsession", 3), expectations)
    assert not first.coalesced
    assert second.coalesced
    assert second.run_id == first.run_id
    assert queue.depth == 1
    run = queue.get(first.run_id)
    assert run.status == RunStatus.QUEUED
    assert [e.object_type for e in run.trigger] == ["ipam.ipaddress", "netbox_bgp.bgpsession"]


def test_run_id_is_usable_as_lab_name(queue, expectations):
    run_id = queue.submit(event(), expectations).run_id
    assert run_id.startswith("20261201t031500z-")
    LabBundle(lab_name=f"twin-{run_id}", root_dir=Path("r"), topology_file=Path("r/t.yml"))


def test_debounce_slides_with_each_coalesced_event(queue, clock, expectations):
    queue.submit(event(), expectations)
    clock.advance(2)
    queue.submit(event(object_id=18), expectations)
    clock.advance(2)
    assert queue.pop_ready() is None
    clock.advance(1)
    job = queue.pop_ready()
    assert job is not None
    assert len(job.trigger) == 2


def test_event_after_debounce_window_starts_new_job_even_if_first_is_waiting(
    queue, clock, expectations
):
    first = queue.submit(event(), expectations)
    clock.advance(3)
    second = queue.submit(event(object_id=18), expectations)
    assert not second.coalesced
    assert second.run_id != first.run_id
    assert queue.depth == 2


def test_different_expectations_are_never_merged(queue, expectations):
    other = ValidationExpectations(profile_id="no-default", require_default_route=False)
    first = queue.submit(event(), expectations)
    second = queue.submit(event(object_id=18), other)
    assert not second.coalesced
    assert second.run_id != first.run_id
    assert queue.depth == 2


def test_started_job_is_a_snapshot(queue, clock, expectations):
    first = queue.submit(event(), expectations)
    clock.advance(3)
    job = queue.pop_ready()
    assert queue.get(first.run_id).status == RunStatus.RUNNING
    later = queue.submit(event(object_id=18), expectations)
    assert not later.coalesced
    assert later.run_id != first.run_id
    assert len(job.trigger) == 1
    assert len(queue.get(first.run_id).trigger) == 1


def test_manual_run_is_ready_now_and_never_absorbs_events(queue, expectations):
    context = RunContext(
        correlation_id="exp-cr07-1", scenario_id="CR07", repetition=1, expected_verdict="FAIL"
    )
    run_id = queue.submit_manual("manual", expectations, context)
    webhook = queue.submit(event(), expectations)
    assert not webhook.coalesced
    job = queue.pop_ready()
    assert job.run_id == run_id
    assert job.trigger == []
    assert job.trigger_reason == "manual"
    assert job.context == context


def test_execute_stores_done_run(queue, clock, expectations):
    run_id = queue.submit(event(), expectations).run_id
    clock.advance(3)
    queue.execute(passing_run, queue.pop_ready())
    run = queue.get(run_id)
    assert run.status == RunStatus.DONE
    assert run.report.verdict == Status.PASS
    assert run.finished_at is not None
    assert queue.depth == 0


def test_crashing_runner_becomes_error_run(queue, clock, expectations):
    def explode(job: PipelineJob) -> PipelineRun:
        raise RuntimeError("boom")

    run_id = queue.submit(event(), expectations).run_id
    clock.advance(3)
    queue.execute(explode, queue.pop_ready())
    run = queue.get(run_id)
    assert run.status == RunStatus.DONE
    assert run.report.verdict == Status.ERROR
    assert run.error == "RuntimeError: boom"
    assert run.started_at is not None


def test_runs_filter_by_creation_time(queue, clock, expectations):
    first = queue.submit(event(), expectations).run_id
    clock.advance(10)
    second = queue.submit_manual("manual", expectations)
    assert [r.run_id for r in queue.runs()] == [first, second]
    assert [r.run_id for r in queue.runs(T0 + timedelta(seconds=5))] == [second]


def test_returned_runs_are_copies(queue, expectations):
    run_id = queue.submit(event(), expectations).run_id
    queue.get(run_id).trigger.clear()
    assert len(queue.get(run_id).trigger) == 1


def test_worker_runs_one_job_at_a_time(expectations):
    queue = JobQueue(0)
    active = 0
    peak = 0
    lock = threading.Lock()
    finished = threading.Semaphore(0)

    def runner(job: PipelineJob) -> PipelineRun:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        threading.Event().wait(0.02)
        with lock:
            active -= 1
        finished.release()
        return passing_run(job)

    queue.start_worker(runner)
    try:
        ids = [queue.submit_manual(f"manual-{i}", expectations) for i in range(3)]
        for _ in ids:
            assert finished.acquire(timeout=5)
    finally:
        queue.stop_worker(timeout=5)
    assert peak == 1
    assert all(queue.get(run_id).status == RunStatus.DONE for run_id in ids)


def test_negative_debounce_rejected():
    with pytest.raises(ValueError):
        JobQueue(-1)

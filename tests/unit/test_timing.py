from datetime import UTC, datetime, timedelta, timezone
from threading import Event, Thread

import pytest

from twinci.models.metrics import Stage, StageTiming
from twinci.pipeline.timing import StageTimer

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def test_duration_uses_monotonic_and_timestamp_is_utc():
    values = iter([10.0, 12.5])
    stamp = NOW.astimezone(timezone(timedelta(hours=7)))
    timer = StageTimer(clock=lambda: next(values), now=lambda: stamp)
    assert timer.current_stage is None
    with timer.stage("render"):
        assert timer.current_stage == Stage.RENDER
        assert timer.timings() == []
    assert timer.current_stage is None
    assert timer.timings() == [StageTiming(stage="render", started_at=NOW, duration_s=2.5)]


@pytest.mark.parametrize("exc", [RuntimeError("failure"), KeyboardInterrupt()])
def test_failed_stage_is_recorded_and_active_stage_cleared(exc):
    values = iter([20.0, 22.0])
    timer = StageTimer(clock=lambda: next(values), now=lambda: NOW)
    with pytest.raises(type(exc)):
        with timer.stage(Stage.LAB_DEPLOY):
            raise exc
    assert timer.current_stage is None
    assert timer.timings()[0].duration_s == 2


def test_nested_stage_does_not_corrupt_outer_state():
    timer = StageTimer()
    with timer.stage(Stage.RENDER):
        with pytest.raises(RuntimeError, match="overlap"):
            with timer.stage(Stage.API_FETCH):
                pytest.fail("nested stage must not be entered")
        assert timer.current_stage == Stage.RENDER
    assert [row.stage for row in timer.timings()] == [Stage.RENDER]


def test_record_and_timings_are_independent_snapshots():
    timer = StageTimer()
    timing = StageTiming(stage="queue_wait", started_at=NOW, duration_s=3)
    timer.record(timing)
    timing.duration_s = 99
    output = timer.timings()
    output[0].duration_s = 80
    output.clear()
    assert timer.timings()[0].duration_s == 3


def test_sampler_thread_can_read_active_stage():
    timer = StageTimer()
    entered, release = Event(), Event()

    def owner():
        with timer.stage(Stage.API_FETCH):
            entered.set()
            assert release.wait(2)

    worker = Thread(target=owner)
    worker.start()
    try:
        assert entered.wait(2)
        assert timer.current_stage == Stage.API_FETCH
        assert timer.timings() == []
    finally:
        release.set()
        worker.join(2)
    assert not worker.is_alive()
    assert timer.current_stage is None


def test_invalid_stage_and_naive_timestamp_rejected():
    timer = StageTimer(now=lambda: datetime(2026, 12, 1))
    with pytest.raises(ValueError, match="timezone"):
        with timer.stage(Stage.RENDER):
            pytest.fail("naive stage must not start")
    with pytest.raises(ValueError):
        with timer.stage("invalid"):
            pytest.fail("unknown stage must not start")
    assert timer.current_stage is None
    assert timer.timings() == []

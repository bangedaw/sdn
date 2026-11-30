"""P4 stage timing. StageTiming remains defined only in models.metrics."""

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import Lock

from twinci.models.metrics import Stage, StageTiming


def utc_now() -> datetime:
    return datetime.now(UTC)


class StageTimer:
    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._clock = clock
        self._now = now
        self._lock = Lock()
        self._current: Stage | None = None
        self._timings: list[StageTiming] = []

    @property
    def current_stage(self) -> Stage | None:
        with self._lock:
            return self._current

    def timings(self) -> list[StageTiming]:
        with self._lock:
            return [timing.model_copy(deep=True) for timing in self._timings]

    def record(self, timing: StageTiming) -> None:
        """Record an already completed interval, such as queue_wait."""
        snapshot = StageTiming.model_validate(timing.model_dump())
        snapshot.started_at = snapshot.started_at.astimezone(UTC)
        with self._lock:
            self._timings.append(snapshot)

    @contextmanager
    def stage(self, name: Stage | str) -> Iterator[None]:
        name = Stage(name)
        with self._lock:
            if self._current is not None:
                raise RuntimeError("stages cannot overlap or nest")
            stamp = self._now()
            if stamp.utcoffset() is None:
                raise ValueError("stage timestamp must have a timezone")
            started = self._clock()
            self._current = name
        try:
            yield
        finally:
            with self._lock:
                self._current = None
                self._timings.append(
                    StageTiming(
                        stage=name,
                        started_at=stamp.astimezone(UTC),
                        duration_s=self._clock() - started,
                    )
                )

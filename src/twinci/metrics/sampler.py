"""M4: host CPU/memory samples in a background thread, tagged with the active stage."""

import math
import threading
from datetime import UTC, datetime

import psutil

from twinci.interfaces import ActiveStageSource
from twinci.models.metrics import ResourceSample

MIB = 2**20


class PsutilSampler:
    """Implements ResourceSampler. One run at a time; stop() is always safe to call."""

    def __init__(self, interval_s: float = 0.5) -> None:
        if not math.isfinite(interval_s) or interval_s <= 0:
            raise ValueError("interval_s must be positive and finite")
        self._interval_s = interval_s
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._samples: list[ResourceSample] = []
        self._error: Exception | None = None

    def start(self, run_id: str, timer: ActiveStageSource) -> None:
        if self._thread is not None:
            raise RuntimeError("sampler already running")
        self._stop.clear()
        self._samples = []
        self._error = None
        thread = threading.Thread(
            target=self._work, args=(run_id, timer), name="twinci-sampler", daemon=True
        )
        thread.start()
        self._thread = thread

    def stop(self) -> list[ResourceSample]:
        thread, self._thread = self._thread, None
        if thread is None:
            return []
        self._stop.set()
        thread.join()
        if self._error is not None:
            raise RuntimeError(f"resource sampling failed: {self._error!r}") from self._error
        return self._samples

    def _work(self, run_id: str, timer: ActiveStageSource) -> None:
        try:
            # The first call only sets the reference point, which psutil keeps per thread.
            psutil.cpu_percent(interval=None)
            while not self._stop.wait(self._interval_s):
                memory = psutil.virtual_memory()
                self._samples.append(
                    ResourceSample(
                        run_id=run_id,
                        ts=datetime.now(UTC),
                        stage=timer.current_stage,
                        cpu_percent=psutil.cpu_percent(interval=None),
                        mem_used_mb=memory.used / MIB,
                        mem_percent=memory.percent,
                    )
                )
        except Exception as exc:
            self._error = exc

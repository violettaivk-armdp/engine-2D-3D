"""Monotonic time source and interval measurement."""

import time
from dataclasses import dataclass
from .types import ClockProtocol


class MonotonicClock:
    def now(self) -> float:
        return time.monotonic()


@dataclass(slots=True)
class Stopwatch:
    clock: ClockProtocol
    _started_at: float | None = None

    def start(self) -> "Stopwatch":
        self._started_at = self.clock.now()
        return self

    def elapsed(self) -> float:
        if self._started_at is None:
            return 0.0
        return max(0.0, self.clock.now() - self._started_at)

    def reset(self) -> float:
        elapsed = self.elapsed()
        self.start()
        return elapsed

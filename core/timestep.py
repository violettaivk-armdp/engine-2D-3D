"""Validated fixed-step and variable-step time values."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TimeStep:
    delta: float
    fixed: bool = False

    def __post_init__(self):
        if self.delta < 0 or not __import__("math").isfinite(self.delta):
            raise ValueError("delta must be finite and non-negative")

    @property
    def seconds(self) -> float:
        return self.delta

    @classmethod
    def variable(cls, delta: float) -> "TimeStep":
        return cls(delta, False)

    @classmethod
    def fixed_step(cls, delta: float) -> "TimeStep":
        if delta <= 0:
            raise ValueError("fixed step must be positive")
        return cls(delta, True)


@dataclass(slots=True)
class FixedStepAccumulator:
    step: float
    max_steps: int = 8
    accumulated: float = 0.0

    def __post_init__(self):
        if self.step <= 0 or self.max_steps < 1:
            raise ValueError("step and max_steps must be positive")

    def consume(self, frame_delta: float) -> int:
        if frame_delta < 0:
            raise ValueError("frame_delta must be non-negative")
        self.accumulated += frame_delta
        available = int(self.accumulated / self.step)
        count = min(available, self.max_steps)
        self.accumulated -= count * self.step
        if available > self.max_steps:
            self.accumulated = min(self.accumulated, self.step)
        return count

    @property
    def interpolation(self) -> float:
        return min(1.0, self.accumulated / self.step)

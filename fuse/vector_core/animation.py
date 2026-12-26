"""Small deterministic animation primitives for procedural asset parameters."""
from __future__ import annotations
from dataclasses import dataclass
from math import isfinite
from typing import Iterable


@dataclass(frozen=True, slots=True)
class Keyframe:
    time: float
    value: float
    def __post_init__(self) -> None:
        if not isfinite(self.time) or self.time < 0 or not isfinite(self.value):
            raise ValueError("keyframe time must be non-negative and time/value finite")


@dataclass(frozen=True, slots=True)
class ScalarTrack:
    """Piecewise-linear track with clamped endpoints and stable key ordering."""
    keyframes: tuple[Keyframe, ...]
    def __post_init__(self) -> None:
        if not self.keyframes:
            raise ValueError("a scalar track needs at least one keyframe")
        if tuple(sorted(self.keyframes, key=lambda frame: frame.time)) != self.keyframes:
            raise ValueError("keyframes must be sorted by time")
        if len({frame.time for frame in self.keyframes}) != len(self.keyframes):
            raise ValueError("keyframe times must be unique")
    @classmethod
    def from_pairs(cls, pairs: Iterable[tuple[float, float]]) -> "ScalarTrack":
        return cls(tuple(Keyframe(t, v) for t, v in pairs))
    def sample(self, time: float) -> float:
        if not isfinite(time):
            raise ValueError("sample time must be finite")
        if time <= self.keyframes[0].time: return self.keyframes[0].value
        if time >= self.keyframes[-1].time: return self.keyframes[-1].value
        for left, right in zip(self.keyframes, self.keyframes[1:]):
            if left.time <= time <= right.time:
                alpha = (time-left.time)/(right.time-left.time)
                return left.value + (right.value-left.value)*alpha
        raise RuntimeError("valid sample time was not bracketed by keyframes")


@dataclass(frozen=True, slots=True)
class ParameterAnimation:
    """Named scalar tracks; applying values is the generator system's responsibility."""
    tracks: tuple[tuple[str, ScalarTrack], ...]
    def __post_init__(self) -> None:
        if len({name for name, _ in self.tracks}) != len(self.tracks):
            raise ValueError("animation track names must be unique")
        if any(not name for name, _ in self.tracks):
            raise ValueError("animation track names must not be empty")
    def sample(self, time: float) -> dict[str, float]:
        return {name: track.sample(time) for name, track in self.tracks}


__all__ = ["Keyframe", "ParameterAnimation", "ScalarTrack"]

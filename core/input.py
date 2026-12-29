"""Immutable physical input snapshot shared by platform backends."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping


@dataclass(frozen=True, slots=True)
class InputSnapshot:
    keys_down: frozenset[str] = frozenset()
    mouse_buttons_down: frozenset[int] = frozenset()
    axes: Mapping[str, float] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "keys_down", frozenset(self.keys_down))
        object.__setattr__(self, "mouse_buttons_down", frozenset(self.mouse_buttons_down))
        axes = {} if self.axes is None else dict(self.axes)
        if any(not isinstance(k, str) for k in axes):
            raise ValueError("axis names must be strings")
        if any(not -1.0 <= float(v) <= 1.0 for v in axes.values()):
            raise ValueError("axis values must be in [-1, 1]")
        object.__setattr__(self, "axes", MappingProxyType({k: float(v) for k, v in axes.items()}))

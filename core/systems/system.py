"""Base contract for world-processing systems."""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Generic, TypeVar

from core.lifecycle import Lifecycle
from core.scheduler import Phase

WorldT = TypeVar("WorldT")


class System(Lifecycle, Generic[WorldT]):
    """Lifecycle-aware unit that processes one World during a frame phase."""

    def __init__(self, *, name: str | None = None, phase: Phase = Phase.UPDATE,
                 priority: int = 0, before: Iterable[str] = (),
                 after: Iterable[str] = (), enabled: bool = True):
        super().__init__()
        if name is not None and (not isinstance(name, str) or not name.strip()):
            raise ValueError("System name must be a non-empty string")
        self._name = type(self).__name__ if name is None else name
        self.phase = Phase(phase)
        self.priority = int(priority)
        self.before = self._normalize_names(before, "before")
        self.after = self._normalize_names(after, "after")
        overlap = set(self.before) & set(self.after)
        if overlap:
            raise ValueError(f"Systems cannot be both before and after: {sorted(overlap)}")
        self.enabled = bool(enabled)

    @staticmethod
    def _normalize_names(names: Iterable[str], field: str) -> tuple[str, ...]:
        result = tuple(names)
        if any(not isinstance(name, str) or not name.strip() for name in result):
            raise ValueError(f"{field} entries must be non-empty system names")
        if len(set(result)) != len(result):
            raise ValueError(f"{field} contains duplicate system names")
        return result

    @property
    def name(self) -> str:
        return self._name

    def process(self, world: WorldT, delta_time: float) -> None:
        """Apply this system's work to World; subclasses implement the operation."""
        raise NotImplementedError(f"{type(self).__name__}.process() is not implemented")

    def run(self, world: WorldT, delta_time: float) -> bool:
        if delta_time < 0:
            raise ValueError("delta_time must be non-negative")
        if not self.enabled:
            return False
        self.process(world, delta_time)
        return True

    def __repr__(self) -> str:
        return f"{type(self).__name__}(name={self.name!r}, phase={self.phase.name})"

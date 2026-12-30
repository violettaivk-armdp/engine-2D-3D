"""Graphics context lifecycle contracts shared by engine subsystems."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class GraphicsContext:
    """A generation-scoped view of the currently active graphics context."""

    generation: int
    api: Any
    display: Any


@runtime_checkable
class GraphicsContextParticipant(Protocol):
    """Subsystem contract for context loss, restoration and display changes."""

    def on_graphics_context_lost(self, context: GraphicsContext) -> None: ...

    def on_graphics_context_restored(self, context: GraphicsContext) -> None: ...

    def on_display_changed(self, context: GraphicsContext) -> None: ...


__all__ = ["GraphicsContext", "GraphicsContextParticipant"]

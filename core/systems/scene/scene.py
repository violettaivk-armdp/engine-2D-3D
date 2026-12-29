"""Scene ownership and lifecycle contract."""

from __future__ import annotations

from typing import Generic

from core.lifecycle import Lifecycle, LifecycleState
from .scene_state import SceneState
from ..system import WorldT


class Scene(Lifecycle, Generic[WorldT]):
    """Owns one World and controls its active/paused lifetime."""

    def __init__(self, world: WorldT, *, name: str | None = None) -> None:
        super().__init__()
        if world is None:
            raise ValueError("Scene requires a World instance")
        if name is not None and (not isinstance(name, str) or not name.strip()):
            raise ValueError("Scene name must be a non-empty string")
        self.world = world
        self.name = name or type(self).__name__
        self._was_activated = False

    @property
    def scene_state(self) -> SceneState:
        if self.state is LifecycleState.STARTED:
            return SceneState.ACTIVE
        if self.state in (LifecycleState.STOPPED, LifecycleState.INITIALIZED):
            return SceneState.PAUSED if self._was_activated else SceneState.CREATED
        if self.state in (LifecycleState.DISPOSING, LifecycleState.DISPOSE_FAILED,
                          LifecycleState.DISPOSED):
            return SceneState.DESTROYED
        return SceneState.CREATED

    def on_initialize(self) -> None:
        self.on_world_initialize()

    def on_start(self) -> None:
        self._was_activated = True
        self.on_activate()

    def on_stop(self) -> None:
        self.on_pause()

    def on_world_initialize(self) -> None:
        """Prepare the owned World before first activation."""

    def on_activate(self) -> None:
        """Called whenever the scene becomes active."""

    def on_pause(self) -> None:
        """Called before the scene is paused."""

    def on_dispose(self) -> None:
        """Release scene-owned world resources."""

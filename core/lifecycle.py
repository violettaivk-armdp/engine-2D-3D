"""Explicit component lifecycle state machine."""

from enum import Enum
from .errors import LifecycleError


class LifecycleState(str, Enum):
    NEW = "new"
    INITIALIZED = "initialized"
    STARTED = "started"
    STOPPED = "stopped"
    DISPOSED = "disposed"


class Lifecycle:
    def __init__(self):
        self._state = LifecycleState.NEW

    @property
    def state(self) -> LifecycleState:
        return self._state

    def initialize(self) -> None:
        self._require(LifecycleState.NEW)
        self.on_initialize()
        self._state = LifecycleState.INITIALIZED

    def start(self) -> None:
        self._require(LifecycleState.INITIALIZED, LifecycleState.STOPPED)
        self.on_start()
        self._state = LifecycleState.STARTED

    def stop(self) -> None:
        self._require(LifecycleState.STARTED)
        self.on_stop()
        self._state = LifecycleState.STOPPED

    def dispose(self) -> None:
        if self._state is LifecycleState.DISPOSED:
            return
        if self._state is LifecycleState.STARTED:
            self.stop()
        self.on_dispose()
        self._state = LifecycleState.DISPOSED

    def _require(self, *states: LifecycleState) -> None:
        if self._state not in states:
            raise LifecycleError(f"Expected state {states}, got {self._state.value}")

    def on_initialize(self) -> None: pass
    def on_start(self) -> None: pass
    def on_stop(self) -> None: pass
    def on_dispose(self) -> None: pass

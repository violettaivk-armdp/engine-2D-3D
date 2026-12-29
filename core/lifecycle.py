"""Explicit component lifecycle state machine."""

from collections.abc import Callable
from enum import Enum
from typing import Any

from .errors import LifecycleError


class LifecycleState(str, Enum):
    NEW = "new"
    INITIALIZED = "initialized"
    STARTED = "started"
    STOPPED = "stopped"
    DISPOSING = "disposing"
    DISPOSE_FAILED = "dispose_failed"
    DISPOSED = "disposed"


class Lifecycle:
    def __init__(self):
        self._state = LifecycleState.NEW
        self._dispose_resume_state = LifecycleState.STOPPED
        self._dispose_steps: set[str] = set()
        self._dispose_error: BaseException | None = None

    @property
    def state(self) -> LifecycleState:
        return self._state

    @property
    def dispose_error(self) -> BaseException | None:
        return self._dispose_error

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
        if self._state is LifecycleState.DISPOSING:
            raise LifecycleError("Lifecycle disposal is already in progress")

        if self._state is not LifecycleState.DISPOSE_FAILED:
            self._dispose_resume_state = self._state
        self._state = LifecycleState.DISPOSING
        self._dispose_error = None

        try:
            if self._dispose_resume_state is LifecycleState.STARTED:
                self.on_stop()
                self._dispose_resume_state = LifecycleState.STOPPED
            self.on_dispose()
        except BaseException as error:
            self._dispose_error = error
            self._state = LifecycleState.DISPOSE_FAILED
            raise

        self._state = LifecycleState.DISPOSED
        self._dispose_error = None

    def dispose_step(self, name: str, callback: Callable[[], Any]) -> bool:
        """Run a named cleanup step once after successful completion."""
        if self._state is not LifecycleState.DISPOSING:
            raise LifecycleError("Cleanup steps are only valid during disposal")
        if not name:
            raise ValueError("Cleanup step name must not be empty")
        if name in self._dispose_steps:
            return False
        callback()
        self._dispose_steps.add(name)
        return True

    def _require(self, *states: LifecycleState) -> None:
        if self._state not in states:
            raise LifecycleError(f"Expected state {states}, got {self._state.value}")

    def on_initialize(self) -> None: pass
    def on_start(self) -> None: pass
    def on_stop(self) -> None: pass
    def on_dispose(self) -> None: pass

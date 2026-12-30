"""Standard application composition and lifecycle for engine projects."""

from collections.abc import Callable
from time import monotonic, sleep
from typing import Any

from core.lifecycle import LifecycleState
from core.graphics_lifecycle import GraphicsContext


class EngineApplication:
    """Owns the mandatory Host -> resources -> runtime application lifecycle."""

    def __init__(
        self,
        host,
        *,
        resource_manager_factory: Callable[[Any], Any],
        runtime_factory: Callable[[Any, Any], Any],
    ) -> None:
        if not callable(resource_manager_factory):
            raise TypeError("resource_manager_factory must be callable")
        if not callable(runtime_factory):
            raise TypeError("runtime_factory must be callable")
        self.host = host
        self._resource_manager_factory = resource_manager_factory
        self._runtime_factory = runtime_factory
        self.resources = None
        self.runtime = None
        self._started = False
        self._closed = False
        self._graphics_participants = []
        self._graphics_generation = 0
        self._graphics_available = False
        self._next_frame_deadline = None

    @property
    def running(self) -> bool:
        return self._started and not self._closed and self.host.running

    def start(self) -> None:
        if self._started:
            raise RuntimeError("EngineApplication is already started")
        if self._closed:
            raise RuntimeError("EngineApplication is closed")

        try:
            self.host.start()
            self.resources = self._resource_manager_factory(self.host)
            if self.resources is None:
                raise RuntimeError("Resource manager factory returned None")
            self.runtime = self._runtime_factory(self.host, self.resources)
            if self.runtime is None:
                raise RuntimeError("Runtime factory returned None")
            self.runtime.initialize()
            self.runtime.start()
            self._started = True
            self._restore_graphics_participants()
        except BaseException as startup_error:
            errors = [startup_error]
            try:
                self._dispose_runtime()
            except BaseException as error:
                errors.append(error)
            try:
                self._close_resources()
            except BaseException as error:
                errors.append(error)
            try:
                self.host.shutdown()
            except BaseException as error:
                errors.append(error)
            self._closed = True
            if len(errors) > 1:
                raise BaseExceptionGroup("Application startup and rollback failed", errors)
            raise

    def pace(self, frames_per_second: float) -> None:
        """Apply backend-independent frame pacing without exposing SDL timing."""
        self._require_started()
        if frames_per_second <= 0:
            raise ValueError("frames_per_second must be positive")
        interval = 1.0 / float(frames_per_second)
        now = monotonic()
        deadline = self._next_frame_deadline
        if deadline is None or now - deadline > interval:
            deadline = now + interval
        else:
            remaining = deadline - now
            if remaining > 0:
                sleep(remaining)
            deadline += interval
        self._next_frame_deadline = deadline

    def poll(self):
        self._require_started()
        return self.host.poll()

    def advance(self, delta: float):
        self._require_started()
        return self.runtime.advance(delta)

    def render(self, delta: float = 0.0) -> None:
        self._require_started()
        self.runtime.render_phase(delta)

    def late(self, delta: float = 0.0) -> None:
        self._require_started()
        self.runtime.late_phase(delta)

    def present(self) -> None:
        self._require_started()
        self.host.present()


    def register_graphics_participant(self, participant) -> None:
        """Register an ordered subsystem that owns context-dependent state."""
        required = ("on_graphics_context_lost", "on_graphics_context_restored", "on_display_changed")
        if any(not callable(getattr(participant, name, None)) for name in required):
            raise TypeError("Graphics participant must implement all context lifecycle callbacks")
        if self._started:
            raise RuntimeError("Graphics participants must be registered before application start")
        if participant in self._graphics_participants:
            raise ValueError("Graphics participant is already registered")
        self._graphics_participants.append(participant)

    def graphics_context_lost(self) -> None:
        """Notify subsystems and release resources while the old context is current."""
        self._require_started()
        if not self._graphics_available:
            return
        context = self._current_graphics_context()
        errors = []
        for participant in reversed(self._graphics_participants):
            try:
                participant.on_graphics_context_lost(context)
            except BaseException as error:
                errors.append(error)
        try:
            self._close_resources()
        except BaseException as error:
            errors.append(error)
        self._graphics_available = False
        if errors:
            raise BaseExceptionGroup("Graphics context loss handling failed", errors)

    def graphics_context_restored(self) -> GraphicsContext:
        """Rebuild shared resources before restoring subsystems in dependency order."""
        self._require_started()
        if self._graphics_available:
            return self._current_graphics_context()
        resources = self._resource_manager_factory(self.host)
        if resources is None:
            raise RuntimeError("Resource manager factory returned None")
        self.resources = resources
        self._graphics_generation += 1
        context = self._current_graphics_context()
        restored = []
        try:
            for participant in self._graphics_participants:
                restored.append(participant)
                participant.on_graphics_context_restored(context)
        except BaseException as restore_error:
            errors = [restore_error]
            for participant in reversed(restored):
                try:
                    participant.on_graphics_context_lost(context)
                except BaseException as error:
                    errors.append(error)
            try:
                self._close_resources()
            except BaseException as error:
                errors.append(error)
            if len(errors) > 1:
                raise BaseExceptionGroup("Graphics restoration and rollback failed", errors)
            raise
        self._graphics_available = True
        return context

    def display_changed(self) -> None:
        """Propagate display metrics changes to active graphics subsystems."""
        self._require_started()
        if not self._graphics_available:
            return
        context = self._current_graphics_context()
        errors = []
        for participant in self._graphics_participants:
            try:
                participant.on_display_changed(context)
            except BaseException as error:
                errors.append(error)
        if errors:
            raise BaseExceptionGroup("Display change handling failed", errors)

    def _restore_graphics_participants(self) -> None:
        self._graphics_generation += 1
        context = self._current_graphics_context()
        restored = []
        try:
            for participant in self._graphics_participants:
                restored.append(participant)
                participant.on_graphics_context_restored(context)
        except BaseException as restore_error:
            errors = [restore_error]
            for participant in reversed(restored):
                try:
                    participant.on_graphics_context_lost(context)
                except BaseException as error:
                    errors.append(error)
            if len(errors) > 1:
                raise BaseExceptionGroup("Initial graphics restoration and rollback failed", errors)
            raise
        self._graphics_available = True

    def _current_graphics_context(self) -> GraphicsContext:
        return GraphicsContext(self._graphics_generation, self.host.gl(), self.host.display())

    def suspend_resources(self) -> None:
        """Compatibility alias for the complete graphics context loss transition."""
        self.graphics_context_lost()

    def recreate_resources(self):
        """Compatibility alias for complete graphics context restoration."""
        return self.graphics_context_restored()

    def close(self) -> None:
        if self._closed:
            return
        errors = []
        if self._graphics_available:
            context = self._current_graphics_context()
            for participant in reversed(self._graphics_participants):
                try:
                    participant.on_graphics_context_lost(context)
                except BaseException as error:
                    errors.append(error)
        for callback in (self._dispose_runtime, self._close_resources, self.host.shutdown):
            try:
                callback()
            except BaseException as error:
                errors.append(error)
        self._started = False
        self._graphics_available = False
        self._closed = True
        if errors:
            raise BaseExceptionGroup("Application shutdown failed", errors)

    def _dispose_runtime(self) -> None:
        runtime, self.runtime = self.runtime, None
        if runtime is not None and runtime.state is not LifecycleState.DISPOSED:
            runtime.dispose()

    def _close_resources(self) -> None:
        resources, self.resources = self.resources, None
        if resources is not None:
            resources.close()

    def _require_started(self) -> None:
        if not self._started or self._closed:
            raise RuntimeError("EngineApplication must be started before use")

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()


__all__ = ["EngineApplication"]

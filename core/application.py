"""Standard application composition and lifecycle for engine projects."""

from collections.abc import Callable
from typing import Any

from core.lifecycle import LifecycleState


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

    def suspend_resources(self) -> None:
        """Release context-bound resources while the host is entering background."""
        self._require_started()
        self._close_resources()

    def recreate_resources(self):
        """Replace context-bound resources after the host restored its graphics context."""
        self._require_started()
        self._close_resources()
        self.resources = self._resource_manager_factory(self.host)
        if self.resources is None:
            raise RuntimeError("Resource manager factory returned None")
        return self.resources

    def close(self) -> None:
        if self._closed:
            return
        errors = []
        for callback in (self._dispose_runtime, self._close_resources, self.host.shutdown):
            try:
                callback()
            except BaseException as error:
                errors.append(error)
        self._started = False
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

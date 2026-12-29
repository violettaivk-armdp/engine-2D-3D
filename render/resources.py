"""Context-aware ownership for GPU allocations."""

from collections.abc import Callable
from core.identifiers import GpuResourceId
from core.lifecycle import Lifecycle


class GpuResource(Lifecycle):
    """Owns an allocation and avoids deleting handles through a lost context."""

    def __init__(self, kind: str, release_callback: Callable[[], None], *,
                 context_id: object = None,
                 context_is_current: Callable[[object], bool] | None = None):
        super().__init__()
        self.gpu_resource_id = GpuResourceId.new(kind)
        self._release_callback = release_callback
        self._context_id = context_id
        self._context_is_current = context_is_current
        self._context_lost = False
        self.initialize()
        self.start()

    @property
    def is_valid(self) -> bool:
        if self._context_lost or self.state.value == "disposed":
            return False
        return self._context_is_current is None or bool(self._context_is_current(self._context_id))

    def mark_context_lost(self) -> None:
        """Invalidate stale driver handles without issuing GL deletion calls."""
        self._context_lost = True
        self.dispose()

    def on_dispose(self) -> None:
        if self._context_lost:
            return
        if self._context_is_current is not None and not self._context_is_current(self._context_id):
            self._context_lost = True
            return
        self._release_callback()

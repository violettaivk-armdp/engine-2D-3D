"""Lifecycle-aware ownership for GPU resources."""

from collections.abc import Callable
from core.identifiers import ResourceId
from core.lifecycle import Lifecycle


class GpuResource(Lifecycle):
    """Owns a GPU allocation and releases it exactly once."""

    def __init__(self, kind: str, release_callback: Callable[[], None]):
        super().__init__()
        self.resource_id = ResourceId.new(kind)
        self._release_callback = release_callback
        self.initialize()
        self.start()

    def on_dispose(self) -> None:
        self._release_callback()

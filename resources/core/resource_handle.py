"""Non-owning, generation-checked access to a managed resource."""

from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from .resource_manager import ResourceManager
    from .resource_id import ResourceId


class ResourceHandle:
    __slots__ = ("_manager", "resource_id", "_generation", "_released")

    def __init__(self, manager: "ResourceManager", resource_id: "ResourceId",
                 generation: int):
        self._manager = manager
        self.resource_id = resource_id
        self._generation = generation
        self._released = False

    @property
    def is_valid(self) -> bool:
        return not self._released and self._manager._is_handle_valid(
            self.resource_id, self._generation)

    @property
    def value(self) -> Any:
        if self._released:
            raise RuntimeError(f"Released resource handle: {self.resource_id}")
        return self._manager._resolve_handle(self.resource_id, self._generation)

    def get(self) -> Any:
        return self.value

    def release(self) -> bool:
        if self._released:
            return False
        self._released = True
        return self._manager.unload(self.resource_id)

    def __bool__(self) -> bool:
        return self.is_valid

    def __enter__(self):
        if not self.is_valid:
            raise RuntimeError(f"Invalid resource handle: {self.resource_id}")
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()

    def __repr__(self) -> str:
        return f"ResourceHandle({self.resource_id!s}, valid={self.is_valid})"

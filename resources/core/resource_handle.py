"""Non-owning, generation-checked access to a managed resource."""

from typing import Any, TYPE_CHECKING

from core.identifiers import ResourceObjectId

if TYPE_CHECKING:
    from .resource_manager import ResourceManager
    from .asset_id import AssetId


class ResourceHandle:
    __slots__ = ("_manager", "asset_id", "_generation", "_released")

    def __init__(self, manager: "ResourceManager", asset_id: "AssetId",
                 generation: int):
        self._manager = manager
        self.asset_id = asset_id
        self._generation = generation
        self._released = False

    @property
    def is_valid(self) -> bool:
        return not self._released and self._manager._is_handle_valid(
            self.asset_id, self._generation)

    @property
    def object_id(self) -> ResourceObjectId:
        if self._released:
            raise RuntimeError(f"Released resource handle: {self.asset_id}")
        return self._manager.object_id_of(self.asset_id, self._generation)

    @property
    def value(self) -> Any:
        if self._released:
            raise RuntimeError(f"Released resource handle: {self.asset_id}")
        return self._manager._resolve_handle(self.asset_id, self._generation)

    def get(self) -> Any:
        return self.value

    def release(self) -> bool:
        if self._released:
            return False
        try:
            result = self._manager.release_handle(self.asset_id, self._generation)
        except Exception:
            if not self._manager._is_handle_valid(self.asset_id, self._generation):
                self._released = True
            raise
        self._released = True
        return result

    def __bool__(self) -> bool:
        return self.is_valid

    def __enter__(self):
        if not self.is_valid:
            raise RuntimeError(f"Invalid resource handle: {self.asset_id}")
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()

    def __repr__(self) -> str:
        return f"ResourceHandle({self.asset_id!s}, valid={self.is_valid})"

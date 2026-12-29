"""Resource state and loaded-resource contract."""

from enum import Enum
from typing import Any, Protocol, runtime_checkable

from core.identifiers import ResourceObjectId


class ResourceState(str, Enum):
    REGISTERED = "registered"
    LOADING = "loading"
    LOADED = "loaded"
    FAILED = "failed"
    UNLOADED = "unloaded"


@runtime_checkable
class Resource(Protocol):
    def unload(self) -> None:
        """Release resource-owned data, if any."""
        ...


class ResourceRecord:
    __slots__ = (
        "asset_id", "object_id", "source", "resource_type", "state", "value",
        "error", "external_references", "dependency_references", "generation",
    )

    def __init__(self, asset_id, source, resource_type):
        self.asset_id = asset_id
        self.object_id: ResourceObjectId | None = None
        self.source = source
        self.resource_type = resource_type
        self.state = ResourceState.REGISTERED
        self.value: Any = None
        self.error: Exception | None = None
        self.external_references = 0
        self.dependency_references = 0
        self.generation = 0

    @property
    def references(self) -> int:
        return self.external_references + self.dependency_references

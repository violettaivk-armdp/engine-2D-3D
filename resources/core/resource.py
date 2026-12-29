"""Resource state and loaded-resource contract."""

from enum import Enum
from typing import Any, Protocol, runtime_checkable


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
    __slots__ = ("resource_id", "source", "resource_type", "state", "value",
                 "error", "references", "generation")

    def __init__(self, resource_id, source, resource_type):
        self.resource_id = resource_id
        self.source = source
        self.resource_type = resource_type
        self.state = ResourceState.REGISTERED
        self.value: Any = None
        self.error: Exception | None = None
        self.references = 0
        self.generation = 0

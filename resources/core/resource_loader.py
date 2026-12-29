"""Loader protocol and loader registry."""

from pathlib import Path
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class ResourceLoader(Protocol):
    resource_type: str

    def load(self, source: Path, metadata: dict[str, Any] | None = None) -> Any:
        """Load and return a resource value."""
        ...


class LoaderRegistry:
    def __init__(self):
        self._loaders: dict[str, ResourceLoader] = {}

    def register(self, loader: ResourceLoader, *, replace: bool = False) -> None:
        key = getattr(loader, "resource_type", None)
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Loader must declare a non-empty resource_type")
        if key in self._loaders and not replace:
            raise ValueError(f"Loader already registered for type: {key}")
        if not callable(getattr(loader, "load", None)):
            raise TypeError("Loader must implement load(source, metadata)")
        self._loaders[key] = loader

    def get(self, resource_type: str) -> ResourceLoader:
        try:
            return self._loaders[resource_type]
        except KeyError:
            raise KeyError(f"No loader registered for resource type: {resource_type}") from None

    def contains(self, resource_type: str) -> bool:
        return resource_type in self._loaders

"""Logical resource definition registry."""

from dataclasses import dataclass, field
from typing import Any, Iterator

from .asset_id import AssetId


@dataclass(frozen=True, slots=True)
class ResourceDefinition:
    asset_id: AssetId
    source: str
    resource_type: str
    metadata: dict[str, Any] = field(default_factory=dict)
    dependencies: tuple[AssetId, ...] = ()

    def __post_init__(self):
        if self.asset_id in self.dependencies:
            raise ValueError("A resource cannot depend on itself")
        if len(self.dependencies) != len(set(self.dependencies)):
            raise ValueError("Resource dependencies must be unique")


class ResourceRegistry:
    def __init__(self):
        self._definitions: dict[AssetId, ResourceDefinition] = {}

    def register(self, definition: ResourceDefinition, *, replace: bool = False) -> None:
        if not isinstance(definition, ResourceDefinition):
            raise TypeError("definition must be a ResourceDefinition")
        if definition.asset_id in self._definitions and not replace:
            raise ValueError(f"Resource already registered: {definition.asset_id}")
        self._definitions[definition.asset_id] = definition

    def unregister(self, asset_id: AssetId) -> ResourceDefinition:
        return self._definitions.pop(asset_id)

    def get(self, asset_id: AssetId) -> ResourceDefinition:
        try:
            return self._definitions[asset_id]
        except KeyError:
            raise KeyError(f"Unknown resource: {asset_id}") from None

    def contains(self, asset_id: AssetId) -> bool:
        return asset_id in self._definitions

    def __contains__(self, asset_id: object) -> bool:
        return asset_id in self._definitions

    def __iter__(self) -> Iterator[ResourceDefinition]:
        return iter(self._definitions.values())

    def __len__(self) -> int:
        return len(self._definitions)

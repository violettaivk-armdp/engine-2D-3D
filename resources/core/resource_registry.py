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
        self.register_many((definition,), replace=replace)

    def register_many(self, definitions, *, replace: bool = False) -> None:
        batch = tuple(definitions)
        staged = dict(self._definitions)
        batch_ids = set()
        for definition in batch:
            if not isinstance(definition, ResourceDefinition):
                raise TypeError("definition must be a ResourceDefinition")
            if definition.asset_id in batch_ids:
                raise ValueError(f"Duplicate resource in registration batch: {definition.asset_id}")
            batch_ids.add(definition.asset_id)
            if definition.asset_id in staged and not replace:
                raise ValueError(f"Resource already registered: {definition.asset_id}")
            staged[definition.asset_id] = definition
        self._definitions = staged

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

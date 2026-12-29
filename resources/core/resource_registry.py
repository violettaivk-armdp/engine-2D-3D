"""Logical resource definition registry."""

from dataclasses import dataclass, field
from typing import Any, Iterator

from .resource_id import ResourceId


@dataclass(frozen=True, slots=True)
class ResourceDefinition:
    resource_id: ResourceId
    source: str
    resource_type: str
    metadata: dict[str, Any] = field(default_factory=dict)
    dependencies: tuple[ResourceId, ...] = ()

    def __post_init__(self):
        if self.resource_id in self.dependencies:
            raise ValueError("A resource cannot depend on itself")
        if len(self.dependencies) != len(set(self.dependencies)):
            raise ValueError("Resource dependencies must be unique")


class ResourceRegistry:
    def __init__(self):
        self._definitions: dict[ResourceId, ResourceDefinition] = {}

    def register(self, definition: ResourceDefinition, *, replace: bool = False) -> None:
        if not isinstance(definition, ResourceDefinition):
            raise TypeError("definition must be a ResourceDefinition")
        if definition.resource_id in self._definitions and not replace:
            raise ValueError(f"Resource already registered: {definition.resource_id}")
        self._definitions[definition.resource_id] = definition

    def unregister(self, resource_id: ResourceId) -> ResourceDefinition:
        return self._definitions.pop(resource_id)

    def get(self, resource_id: ResourceId) -> ResourceDefinition:
        try:
            return self._definitions[resource_id]
        except KeyError:
            raise KeyError(f"Unknown resource: {resource_id}") from None

    def contains(self, resource_id: ResourceId) -> bool:
        return resource_id in self._definitions

    def __contains__(self, resource_id: object) -> bool:
        return resource_id in self._definitions

    def __iter__(self) -> Iterator[ResourceDefinition]:
        return iter(self._definitions.values())

    def __len__(self) -> int:
        return len(self._definitions)

"""Stable, typed identifiers for engine-owned objects and resources."""

from dataclasses import dataclass
from uuid import UUID, uuid4


@dataclass(frozen=True, slots=True)
class Identifier:
    """A UUID-backed identifier with a namespace-like kind."""

    value: UUID
    kind: str = "entity"

    def __post_init__(self):
        if not isinstance(self.value, UUID):
            raise TypeError("value must be uuid.UUID")
        if not self.kind or not self.kind.strip():
            raise ValueError("kind must be a non-empty string")

    @classmethod
    def new(cls, kind: str = "entity"):
        return cls(uuid4(), kind)

    @classmethod
    def parse(cls, value: str, kind: str = "entity"):
        return cls(UUID(value), kind)

    def __str__(self):
        return str(self.value)


@dataclass(frozen=True, slots=True)
class ResourceObjectId(Identifier):
    """Identity of one concrete runtime resource object."""


@dataclass(frozen=True, slots=True)
class GpuResourceId(Identifier):
    """Identity of one GPU allocation owned by the renderer."""


EntityId = Identifier
GameObjectId = Identifier

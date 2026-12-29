"""Stable logical resource identifiers, independent of storage paths."""

from dataclasses import dataclass
import re

_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


@dataclass(frozen=True, slots=True, order=True)
class ResourceId:
    namespace: str
    name: str

    def __post_init__(self):
        for field, value in (("namespace", self.namespace), ("name", self.name)):
            if not isinstance(value, str) or not _PART.fullmatch(value):
                raise ValueError(f"{field} must be a non-empty identifier segment")

    @classmethod
    def parse(cls, value: str) -> "ResourceId":
        if not isinstance(value, str) or value.count(":") != 1:
            raise ValueError("Resource ID must use 'namespace:name' format")
        namespace, name = value.split(":", 1)
        return cls(namespace, name)

    def __str__(self) -> str:
        return f"{self.namespace}:{self.name}"

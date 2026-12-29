"""Serializable project asset manifest and dependency declarations."""

from dataclasses import dataclass, field
from typing import Any, Iterable

from .asset_id import AssetId


@dataclass(frozen=True, slots=True)
class AssetEntry:
    asset_id: AssetId
    source: str
    resource_type: str
    dependencies: tuple[AssetId, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if not self.source or not isinstance(self.source, str):
            raise ValueError("Asset source must be a non-empty path")
        if not self.resource_type or not isinstance(self.resource_type, str):
            raise ValueError("Asset resource_type must be non-empty")
        if self.asset_id in self.dependencies:
            raise ValueError("An asset cannot depend on itself")


@dataclass(slots=True)
class AssetManifest:
    version: int = 1
    assets: list[AssetEntry] = field(default_factory=list)

    def __post_init__(self):
        if self.version < 1:
            raise ValueError("Manifest version must be positive")
        self.validate_unique()

    def validate_unique(self) -> None:
        ids = [entry.asset_id for entry in self.assets]
        if len(ids) != len(set(ids)):
            raise ValueError("Manifest contains duplicate resource IDs")

    def add(self, entry: AssetEntry) -> None:
        if any(item.asset_id == entry.asset_id for item in self.assets):
            raise ValueError(f"Duplicate resource ID: {entry.asset_id}")
        self.assets.append(entry)

    def get(self, asset_id: AssetId) -> AssetEntry:
        for entry in self.assets:
            if entry.asset_id == asset_id:
                return entry
        raise KeyError(f"Resource not present in manifest: {asset_id}")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AssetManifest":
        if not isinstance(data, dict):
            raise TypeError("Manifest data must be a mapping")
        entries = []
        for item in data.get("assets", []):
            entries.append(AssetEntry(
                asset_id=AssetId.parse(item["id"]),
                source=item["source"],
                resource_type=item["type"],
                dependencies=tuple(AssetId.parse(value)
                                   for value in item.get("dependencies", ())),
                metadata=dict(item.get("metadata", {})),
            ))
        return cls(version=int(data.get("version", 1)), assets=entries)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "assets": [{
                "id": str(entry.asset_id),
                "source": entry.source,
                "type": entry.resource_type,
                "dependencies": [str(value) for value in entry.dependencies],
                "metadata": dict(entry.metadata),
            } for entry in self.assets],
        }

"""Resolve logical asset sources safely inside a configured project root."""

from pathlib import Path

from .asset_manifest import AssetEntry
from .resource_id import ResourceId


class AssetResolver:
    def __init__(self, root: str | Path, *, allow_external: bool = False):
        self.root = Path(root).expanduser().resolve()
        self.allow_external = allow_external

    def resolve(self, asset: AssetEntry | str) -> Path:
        source = asset.source if isinstance(asset, AssetEntry) else asset
        if not isinstance(source, str) or not source.strip():
            raise ValueError("Asset source must be a non-empty path")
        candidate = (self.root / source).resolve()
        if not self.allow_external:
            try:
                candidate.relative_to(self.root)
            except ValueError:
                raise ValueError(f"Asset path escapes project root: {source}") from None
        return candidate

    def resolve_id(self, resource_id: ResourceId, manifest) -> Path:
        return self.resolve(manifest.get(resource_id))

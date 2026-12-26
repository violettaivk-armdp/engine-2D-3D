"""Persistent vector libraries with dependency validation and explicit migrations."""
from __future__ import annotations
import json
from pathlib import Path
from typing import Any, ClassVar, Callable, Iterable
from .asset_io import asset_from_dict, asset_to_dict
from .assets import VectorAsset

LIBRARY_FORMAT = "trueviolet.vector_library"
LIBRARY_VERSION = 1
Migration = Callable[[dict[str, Any]], dict[str, Any]]

class VectorAssetStore:
    """In-memory asset index backed by a portable JSON library document.

    Dependencies are asset IDs. Loading validates every edge and rejects missing
    references and cycles before exposing the library.
    """
    _registered_migrations: ClassVar[dict[int, Migration]] = {}

    def __init__(self) -> None:
        self._assets: dict[str, VectorAsset] = {}
        self._dependencies: dict[str, tuple[str, ...]] = {}

    @classmethod
    def register_migration(cls, from_version: int, migration: Migration) -> None:
        if from_version < 0 or from_version >= LIBRARY_VERSION:
            raise ValueError("migration source must be an older supported library version")
        if from_version in cls._registered_migrations:
            raise ValueError(f"migration already registered for version {from_version}")
        cls._registered_migrations[from_version] = migration

    def add(self, asset: VectorAsset, dependencies: Iterable[str] = ()) -> None:
        if asset.asset_id in self._assets:
            raise ValueError(f"duplicate asset id: {asset.asset_id}")
        deps = tuple(dict.fromkeys(dependencies))
        if asset.asset_id in deps:
            raise ValueError("an asset cannot depend on itself")
        self._assets[asset.asset_id] = asset
        self._dependencies[asset.asset_id] = deps
        try: self._validate_dependencies()
        except Exception:
            self._assets.pop(asset.asset_id, None); self._dependencies.pop(asset.asset_id, None); raise

    def get(self, asset_id: str) -> VectorAsset:
        try: return self._assets[asset_id]
        except KeyError as exc: raise KeyError(f"unknown vector asset: {asset_id}") from exc

    def resolve(self, asset_id: str) -> tuple[VectorAsset, ...]:
        """Return dependency-first closure, with each resource included once."""
        self._validate_dependencies(); ordered: list[VectorAsset] = []; seen: set[str] = set()
        def visit(current: str) -> None:
            if current in seen: return
            seen.add(current)
            for dep in self._dependencies.get(current, ()): visit(dep)
            ordered.append(self.get(current))
        visit(asset_id); return tuple(ordered)

    def to_dict(self) -> dict[str, Any]:
        self._validate_dependencies()
        return {"format": LIBRARY_FORMAT, "version": LIBRARY_VERSION,
                "assets": [asset_to_dict(self._assets[key]) for key in sorted(self._assets)],
                "dependencies": {key: list(self._dependencies[key]) for key in sorted(self._dependencies)}}

    def dumps(self, *, indent: int | None = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, indent=indent, allow_nan=False)

    def save(self, path: str | Path) -> None:
        target = Path(path); target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.dumps(), encoding="utf-8")

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, migrations: dict[int, Migration] | None = None) -> "VectorAssetStore":
        if data.get("format") != LIBRARY_FORMAT: raise ValueError("not a TrueViolet vector library")
        version = data.get("version")
        migration_map = dict(cls._registered_migrations)
        if migrations: migration_map.update(migrations)
        while version != LIBRARY_VERSION:
            if not isinstance(version, int) or version > LIBRARY_VERSION or version not in migration_map:
                raise ValueError(f"unsupported vector library version: {version!r}")
            data = migration_map[version](data); version = data.get("version")
        result = cls()
        for raw in data.get("assets", []):
            asset = asset_from_dict(raw)
            if asset.asset_id in result._assets: raise ValueError(f"duplicate asset id: {asset.asset_id}")
            result._assets[asset.asset_id] = asset
        raw_deps = data.get("dependencies", {})
        if not isinstance(raw_deps, dict): raise ValueError("dependencies must be an object")
        result._dependencies = {key: tuple(value) for key, value in raw_deps.items()}
        for key in result._assets: result._dependencies.setdefault(key, ())
        if set(result._dependencies) - set(result._assets): raise ValueError("dependency owner is missing from library")
        result._validate_dependencies(); return result

    @classmethod
    def loads(cls, payload: str, *, migrations: dict[int, Migration] | None = None) -> "VectorAssetStore":
        value = json.loads(payload)
        if not isinstance(value, dict): raise ValueError("vector library must be a JSON object")
        return cls.from_dict(value, migrations=migrations)

    @classmethod
    def load(cls, path: str | Path, *, migrations: dict[int, Migration] | None = None) -> "VectorAssetStore":
        return cls.loads(Path(path).read_text(encoding="utf-8"), migrations=migrations)

    def _validate_dependencies(self) -> None:
        for owner, deps in self._dependencies.items():
            for dep in deps:
                if dep not in self._assets: raise ValueError(f"missing dependency {dep!r} required by {owner!r}")
        visiting: set[str] = set(); visited: set[str] = set()
        def visit(node: str) -> None:
            if node in visiting: raise ValueError(f"cyclic vector asset dependency at {node!r}")
            if node in visited: return
            visiting.add(node)
            for dep in self._dependencies.get(node, ()): visit(dep)
            visiting.remove(node); visited.add(node)
        for node in self._assets: visit(node)

__all__ = ["LIBRARY_FORMAT", "LIBRARY_VERSION", "VectorAssetStore"]

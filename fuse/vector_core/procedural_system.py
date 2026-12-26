"""Backend-independent procedural asset registry, deterministic cache and instances."""
from __future__ import annotations
from dataclasses import dataclass
from hashlib import sha256
import json
from math import isfinite
from typing import Callable, Mapping

from .assets import VectorAsset
from .animation import ParameterAnimation
from .cache import VectorAssetCache
from .procedural import (organic_blob_asset, star_asset, crystal_asset, plant_asset, rock_asset, item_asset, environment_asset)
from .transform import Affine2D
from .deformation import CurveDeformation

Generator = Callable[..., VectorAsset]


class ProceduralAssetSystem:
    """Owns generator identity and asset reuse, never GPU resources or draw calls."""
    def __init__(self, *, cache_entries: int = 512) -> None:
        self.cache = VectorAssetCache(cache_entries)
        self._generators: dict[str, tuple[int, Generator]] = {}
        self._assets: dict[str, VectorAsset] = {}
        self.register("star", 1, star_asset)
        self.register("organic_blob", 1, organic_blob_asset)
        self.register("crystal", 1, crystal_asset)
        self.register("plant", 1, plant_asset)
        self.register("rock", 1, rock_asset)
        self.register("item", 1, item_asset)
        self.register("environment", 1, environment_asset)

    def register(self, name: str, version: int, generator: Generator) -> None:
        if not name or not name.replace("_", "").isalnum():
            raise ValueError("generator name must be a non-empty identifier")
        if not isinstance(version, int) or version < 1:
            raise ValueError("generator version must be a positive integer")
        if name in self._generators:
            raise ValueError(f"generator already registered: {name}")
        self._generators[name] = (version, generator)

    def generate(self, name: str, *, seed: int = 0, **parameters: object) -> VectorAsset:
        try:
            version, generator = self._generators[name]
        except KeyError as exc:
            raise KeyError(f"unknown procedural generator: {name}") from exc
        canonical = json.dumps(parameters, sort_keys=True, separators=(",", ":"), allow_nan=False)
        key = (name, version, seed, canonical)
        digest = sha256(f"{name}:{version}:{seed}:{canonical}".encode()).hexdigest()[:16]
        def create() -> VectorAsset:
            asset = generator(seed=seed, asset_id=f"proc.{name}.{digest}", **parameters)
            if not isinstance(asset, VectorAsset):
                raise TypeError("procedural generators must return VectorAsset")
            return asset
        asset = self.cache.get_or_create(key, create)
        self._assets[asset.asset_id] = asset
        return asset

    def get(self, asset_id: str) -> VectorAsset:
        """Resolve a generated resource for backend submission or serialization."""
        try:
            return self._assets[asset_id]
        except KeyError as exc:
            raise KeyError(f"unknown vector asset id: {asset_id}") from exc

    def generate_animated(self, name: str, *, seed: int, parameters: Mapping[str, object],
                          animation: ParameterAnimation, time: float) -> VectorAsset:
        """Regenerate from sampled scalar parameters without mutating the source asset."""
        sample = animation.sample(time)
        return self.generate(name, seed=seed, **dict(parameters), **sample)


@dataclass(frozen=True, slots=True)
class VectorInstance:
    """A draw instance references shared immutable geometry and owns only its transform."""
    asset_id: str
    transform: Affine2D = Affine2D()
    opacity: float = 1.0
    layer: int = 0
    deformation: CurveDeformation = CurveDeformation()
    def __post_init__(self) -> None:
        if not self.asset_id:
            raise ValueError("instance asset_id must not be empty")
        if not isfinite(self.opacity) or not 0.0 <= self.opacity <= 1.0:
            raise ValueError("instance opacity must be finite and in [0, 1]")


class _BatchOrderCache:
    __slots__ = ("_ordered_cache",)


@dataclass(frozen=True, slots=True)
class VectorRenderBatch(_BatchOrderCache):
    """Backend-neutral ordered instances; renderers decide how to batch GPU work."""
    instances: tuple[VectorInstance, ...]
    def __post_init__(self) -> None:
        if not isinstance(self.instances, tuple):
            object.__setattr__(self, "instances", tuple(self.instances))
    @property
    def ordered(self) -> tuple[VectorInstance, ...]:
        try:
            return self._ordered_cache
        except AttributeError:
            ordered = tuple(sorted(self.instances, key=lambda item: item.layer))
            object.__setattr__(self, "_ordered_cache", ordered)
            return ordered
    def groups(self) -> Mapping[str, tuple[VectorInstance, ...]]:
        grouped: dict[str, list[VectorInstance]] = {}
        for instance in self.ordered:
            grouped.setdefault(instance.asset_id, []).append(instance)
        return {key: tuple(value) for key, value in grouped.items()}


__all__ = ["ProceduralAssetSystem", "VectorInstance", "VectorRenderBatch"]

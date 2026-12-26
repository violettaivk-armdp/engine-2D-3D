"""Bounded CPU MSDF/MSDFA atlas baking for small instanced vector assets.

The atlas is immutable normalized-byte upload data, not a curve-geometry cache
and not a GPU resource. Upload and draw remain owned by the rendering backend.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
from types import MappingProxyType

from .assets import VectorAsset
from .primitives import Vector2
from .sdf import DistanceMode, rasterize_reference


@dataclass(frozen=True, slots=True)
class AtlasRegion:
    asset_id: str
    x: int
    y: int
    width: int
    height: int
    scale: float
    px_range: float
    mode: DistanceMode

    def __post_init__(self) -> None:
        if type(self.asset_id) is not str or not self.asset_id:
            raise ValueError("atlas region requires an asset ID")
        if any(type(value) is not int or value < 0 for value in (self.x, self.y)):
            raise ValueError("atlas region origin must be non-negative integers")
        if any(type(value) is not int or value < 1 for value in (self.width, self.height)):
            raise ValueError("atlas region dimensions must be positive integers")
        if (
            type(self.scale) not in (int, float)
            or not isfinite(self.scale)
            or self.scale <= 0
        ):
            raise ValueError("atlas region scale must be finite and positive")
        if (
            type(self.px_range) not in (int, float)
            or not isfinite(self.px_range)
            or self.px_range <= 0
        ):
            raise ValueError("atlas region px_range must be finite and positive")
        if self.mode not in ("msdf", "msdfa"):
            raise ValueError("atlas region mode must be msdf or msdfa")


@dataclass(frozen=True, slots=True)
class MSDFAtlas:
    width: int
    height: int
    channels: int
    mode: DistanceMode
    px_range: float
    values: bytes
    regions: Mapping[str, AtlasRegion]

    def __post_init__(self) -> None:
        if any(type(value) is not int or value < 1 for value in (self.width, self.height)):
            raise ValueError("atlas dimensions must be positive integers")
        if type(self.channels) is not int:
            raise ValueError("atlas channel count must be an integer")
        if (
            type(self.px_range) not in (int, float)
            or not isfinite(self.px_range)
            or self.px_range <= 0
        ):
            raise ValueError("atlas px_range must be finite and positive")
        expected_channels = 3 if self.mode == "msdf" else 4
        if self.mode not in ("msdf", "msdfa") or self.channels != expected_channels:
            raise ValueError("atlas mode and channel count disagree")
        values = bytes(self.values)
        if len(values) != self.width * self.height * self.channels:
            raise ValueError("atlas pixel buffer size mismatch")
        regions = dict(self.regions)
        for asset_id, region in regions.items():
            if (
                asset_id != region.asset_id
                or region.mode != self.mode
                or region.px_range != self.px_range
                or region.x + region.width > self.width
                or region.y + region.height > self.height
            ):
                raise ValueError("atlas region does not match its owning atlas")
        object.__setattr__(self, "values", values)
        object.__setattr__(self, "regions", MappingProxyType(regions))

    def pixel(self, x: int, y: int) -> tuple[int, ...]:
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise IndexError("atlas pixel coordinate outside bounds")
        start = (y * self.width + x) * self.channels
        return tuple(self.values[start : start + self.channels])


@dataclass(frozen=True, slots=True)
class _Entry:
    width: int
    height: int
    scale: float
    px_range: float
    mode: DistanceMode
    pixels: bytes


class MSDFAtlasBuilder:
    """Deterministic shelf packer with explicit CPU and GPU upload budgets."""

    def __init__(
        self,
        *,
        max_width: int = 1024,
        max_height: int = 1024,
        max_pixels: int = 1024 * 1024,
        max_asset_pixels: int = 65536,
        max_assets: int = 256,
        padding: int = 2,
    ) -> None:
        for name, value, minimum in (
            ("max_width", max_width, 1),
            ("max_height", max_height, 1),
            ("max_pixels", max_pixels, 1),
            ("max_asset_pixels", max_asset_pixels, 1),
            ("max_assets", max_assets, 1),
            ("padding", padding, 0),
        ):
            if type(value) is not int or value < minimum:
                raise ValueError(f"{name} must be an integer >= {minimum}")
        if max_width * max_height > max_pixels:
            raise ValueError("atlas dimensions exceed pixel budget")
        if max_asset_pixels > max_pixels:
            raise ValueError("per-asset pixel budget exceeds atlas pixel budget")
        self.max_width = max_width
        self.max_height = max_height
        self.max_pixels = max_pixels
        self.max_asset_pixels = max_asset_pixels
        self.max_assets = max_assets
        self.padding = padding
        self._entries: dict[str, _Entry] = {}
        self._used_pixels = 0
        self._mode: DistanceMode | None = None
        self._px_range: float | None = None

    def add(
        self,
        asset: VectorAsset,
        *,
        width: int,
        height: int,
        scale: float,
        px_range: float,
        mode: DistanceMode = "msdf",
        origin: Vector2 | None = None,
    ) -> None:
        if not isinstance(asset, VectorAsset):
            raise ValueError("VectorAsset required")
        if asset.asset_id in self._entries:
            raise ValueError(f"duplicate atlas asset ID: {asset.asset_id}")
        if len(self._entries) >= self.max_assets:
            raise ValueError("atlas asset budget exceeded")
        if type(width) is not int or type(height) is not int or width < 1 or height < 1:
            raise ValueError("asset raster dimensions must be positive integers")
        if width * height > self.max_asset_pixels:
            raise ValueError("asset raster exceeds per-asset pixel budget")
        if self._used_pixels + width * height > self.max_pixels:
            raise ValueError("aggregate asset rasters exceed pixel budget")
        if width + 2 * self.padding > self.max_width or height + 2 * self.padding > self.max_height:
            raise ValueError("asset raster exceeds atlas dimensions")
        if (
            type(scale) not in (int, float)
            or type(px_range) not in (int, float)
            or not isfinite(scale)
            or scale <= 0
            or not isfinite(px_range)
            or px_range <= 0
        ):
            raise ValueError("scale and px_range must be finite and positive")
        if mode not in ("msdf", "msdfa"):
            raise ValueError("atlas supports msdf and msdfa modes")
        if self._mode is not None and self._mode != mode:
            raise ValueError("one atlas cannot mix MSDF and MSDFA channel layouts")
        if self._px_range is not None and self._px_range != px_range:
            raise ValueError("all assets in one atlas must share px_range")

        bounds = asset.path.bounds
        margin = 0.5 * px_range / scale
        if origin is not None and not isinstance(origin, Vector2):
            raise ValueError("raster origin must be Vector2")
        raster_origin = origin or Vector2(
            bounds.min_x - margin,
            bounds.min_y - margin,
        )
        if (
            raster_origin.x > bounds.min_x - margin
            or raster_origin.y > bounds.min_y - margin
            or raster_origin.x + width / scale < bounds.max_x + margin
            or raster_origin.y + height / scale < bounds.max_y + margin
        ):
            raise ValueError("asset bounds and distance range do not fit the raster region")

        field = rasterize_reference(
            asset.path,
            width=width,
            height=height,
            scale=scale,
            mode=mode,
            origin=raster_origin,
        )
        pixels = bytes(
            round(min(1.0, max(0.0, 0.5 + distance / px_range)) * 255.0)
            for distance in field.values
        )
        self._entries[asset.asset_id] = _Entry(
            width, height, float(scale), float(px_range), mode, pixels
        )
        self._used_pixels += width * height
        self._mode = mode
        self._px_range = float(px_range)

    def build(self) -> MSDFAtlas:
        if not self._entries or self._mode is None or self._px_range is None:
            raise ValueError("cannot build an empty MSDF atlas")
        channels = 3 if self._mode == "msdf" else 4
        regions: dict[str, AtlasRegion] = {}
        placements = []
        x = y = self.padding
        row_height = 0
        for asset_id in sorted(self._entries):
            entry = self._entries[asset_id]
            if x + entry.width + self.padding > self.max_width:
                x = self.padding
                y += row_height + self.padding
                row_height = 0
            if y + entry.height + self.padding > self.max_height:
                raise ValueError("MSDF atlas is full")
            regions[asset_id] = AtlasRegion(
                asset_id, x, y, entry.width, entry.height,
                entry.scale, entry.px_range, self._mode,
            )
            placements.append((entry, x, y))
            x += entry.width + self.padding
            row_height = max(row_height, entry.height)

        atlas_height = y + row_height + self.padding
        if self.max_width * atlas_height > self.max_pixels:
            raise ValueError("packed atlas exceeds pixel budget")
        row_bytes = self.max_width * channels
        values = bytearray([255]) * (row_bytes * atlas_height)
        for entry, ox, oy in placements:
            copy_bytes = entry.width * channels
            for row in range(entry.height):
                source = row * copy_bytes
                target = (oy + row) * row_bytes + ox * channels
                values[target : target + copy_bytes] = entry.pixels[
                    source : source + copy_bytes
                ]
        return MSDFAtlas(
            self.max_width,
            atlas_height,
            channels,
            self._mode,
            self._px_range,
            bytes(values),
            regions,
        )


__all__ = ["AtlasRegion", "MSDFAtlas", "MSDFAtlasBuilder"]

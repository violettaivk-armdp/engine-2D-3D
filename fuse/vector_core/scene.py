"""Bridge the existing world model into the TrueVV vector render pipeline.

Primitive world objects become immutable VectorAssets plus per-frame transforms.
Raster images and legacy text remain explicit compatibility draws; they are
flushed between vector runs so painter order is never changed.
"""
from __future__ import annotations

from hashlib import sha256
from dataclasses import replace
import os
from typing import Iterable

from .assets import VectorAsset, VectorFill
from .asset_store import VectorAssetStore
from .path import ClosePath, CubicTo, LineTo, MoveTo, VectorPath
from .primitives import Vector2
from .procedural_system import VectorInstance, VectorRenderBatch
from .transform import Affine2D


def _rgba(value) -> tuple[float, float, float, float]:
    channels = tuple(value)
    if len(channels) == 3:
        channels += (255,)
    if len(channels) != 4:
        raise ValueError("world object color must contain RGB or RGBA channels")
    return tuple(max(0.0, min(1.0, float(channel) / 255.0)) for channel in channels)


def _primitive_path(shape: str) -> VectorPath:
    if shape == "circle":
        k = 0.5522847498
        return VectorPath((
            MoveTo(Vector2(1, 0)),
            CubicTo(Vector2(1, k), Vector2(k, 1), Vector2(0, 1)),
            CubicTo(Vector2(-k, 1), Vector2(-1, k), Vector2(-1, 0)),
            CubicTo(Vector2(-1, -k), Vector2(-k, -1), Vector2(0, -1)),
            CubicTo(Vector2(k, -1), Vector2(1, -k), Vector2(1, 0)),
            ClosePath(),
        ))
    return VectorPath((
        MoveTo(Vector2(-0.5, -0.5)),
        LineTo(Vector2(0.5, -0.5)),
        LineTo(Vector2(0.5, 0.5)),
        LineTo(Vector2(-0.5, 0.5)),
        ClosePath(),
    ))


class VectorSceneBridge:
    """Translate legacy Instance objects to ordered vector batches per frame."""

    def __init__(self, vector_library: dict | None = None):
        self._assets: dict[str, VectorAsset] = {}
        self._library = VectorAssetStore.from_dict(vector_library) if vector_library else None

    def asset_for(self, instance) -> VectorAsset:
        custom_id = getattr(instance, "vector_asset_id", None)
        if custom_id:
            if self._library is None:
                raise KeyError(f"instance references vector asset {custom_id!r}, but project has no vector_library")
            asset = self._library.get(custom_id)
            digest = sha256(repr(asset).encode("utf-8")).hexdigest()[:16]
            return replace(asset, asset_id=f"{custom_id}.{digest}")

        shape = "circle" if instance.shape == "circle" else "rect"
        color = _rgba(instance.color)
        digest = sha256(repr((shape, color)).encode("utf-8")).hexdigest()[:16]
        asset_id = f"world.{shape}.{digest}"
        asset = self._assets.get(asset_id)
        if asset is None:
            asset = VectorAsset(asset_id, _primitive_path(shape), VectorFill(color))
            self._assets[asset_id] = asset
        return asset

    @staticmethod
    def _instance(asset: VectorAsset, instance, camera: tuple[float, float], layer: int) -> VectorInstance:
        bounds = asset.bounds
        width = bounds.width or 1.0
        height = bounds.height or 1.0
        x = float(instance.x) - (0.0 if instance.fixed else camera[0])
        y = float(instance.y) - (0.0 if instance.fixed else camera[1])
        transform = (
            Affine2D.translation(x, y)
            .compose(Affine2D.rotation(float(instance.angle)))
            .compose(Affine2D.scaling(float(instance.w) / width, float(instance.h) / height))
            .compose(Affine2D.translation(
                -(bounds.min_x + bounds.max_x) / 2,
                -(bounds.min_y + bounds.max_y) / 2,
            ))
        )
        return VectorInstance(asset.asset_id, transform, 1.0, layer)

    def _background(self, color, size) -> VectorAsset:
        rgba = _rgba(color)
        digest = sha256(repr((rgba, tuple(size))).encode("utf-8")).hexdigest()[:16]
        asset_id = f"world.background.{digest}"
        asset = self._assets.get(asset_id)
        if asset is None:
            w, h = map(float, size)
            path = VectorPath((
                MoveTo(Vector2(0, 0)), LineTo(Vector2(w, 0)),
                LineTo(Vector2(w, h)), LineTo(Vector2(0, h)), ClosePath(),
            ))
            asset = VectorAsset(asset_id, path, VectorFill(rgba))
            self._assets[asset_id] = asset
        return asset

    def draw(
        self, renderer, project, instances: Iterable, base_dir=".", camera=(0, 0), size=None,
        *, background_origin=(0, 0), legacy_camera=None, legacy_view_origin=(0, 0),
    ):
        """Draw a complete game scene, preserving order across vector and legacy assets."""
        world_size = tuple(size or project["size"])
        background = self._background(project["background"], world_size)
        background_instance = VectorInstance(
            background.asset_id,
            Affine2D.translation(-background_origin[0], -background_origin[1]),
            1.0,
            0,
        )
        assets: dict[str, VectorAsset] = {background.asset_id: background}
        batch_instances: list[VectorInstance] = [background_instance]
        layer = 1

        def flush_vectors():
            nonlocal assets, batch_instances
            if batch_instances:
                renderer.draw_vector_batch(
                    tuple(assets.values()), VectorRenderBatch(tuple(batch_instances))
                )
                assets, batch_instances = {}, []

        legacy_camera = camera if legacy_camera is None else legacy_camera
        for instance in instances:
            if not instance.alive:
                continue
            if not instance.vector_asset_id and (instance.image or instance.shape == "text"):
                flush_vectors()
                renderer.flush()
                x, y = (
                    (instance.x + legacy_view_origin[0], instance.y + legacy_view_origin[1])
                    if instance.fixed else
                    (instance.x - legacy_camera[0], instance.y - legacy_camera[1])
                )
                if instance.shape == "text":
                    renderer.text(
                        instance.text, x - instance.w / 2, y - instance.h / 2,
                        int(max(instance.h, 8)), instance.color,
                    )
                else:
                    texture = renderer.image(os.path.join(base_dir, instance.image))
                    if texture is not None:
                        renderer.quad(x, y, instance.w, instance.h, (255, 255, 255),
                                      2.0, instance.angle, texture)
                    else:
                        renderer.quad(x, y, instance.w, instance.h, instance.color,
                                      1.0 if instance.shape == "circle" else 0.0,
                                      instance.angle)
                continue

            asset = self.asset_for(instance)
            assets[asset.asset_id] = asset
            batch_instances.append(self._instance(asset, instance, camera, layer))
            layer += 1

        flush_vectors()


__all__ = ["VectorSceneBridge"]

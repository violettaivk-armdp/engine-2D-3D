"""GPU resource bridge for VectorRenderBatch.

A graphics-driver adapter implements the three vector-specific operations below.
The bridge owns CPU recipes, GPU handles, batching policy and context recovery; it
never leaks backend handles into VectorAsset or VectorInstance.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Protocol, Any
from .assets import VectorAsset
from .gpu_sdf import pack_path_segments
from .procedural_system import VectorInstance, VectorRenderBatch

class VectorGPUDriver(Protocol):
    def create_vector_asset(self, asset: VectorAsset, packed_segments: tuple) -> Any: ...
    def destroy_vector_asset(self, resource: Any) -> None: ...
    def draw_vector_group(self, resource: Any, instances: tuple[VectorInstance, ...]) -> None: ...

@dataclass(frozen=True, slots=True)
class VectorBatchStats:
    instances: int = 0
    draw_calls: int = 0
    unique_assets: int = 0
    uploaded_assets: int = 0

def _group_visible_instances(ordered: tuple[VectorInstance, ...]) -> list[tuple[str, list[VectorInstance]]]:
    """Group adjacent visible instances without changing painter's order.

    Zero-opacity instances cannot affect the framebuffer and may otherwise split
    two adjacent runs of the same asset into separate draw calls.
    """
    groups: list[tuple[str, list[VectorInstance]]] = []
    for instance in ordered:
        if instance.opacity == 0.0:
            continue
        if groups and groups[-1][0] == instance.asset_id:
            groups[-1][1].append(instance)
        else:
            groups.append((instance.asset_id, [instance]))
    return groups


class VectorBatchRenderer:
    """Submit ordered vector instances to a GPU driver with shared geometry.

    One GPU resource is created per unique immutable VectorAsset. Transform-only
    animation changes instances, not geometry. On context loss handles are dropped
    without GL deletion; restoration uploads from retained CPU asset recipes.
    """
    def __init__(self, driver: VectorGPUDriver) -> None:
        self.driver=driver; self._assets: dict[str,VectorAsset]={}; self._gpu: dict[str,Any]={}
        self._context_current=True; self._closed=False; self.last_stats=VectorBatchStats()

    def register_asset(self, asset: VectorAsset) -> None:
        self._ensure_open()
        previous=self._assets.get(asset.asset_id)
        if previous is not None and previous != asset: raise ValueError(f"asset id collision: {asset.asset_id}")
        self._assets[asset.asset_id]=asset
        if self._context_current and asset.asset_id not in self._gpu:
            self._gpu[asset.asset_id]=self.driver.create_vector_asset(asset,pack_path_segments(asset.path))

    def render(self, batch: VectorRenderBatch) -> VectorBatchStats:
        self._ensure_open()
        if not self._context_current: raise RuntimeError("GPU context is not current")
        ordered=batch.ordered
        for instance in ordered:
            if instance.asset_id not in self._assets: raise KeyError(f"unregistered vector asset: {instance.asset_id}")
        # Heterogeneous GPU instancing removes asset boundaries WITHOUT sorting
        # by material: translucent shapes and UI glyphs keep exact painter order.
        if getattr(self.driver, "supports_ordered_batch", False):
            visible = ordered if all(i.opacity != 0.0 for i in ordered) else tuple(
                i for i in ordered if i.opacity != 0.0
            )
            draw_calls = 0
            if visible:
                for instance in visible:
                    if instance.asset_id not in self._gpu:
                        asset = self._assets[instance.asset_id]
                        self._gpu[instance.asset_id] = self.driver.create_vector_asset(
                            asset, pack_path_segments(asset.path)
                        )
                self.driver.begin_batch()
                try:
                    result = self.driver.draw_vector_batch(self._gpu, visible)
                    draw_calls = 1 if result is None else result
                finally:
                    self.driver.end_batch()
            self.last_stats = VectorBatchStats(
                len(ordered), draw_calls, len({i.asset_id for i in ordered}), len(self._gpu)
            )
            return self.last_stats
        groups = _group_visible_instances(ordered)
        if not groups:
            self.last_stats = VectorBatchStats(
                len(ordered), 0, len({i.asset_id for i in ordered}), len(self._gpu)
            )
            return self.last_stats
        begin=getattr(self.driver,"begin_batch",None); end=getattr(self.driver,"end_batch",None)
        if callable(begin): begin()
        try:
            for asset_id, instances in groups:
                if asset_id not in self._gpu:
                    self._gpu[asset_id]=self.driver.create_vector_asset(self._assets[asset_id],pack_path_segments(self._assets[asset_id].path))
                self.driver.draw_vector_group(self._gpu[asset_id],tuple(instances))
        finally:
            if callable(end): end()
        self.last_stats=VectorBatchStats(len(ordered),len(groups),len({i.asset_id for i in ordered}),len(self._gpu))
        return self.last_stats

    def retain_assets(self, asset_ids) -> None:
        """Release GPU assets not referenced by the completed frame."""
        self._ensure_open()
        retained = set(asset_ids)
        errors = []
        for asset_id in tuple(self._assets):
            if asset_id in retained:
                continue
            resource = self._gpu.pop(asset_id, None)
            self._assets.pop(asset_id, None)
            if resource is not None and self._context_current:
                try:
                    self.driver.destroy_vector_asset(resource)
                except Exception as exc:
                    errors.append(exc)
        if errors:
            raise ExceptionGroup("failed to release unused vector assets", errors)

    def suspend_context(self) -> None:
        """Release GPU handles while the old context is current, retaining CPU recipes."""
        self._ensure_open()
        errors=[]
        for resource in reversed(tuple(self._gpu.values())):
            try: self.driver.destroy_vector_asset(resource)
            except Exception as exc: errors.append(exc)
        self._gpu.clear()
        release = getattr(self.driver, "close", None)
        if callable(release):
            try: release()
            except Exception as exc: errors.append(exc)
        self._context_current=False
        if errors: raise ExceptionGroup("failed to suspend vector GPU resources", errors)

    def context_lost(self) -> None:
        self._ensure_open()
        self._gpu.clear()
        self._context_current=False
        invalidate = getattr(self.driver, "context_lost", None)
        if callable(invalidate): invalidate()

    def context_restored(self) -> None:
        self._ensure_open()
        if self._context_current: raise RuntimeError("context_restored requires context_lost first")
        restore = getattr(self.driver, "context_restored", None)
        if callable(restore): restore()
        staged: dict[str,Any]={}
        try:
            for asset_id,asset in self._assets.items():
                staged[asset_id]=self.driver.create_vector_asset(asset,pack_path_segments(asset.path))
        except Exception:
            for resource in reversed(tuple(staged.values())):
                try: self.driver.destroy_vector_asset(resource)
                except Exception: pass
            raise
        self._gpu=staged; self._context_current=True

    def close(self, *, context_current: bool = True) -> None:
        if self._closed:return
        if context_current:
            errors=[]
            for resource in reversed(tuple(self._gpu.values())):
                try:self.driver.destroy_vector_asset(resource)
                except Exception as exc:errors.append(exc)
            self._gpu.clear()
            if errors: raise ExceptionGroup("failed to release vector GPU resources",errors)
        else:self._gpu.clear()
        if not context_current:
            invalidate = getattr(self.driver, "context_lost", None)
            if callable(invalidate): invalidate()
        else:
            release_driver = getattr(self.driver, "close", None)
            if callable(release_driver): release_driver()
        self._context_current=context_current; self._closed=True

    def _ensure_open(self) -> None:
        if self._closed: raise RuntimeError("vector batch renderer is closed")

__all__=["VectorGPUDriver","VectorBatchRenderer","VectorBatchStats"]

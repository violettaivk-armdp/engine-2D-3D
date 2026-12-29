"""Central resource ownership, dependency loading and deterministic unloading."""

from threading import RLock
from typing import Any

from core.identifiers import ResourceObjectId

from .asset_manifest import AssetManifest
from .asset_resolver import AssetResolver
from .resource import ResourceRecord, ResourceState
from .resource_handle import ResourceHandle
from .asset_id import AssetId
from .resource_loader import LoaderRegistry
from .resource_registry import ResourceDefinition, ResourceRegistry


class ResourceManager:
    def __init__(self, resolver: AssetResolver, *,
                 registry: ResourceRegistry | None = None,
                 loaders: LoaderRegistry | None = None):
        self.resolver = resolver
        self.registry = registry or ResourceRegistry()
        self.loaders = loaders or LoaderRegistry()
        self._records: dict[AssetId, ResourceRecord] = {}
        self._dependencies: dict[AssetId, tuple[AssetId, ...]] = {}
        self._lock = RLock()
        self._closed = False

    def register(self, definition: ResourceDefinition, *, replace: bool = False) -> None:
        with self._lock:
            self._ensure_open()
            if definition.asset_id in self._records and not replace:
                raise ValueError(f"Resource already managed: {definition.asset_id}")
            if replace and definition.asset_id in self._records:
                self.unload(definition.asset_id, force=True)
            self.registry.register(definition, replace=replace)

    def register_manifest(self, manifest: AssetManifest, *, replace: bool = False) -> None:
        for entry in manifest.assets:
            self.register(ResourceDefinition(
                entry.asset_id, entry.source, entry.resource_type,
                dict(entry.metadata), tuple(entry.dependencies)), replace=replace)

    def load(self, asset_id: AssetId) -> ResourceHandle:
        with self._lock:
            self._ensure_open()
            return self._load(asset_id)

    def _load(self, asset_id: AssetId) -> ResourceHandle:
        definition = self.registry.get(asset_id)
        record = self._records.get(asset_id)
        if record is not None:
            if record.state is ResourceState.LOADED:
                record.references += 1
                return ResourceHandle(self, asset_id, record.generation)
            if record.state is ResourceState.LOADING:
                raise RuntimeError(f"Cyclic resource dependency detected at {asset_id}")

        loader = self.loaders.get(definition.resource_type)
        record = record or ResourceRecord(asset_id, definition.source,
                                           definition.resource_type)
        record.state = ResourceState.LOADING
        record.error = None
        self._records[asset_id] = record

        acquired_dependencies: list[AssetId] = []
        try:
            for dependency_id in definition.dependencies:
                self._load(dependency_id)
                acquired_dependencies.append(dependency_id)
            source = self.resolver.resolve(definition.source)
            value = loader.load(source, definition.metadata)
            if value is None:
                raise RuntimeError(f"Loader returned None for {asset_id}")
        except Exception as exc:
            record.state = ResourceState.FAILED
            record.error = exc
            record.value = None
            record.references = 0
            for dependency_id in reversed(acquired_dependencies):
                try:
                    self.unload(dependency_id)
                except Exception:
                    pass
            raise

        record.value = value
        record.object_id = ResourceObjectId.new(definition.resource_type)
        record.state = ResourceState.LOADED
        record.references = 1
        record.generation += 1
        self._dependencies[asset_id] = tuple(acquired_dependencies)
        return ResourceHandle(self, asset_id, record.generation)

    def acquire(self, asset_id: AssetId) -> ResourceHandle:
        return self.load(asset_id)

    def get(self, asset_id: AssetId) -> Any:
        with self._lock:
            record = self._records.get(asset_id)
            if record is None or record.state is not ResourceState.LOADED:
                raise KeyError(f"Resource is not loaded: {asset_id}")
            return record.value

    def release_handle(self, asset_id: AssetId, generation: int) -> bool:
        """Release only the lease owned by this exact handle generation."""
        with self._lock:
            if not self._is_handle_valid(asset_id, generation):
                return False

            record = self._records[asset_id]
            if record.references <= 0:
                return False

            record.references -= 1
            if record.references:
                return False

            return self.unload(asset_id, force=True)

    def unload(self, asset_id: AssetId, *, force: bool = False) -> bool:
        with self._lock:
            record = self._records.get(asset_id)
            if record is None or record.state is not ResourceState.LOADED:
                return False
            if record.references and not force:
                record.references -= 1
                if record.references:
                    return False

            dependencies = self._dependencies.pop(asset_id, ())
            value = record.value
            failure = None
            try:
                unload = getattr(value, "unload", None)
                if callable(unload):
                    unload()
                else:
                    close = getattr(value, "close", None)
                    if callable(close):
                        close()
            except Exception as exc:
                failure = exc
            finally:
                record.value = None
                record.object_id = None
                record.state = ResourceState.UNLOADED
                record.references = 0
                record.generation += 1
                for dependency_id in reversed(dependencies):
                    try:
                        self.unload(dependency_id)
                    except Exception as exc:
                        if failure is None:
                            failure = exc
            if failure is not None:
                raise failure
            return True

    def unload_all(self) -> None:
        with self._lock:
            failure = None
            for asset_id in tuple(self._records):
                try:
                    self.unload(asset_id, force=True)
                except Exception as exc:
                    if failure is None:
                        failure = exc
            if failure is not None:
                raise failure

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            try:
                self.unload_all()
            finally:
                self._closed = True

    def object_id_of(self, asset_id: AssetId, generation: int) -> ResourceObjectId:
        with self._lock:
            record = self._records.get(asset_id)
            if not self._is_handle_valid(asset_id, generation):
                raise RuntimeError(f"Stale resource handle: {asset_id}")
            object_id = self._records[asset_id].object_id
            if object_id is None:
                raise RuntimeError(f"Loaded resource has no object identity: {asset_id}")
            return object_id

    def state_of(self, asset_id: AssetId) -> ResourceState | None:
        with self._lock:
            record = self._records.get(asset_id)
            return record.state if record else None

    def _is_handle_valid(self, asset_id: AssetId, generation: int) -> bool:
        record = self._records.get(asset_id)
        return bool(record and record.state is ResourceState.LOADED
                    and record.generation == generation)

    def _resolve_handle(self, asset_id: AssetId, generation: int) -> Any:
        with self._lock:
            if not self._is_handle_valid(asset_id, generation):
                raise RuntimeError(f"Stale resource handle: {asset_id}")
            return self._records[asset_id].value

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("ResourceManager is closed")

    def __enter__(self):
        self._ensure_open()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

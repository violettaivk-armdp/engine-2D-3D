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
        self._dependents: dict[AssetId, set[AssetId]] = {}
        self._lock = RLock()
        self._closed = False

    def register(self, definition: ResourceDefinition, *, replace: bool = False) -> None:
        with self._lock:
            self._ensure_open()
            self._validate_replacement(definition, replace)
            self.registry.register(definition, replace=replace)

    def register_manifest(self, manifest: AssetManifest, *, replace: bool = False) -> None:
        with self._lock:
            self._ensure_open()
            manifest.validate_unique()
            definitions = tuple(
                ResourceDefinition(
                    entry.asset_id, entry.source, entry.resource_type,
                    dict(entry.metadata), tuple(entry.dependencies))
                for entry in manifest.assets
            )
            batch_ids = {item.asset_id for item in definitions}
            for definition in definitions:
                self._validate_replacement(definition, replace)
                for dependency_id in definition.dependencies:
                    if dependency_id not in batch_ids and not self.registry.contains(dependency_id):
                        raise KeyError(
                            f"Unknown dependency {dependency_id} for {definition.asset_id}")

            self._validate_manifest_graph(definitions)
            self.registry.register_many(definitions, replace=replace)

    def load(self, asset_id: AssetId) -> ResourceHandle:
        with self._lock:
            self._ensure_open()
            return self._load(asset_id, lease="external")

    def _load(self, asset_id: AssetId, *, lease: str) -> ResourceHandle | None:
        definition = self.registry.get(asset_id)
        record = self._records.get(asset_id)
        if record is not None and record.state is ResourceState.LOADED:
            if lease == "external":
                record.external_references += 1
                return ResourceHandle(self, asset_id, record.generation)
            record.dependency_references += 1
            return None
        if record is not None and record.state is ResourceState.LOADING:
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
                self._load(dependency_id, lease="dependency")
                acquired_dependencies.append(dependency_id)
            source = self.resolver.resolve(definition.source)
            value = loader.load(source, definition.metadata)
            if value is None:
                raise RuntimeError(f"Loader returned None for {asset_id}")
        except Exception as exc:
            record.state = ResourceState.FAILED
            record.error = exc
            record.value = None
            record.object_id = None
            record.external_references = 0
            record.dependency_references = 0
            cleanup_errors = []
            for dependency_id in reversed(acquired_dependencies):
                try:
                    self._release_dependency(dependency_id)
                except Exception as cleanup_error:
                    cleanup_errors.append(cleanup_error)
            if cleanup_errors:
                raise ExceptionGroup(
                    f"Resource load and dependency rollback failed for {asset_id}",
                    [exc, *cleanup_errors],
                ) from exc
            raise

        record.value = value
        record.object_id = ResourceObjectId.new(definition.resource_type)
        record.state = ResourceState.LOADED
        record.external_references = 1 if lease == "external" else 0
        record.dependency_references = 1 if lease == "dependency" else 0
        record.generation += 1
        dependencies = tuple(acquired_dependencies)
        self._dependencies[asset_id] = dependencies
        for dependency_id in dependencies:
            self._dependents.setdefault(dependency_id, set()).add(asset_id)
        if lease == "external":
            return ResourceHandle(self, asset_id, record.generation)
        return None

    def acquire(self, asset_id: AssetId) -> ResourceHandle:
        return self.load(asset_id)

    def get(self, asset_id: AssetId) -> Any:
        with self._lock:
            record = self._records.get(asset_id)
            if record is None or record.state is not ResourceState.LOADED:
                raise KeyError(f"Resource is not loaded: {asset_id}")
            return record.value

    def release_handle(self, asset_id: AssetId, generation: int) -> bool:
        with self._lock:
            if not self._is_handle_valid(asset_id, generation):
                return False
            record = self._records[asset_id]
            if record.external_references <= 0:
                return False
            record.external_references -= 1
            try:
                return self._unload_if_unowned(asset_id)
            except Exception:
                if self._is_handle_valid(asset_id, generation):
                    record.external_references += 1
                raise

    def unload(self, asset_id: AssetId, *, force: bool = False) -> bool:
        """Unload administratively; force invalidates external leases, never dependents."""
        with self._lock:
            record = self._records.get(asset_id)
            if record is None or record.state is not ResourceState.LOADED:
                return False
            if self._dependents.get(asset_id):
                return False
            if not force and (record.external_references or record.dependency_references):
                return False
            return self._unload_record(asset_id)

    def unload_all(self) -> None:
        with self._lock:
            failures = []
            attempted: set[AssetId] = set()
            while True:
                loaded = {
                    asset_id for asset_id, record in self._records.items()
                    if record.state is ResourceState.LOADED
                }
                if not loaded:
                    break
                leaves = [
                    asset_id for asset_id in loaded - attempted
                    if not (self._dependents.get(asset_id, set()) & loaded)
                ]
                if not leaves:
                    break
                for asset_id in leaves:
                    attempted.add(asset_id)
                    try:
                        self.unload(asset_id, force=True)
                    except Exception as exc:
                        failures.append(exc)
            if failures:
                raise ExceptionGroup("One or more resources could not be unloaded", failures)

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

    def ownership_of(self, asset_id: AssetId) -> tuple[int, int]:
        with self._lock:
            record = self._records.get(asset_id)
            if record is None:
                return 0, 0
            return record.external_references, record.dependency_references

    def dependencies_of(self, asset_id: AssetId) -> tuple[AssetId, ...]:
        with self._lock:
            return self._dependencies.get(asset_id, ())

    def dependents_of(self, asset_id: AssetId) -> tuple[AssetId, ...]:
        with self._lock:
            return tuple(sorted(self._dependents.get(asset_id, ()), key=str))

    def _release_dependency(self, asset_id: AssetId) -> bool:
        record = self._records.get(asset_id)
        if record is None or record.state is not ResourceState.LOADED:
            return False
        if record.dependency_references <= 0:
            return False
        record.dependency_references -= 1
        return self._unload_if_unowned(asset_id)

    def _unload_if_unowned(self, asset_id: AssetId) -> bool:
        record = self._records.get(asset_id)
        if record is None or record.state is not ResourceState.LOADED:
            return False
        if record.external_references or record.dependency_references:
            return False
        if self._dependents.get(asset_id):
            return False
        return self._unload_record(asset_id)

    def _unload_record(self, asset_id: AssetId) -> bool:
        record = self._records.get(asset_id)
        if record is None or record.state is not ResourceState.LOADED:
            return False

        value = record.value
        unload = getattr(value, "unload", None)
        if callable(unload):
            unload()
        else:
            close = getattr(value, "close", None)
            if callable(close):
                close()

        dependencies = self._dependencies.pop(asset_id, ())
        record.value = None
        record.object_id = None
        record.state = ResourceState.UNLOADED
        record.external_references = 0
        record.dependency_references = 0
        record.generation += 1

        failures = []
        for dependency_id in reversed(dependencies):
            owners = self._dependents.get(dependency_id)
            if owners is not None:
                owners.discard(asset_id)
                if not owners:
                    self._dependents.pop(dependency_id, None)
            try:
                self._release_dependency(dependency_id)
            except Exception as exc:
                failures.append(exc)
        if failures:
            raise ExceptionGroup(
                f"Resource unloaded but dependency cleanup failed for {asset_id}",
                failures,
            )
        return True

    def _validate_replacement(self, definition: ResourceDefinition,
                              replace: bool) -> None:
        if not isinstance(definition, ResourceDefinition):
            raise TypeError("definition must be a ResourceDefinition")
        exists = self.registry.contains(definition.asset_id)
        if exists and not replace:
            raise ValueError(f"Resource already managed: {definition.asset_id}")
        if replace:
            record = self._records.get(definition.asset_id)
            if record is not None and record.state is ResourceState.LOADED:
                raise RuntimeError(
                    f"Cannot replace loaded resource: {definition.asset_id}")
            if self._dependents.get(definition.asset_id):
                raise RuntimeError(
                    f"Cannot replace resource used by loaded dependents: {definition.asset_id}")

    def _validate_manifest_graph(self, definitions: tuple[ResourceDefinition, ...]) -> None:
        graph = {item.asset_id: item.dependencies for item in self.registry}
        graph.update({item.asset_id: item.dependencies for item in definitions})
        visiting: set[AssetId] = set()
        visited: set[AssetId] = set()

        def visit(asset_id: AssetId) -> None:
            if asset_id in visiting:
                raise ValueError(f"Manifest dependency cycle at {asset_id}")
            if asset_id in visited:
                return
            visiting.add(asset_id)
            for dependency_id in graph.get(asset_id, ()):
                if dependency_id in graph:
                    visit(dependency_id)
            visiting.remove(asset_id)
            visited.add(asset_id)

        for asset_id in graph:
            visit(asset_id)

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

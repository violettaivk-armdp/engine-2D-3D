"""Scoped dependency composition with instance-level ownership tracking."""

from collections.abc import Callable, Iterable
from enum import Enum
from threading import RLock

from .errors import DependencyCycleError, DuplicateRegistrationError, MissingDependencyError


class Lifetime(str, Enum):
    SINGLETON = "singleton"
    TRANSIENT = "transient"


class DependencyContainer:
    """A scope owns its instances and records dependencies between concrete instances."""

    def __init__(self, parent: "DependencyContainer | None" = None, *, name: str = "root"):
        self.name = name
        self.parent = parent
        self._providers: dict[object, tuple[Callable, Lifetime, tuple[object, ...]]] = {}
        self._instances: dict[object, object] = {}
        self._owned: dict[int, object] = {}
        self._instance_keys: dict[int, set[object]] = {}
        self._dependencies: dict[int, set[int]] = {}
        self._declared_dependencies: dict[int, set[int]] = {}
        self._declared_edges: dict[int, dict[object, set[int]]] = {}
        self._runtime_dependencies: dict[int, set[int]] = {}
        self._frames: list[list[object]] = []
        self._suppressed_frames: set[int] = set()
        self._resolving: list[object] = []
        self._children: set[DependencyContainer] = set()
        self._closed = False
        self._lock = RLock()
        if parent is not None:
            with parent._lock:
                parent._ensure_open()
                parent._children.add(self)

    @property
    def closed(self) -> bool:
        return self._closed

    def create_scope(self, name: str = "scope") -> "DependencyContainer":
        return DependencyContainer(self, name=name)

    def register(
        self, key: object, provider: Callable, lifetime: Lifetime = Lifetime.SINGLETON,
        *, replace: bool = False, dependencies: Iterable[object] = (),
    ) -> None:
        if not callable(provider):
            raise TypeError("provider must be callable")
        lifetime = Lifetime(lifetime)
        dependencies = tuple(dependencies)
        if key in dependencies:
            raise DependencyCycleError(f"Dependency cycle: {key!r} depends on itself")
        with self._lock:
            self._ensure_open()
            if key in self._providers and not replace:
                raise DuplicateRegistrationError(f"Dependency already registered: {key!r}")
            if replace and key in self._providers:
                self._dispose_key(key)
            self._providers[key] = (provider, lifetime, dependencies)

    def register_instance(
        self, key: object, instance: object, *, replace: bool = False,
        owned: bool = False, dependencies: Iterable[object] = (),
    ) -> None:
        dependencies = tuple(dependencies)
        if key in dependencies:
            raise DependencyCycleError(f"Dependency cycle: {key!r} depends on itself")
        with self._lock:
            self._ensure_open()
            if key in self._providers and not replace:
                raise DuplicateRegistrationError(f"Dependency already registered: {key!r}")
            if replace and key in self._providers:
                self._dispose_key(key)
            self._providers[key] = (lambda: instance, Lifetime.SINGLETON, dependencies)
            if owned:
                self._instances[key] = instance
                self._track_instance(key, instance)
                self._link_declared_dependencies(key, instance)
            else:
                self._instances.pop(key, None)

    def resolve(self, key: object):
        with self._lock:
            self._ensure_open()
            if key in self._instances:
                instance = self._instances[key]
                self._capture_dependency(instance)
                return instance
            entry = self._providers.get(key)
            if entry is None:
                if self.parent is not None:
                    return self.parent.resolve(key)
                raise MissingDependencyError(f"Dependency is not registered: {key!r}")
            if key in self._resolving:
                chain = " -> ".join(map(repr, self._resolving + [key]))
                raise DependencyCycleError(f"Dependency cycle: {chain}")

            provider, lifetime, dependencies = entry
            self._resolving.append(key)
            captured: list[object] = []
            self._frames.append(captured)
            try:
                self._suppressed_frames.add(id(captured))
                try:
                    declared_instances = [self.resolve(dependency) for dependency in dependencies]
                finally:
                    self._suppressed_frames.discard(id(captured))
                instance = provider()
            except BaseException:
                self._frames.pop()
                self._resolving.pop()
                raise
            self._frames.pop()
            self._resolving.pop()

            if lifetime is Lifetime.SINGLETON:
                self._instances[key] = instance
            self._track_instance(key, instance)
            for dependency_instance in declared_instances:
                self._link_declared_instances(key, instance, dependency_instance)
            for dependency_instance in captured:
                self._link_instances(instance, dependency_instance)
            self._capture_dependency(instance)
            return instance

    def contains(self, key: object) -> bool:
        with self._lock:
            return key in self._providers or (
                self.parent is not None and self.parent.contains(key)
            )

    def clear(self, *, dispose: bool = False) -> None:
        with self._lock:
            self._ensure_open()
            errors: list[BaseException] = []
            child_failed = False
            for child in tuple(self._children):
                try:
                    child.close()
                except BaseException as error:
                    errors.append(error)
                    child_failed = True

            if dispose:
                if not child_failed:
                    for instance_id in self._disposal_order():
                        if instance_id not in self._owned or self._has_live_dependents(instance_id):
                            continue
                        try:
                            self._dispose_instance(self._owned[instance_id])
                        except BaseException as error:
                            errors.append(error)
                        else:
                            self._forget_instance(instance_id)
            else:
                self._owned.clear()
                self._instance_keys.clear()
                self._dependencies.clear()
                self._declared_dependencies.clear()
                self._declared_edges.clear()
                self._runtime_dependencies.clear()
                self._instances.clear()

            if dispose and not self._owned and not child_failed:
                self._providers.clear()
            elif dispose:
                remaining = set(self._instances)
                self._providers = {
                    key: entry for key, entry in self._providers.items()
                    if key in remaining
                }
            elif not errors:
                self._providers.clear()
            if errors:
                raise BaseExceptionGroup("DependencyContainer cleanup failed", errors)

    def close(self) -> None:
        if self._closed:
            return
        self.clear(dispose=True)
        self._closed = True
        if self.parent is not None:
            with self.parent._lock:
                self.parent._children.discard(self)

    def _track_instance(self, key: object, instance: object) -> None:
        instance_id = id(instance)
        self._owned[instance_id] = instance
        self._instance_keys.setdefault(instance_id, set()).add(key)
        self._dependencies.setdefault(instance_id, set())
        self._declared_dependencies.setdefault(instance_id, set())
        self._runtime_dependencies.setdefault(instance_id, set())

    def _capture_dependency(self, instance: object) -> None:
        if self._frames and id(self._frames[-1]) not in self._suppressed_frames:
            self._frames[-1].append(instance)

    def _link_instances(self, owner: object, dependency: object) -> None:
        owner_id, dependency_id = id(owner), id(dependency)
        if owner_id != dependency_id and owner_id in self._owned and dependency_id in self._owned:
            self._runtime_dependencies.setdefault(owner_id, set()).add(dependency_id)
            self._dependencies.setdefault(owner_id, set()).add(dependency_id)

    def _link_declared_instances(
        self, owner_key: object, owner: object, dependency: object,
    ) -> None:
        owner_id, dependency_id = id(owner), id(dependency)
        if owner_id != dependency_id and owner_id in self._owned and dependency_id in self._owned:
            self._declared_edges.setdefault(owner_id, {}).setdefault(owner_key, set()).add(
                dependency_id
            )
            self._declared_dependencies.setdefault(owner_id, set()).add(dependency_id)
            self._dependencies.setdefault(owner_id, set()).add(dependency_id)

    def _link_declared_dependencies(self, key: object, instance: object) -> None:
        for dependency_key in self._providers[key][2]:
            dependency = self._instances.get(dependency_key)
            if dependency is not None:
                self._link_declared_instances(key, instance, dependency)

    def _disposal_order(self) -> list[int]:
        self._rebuild_declared_edges()
        ordered: list[int] = []
        visited: set[int] = set()

        def visit(instance_id: int) -> None:
            if instance_id in visited:
                return
            visited.add(instance_id)
            for dependent_id, dependencies in tuple(self._dependencies.items()):
                if instance_id in dependencies and dependent_id in self._owned:
                    visit(dependent_id)
            ordered.append(instance_id)

        for instance_id in tuple(self._owned):
            visit(instance_id)
        return ordered

    def _rebuild_declared_edges(self) -> None:
        declared = {instance_id: set() for instance_id in self._owned}
        for instance_id, keys in self._instance_keys.items():
            if instance_id not in self._owned:
                continue
            for key in keys:
                declared[instance_id].update(
                    self._declared_edges.get(instance_id, {}).get(key, ())
                )
                entry = self._providers.get(key)
                if entry is None:
                    continue
                for dependency_key in entry[2]:
                    dependency = self._instances.get(dependency_key)
                    if (
                        dependency is not None
                        and id(dependency) in self._owned
                        and id(dependency) != instance_id
                    ):
                        declared[instance_id].add(id(dependency))

        self._declared_dependencies = declared
        self._dependencies = {
            instance_id: (
                self._runtime_dependencies.get(instance_id, set())
                | declared[instance_id]
            )
            for instance_id in self._owned
        }

    def _has_live_dependents(self, instance_id: int) -> bool:
        self._rebuild_declared_edges()
        return any(
            instance_id in dependencies and owner_id in self._owned
            for owner_id, dependencies in self._dependencies.items()
        )

    def _forget_instance(self, instance_id: int) -> None:
        self._owned.pop(instance_id, None)
        self._instance_keys.pop(instance_id, None)
        self._dependencies.pop(instance_id, None)
        self._declared_dependencies.pop(instance_id, None)
        self._declared_edges.pop(instance_id, None)
        self._runtime_dependencies.pop(instance_id, None)
        for graph in (self._dependencies, self._declared_dependencies, self._runtime_dependencies):
            for dependencies in graph.values():
                dependencies.discard(instance_id)
        for key, instance in tuple(self._instances.items()):
            if id(instance) == instance_id:
                del self._instances[key]

    def _dispose_key(self, key: object) -> None:
        instance = self._instances.get(key)
        if instance is None:
            return
        instance_id = id(instance)
        aliases = self._instance_keys.get(instance_id, set())
        remaining_aliases = aliases - {key}
        if remaining_aliases:
            aliases.discard(key)
            self._instances.pop(key, None)
            return
        if self._has_live_dependents(instance_id):
            raise RuntimeError(f"Cannot replace {key!r}: owned dependents are still alive")
        self._dispose_instance(instance)
        self._forget_instance(instance_id)

    @staticmethod
    def _dispose_instance(instance: object) -> None:
        callback = getattr(instance, "dispose", None)
        if not callable(callback):
            callback = getattr(instance, "close", None)
        if callable(callback):
            callback()

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError(f"Dependency scope {self.name!r} is closed")

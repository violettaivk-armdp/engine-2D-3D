"""Scoped dependency composition with explicit ownership and teardown order."""

from collections.abc import Callable, Iterable
from enum import Enum
from threading import RLock

from .errors import DependencyCycleError, DuplicateRegistrationError, MissingDependencyError


class Lifetime(str, Enum):
    SINGLETON = "singleton"
    TRANSIENT = "transient"


class DependencyContainer:
    """A scope owns only instances it creates; parent instances remain parent-owned."""

    def __init__(self, parent: "DependencyContainer | None" = None, *, name: str = "root"):
        self.name = name
        self.parent = parent
        self._providers: dict[object, tuple[Callable, Lifetime, tuple[object, ...]]] = {}
        self._instances: dict[object, object] = {}
        self._transients: list[tuple[object, object]] = []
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
            else:
                self._instances.pop(key, None)

    def resolve(self, key: object):
        with self._lock:
            self._ensure_open()
            if key in self._instances:
                return self._instances[key]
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
            try:
                for dependency in dependencies:
                    self.resolve(dependency)
                instance = provider()
            finally:
                self._resolving.pop()

            if lifetime is Lifetime.SINGLETON:
                self._instances[key] = instance
            else:
                self._transients.append((key, instance))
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
            for child in tuple(self._children):
                try:
                    child.close()
                except BaseException as error:
                    errors.append(error)

            if dispose:
                for key in self._disposal_order():
                    try:
                        self._dispose_key(key)
                    except BaseException as error:
                        errors.append(error)
                for key, instance in reversed(tuple(self._transients)):
                    try:
                        self._dispose_instance(instance)
                    except BaseException as error:
                        errors.append(error)
                    else:
                        self._transients.remove((key, instance))
            else:
                self._instances.clear()
                self._transients.clear()

            if dispose and errors:
                remaining = set(self._instances)
                self._providers = {
                    key: entry for key, entry in self._providers.items()
                    if key in remaining
                }
            else:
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

    def _disposal_order(self) -> list[object]:
        keys = list(self._instances)
        dependencies = {
            key: self._providers.get(key, (None, None, ()))[2]
            for key in keys
        }
        ordered: list[object] = []
        visited: set[object] = set()

        def visit(key: object) -> None:
            if key in visited:
                return
            visited.add(key)
            for dependent, deps in dependencies.items():
                if key in deps:
                    visit(dependent)
            ordered.append(key)

        for key in keys:
            visit(key)
        return ordered

    def _dispose_key(self, key: object) -> None:
        if key not in self._instances:
            return
        self._dispose_instance(self._instances[key])
        del self._instances[key]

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

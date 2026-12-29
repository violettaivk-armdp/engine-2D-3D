"""Explicit dependency composition with singleton and transient lifetimes."""

from collections.abc import Callable
from enum import Enum
from threading import RLock
from .errors import DuplicateRegistrationError, MissingDependencyError, DependencyCycleError


class Lifetime(str, Enum):
    SINGLETON = "singleton"
    TRANSIENT = "transient"


class DependencyContainer:
    def __init__(self):
        self._providers: dict[object, tuple[Callable, Lifetime]] = {}
        self._instances: dict[object, object] = {}
        self._resolving: list[object] = []
        self._lock = RLock()

    def register(self, key: object, provider: Callable, lifetime: Lifetime = Lifetime.SINGLETON,
                 *, replace: bool = False) -> None:
        if not callable(provider):
            raise TypeError("provider must be callable")
        with self._lock:
            if key in self._providers and not replace:
                raise DuplicateRegistrationError(f"Dependency already registered: {key!r}")
            self._providers[key] = (provider, Lifetime(lifetime))
            self._instances.pop(key, None)

    def register_instance(self, key: object, instance: object, *, replace: bool = False) -> None:
        with self._lock:
            if key in self._providers and not replace:
                raise DuplicateRegistrationError(f"Dependency already registered: {key!r}")
            self._providers[key] = (lambda: instance, Lifetime.SINGLETON)
            self._instances[key] = instance

    def resolve(self, key: object):
        with self._lock:
            if key in self._instances:
                return self._instances[key]
            entry = self._providers.get(key)
            if entry is None:
                raise MissingDependencyError(f"Dependency is not registered: {key!r}")
            if key in self._resolving:
                chain = " -> ".join(map(repr, self._resolving + [key]))
                raise DependencyCycleError(f"Dependency cycle: {chain}")
            provider, lifetime = entry
            self._resolving.append(key)
            try:
                instance = provider()
            finally:
                self._resolving.pop()
            if lifetime is Lifetime.SINGLETON:
                self._instances[key] = instance
            return instance

    def contains(self, key: object) -> bool:
        return key in self._providers

    def clear(self, *, dispose: bool = False) -> None:
        with self._lock:
            instances = list(self._instances.values())
            self._instances.clear()
            self._providers.clear()
        if dispose:
            for instance in reversed(instances):
                callback = getattr(instance, "dispose", None)
                if callable(callback):
                    callback()

"""Validated registry for World systems."""
from __future__ import annotations

from collections.abc import Iterator
from threading import RLock

from core.errors import DuplicateRegistrationError, MissingDependencyError
from .system import System


class SystemRegistry:
    """Owns system registrations and validates their ordering declarations."""

    def __init__(self):
        self._systems: dict[str, System] = {}
        self._lock = RLock()

    def register(self, system: System, *, replace: bool = False) -> System:
        if not isinstance(system, System):
            raise TypeError("system must be an instance of System")
        with self._lock:
            existing = self._systems.get(system.name)
            if existing is not None and not replace:
                raise DuplicateRegistrationError(f"System already registered: {system.name}")
            if existing is system:
                return system
            self._systems[system.name] = system
            try:
                self.validate()
            except BaseException:
                if existing is None:
                    self._systems.pop(system.name, None)
                else:
                    self._systems[system.name] = existing
                raise
            return system

    def unregister(self, name: str) -> System:
        with self._lock:
            try:
                system = self._systems.pop(name)
            except KeyError as exc:
                raise MissingDependencyError(f"Unknown system: {name}") from exc
            try:
                self.validate()
            except BaseException:
                self._systems[name] = system
                raise
            return system

    def get(self, name: str) -> System:
        with self._lock:
            try:
                return self._systems[name]
            except KeyError as exc:
                raise MissingDependencyError(f"Unknown system: {name}") from exc

    def contains(self, name: str) -> bool:
        with self._lock:
            return name in self._systems

    def snapshot(self) -> tuple[System, ...]:
        with self._lock:
            return tuple(self._systems.values())

    def validate(self) -> None:
        with self._lock:
            for system in self._systems.values():
                for dependency in (*system.before, *system.after):
                    if dependency == system.name:
                        raise ValueError(f"System cannot order itself: {system.name}")
                    target = self._systems.get(dependency)
                    if target is None:
                        raise MissingDependencyError(
                            f"System {system.name!r} references unregistered system {dependency!r}")
                    if dependency in system.before and system.phase > target.phase:
                        raise ValueError(
                            f"{system.name!r} cannot run before {dependency!r}: phase order conflicts")
                    if dependency in system.after and system.phase < target.phase:
                        raise ValueError(
                            f"{system.name!r} cannot run after {dependency!r}: phase order conflicts")
            self._validate_acyclic()

    def _validate_acyclic(self) -> None:
        graph = {name: set() for name in self._systems}
        for system in self._systems.values():
            for target in system.before:
                graph[system.name].add(target)
            for source in system.after:
                graph[source].add(system.name)
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(name: str) -> None:
            if name in visiting:
                raise ValueError(f"System ordering cycle detected at {name!r}")
            if name in visited:
                return
            visiting.add(name)
            for target in graph[name]:
                visit(target)
            visiting.remove(name)
            visited.add(name)

        for name in graph:
            visit(name)

    def __iter__(self) -> Iterator[System]:
        return iter(self.snapshot())

    def __len__(self) -> int:
        with self._lock:
            return len(self._systems)

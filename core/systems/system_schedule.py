"""Deterministic, dependency-aware execution schedule for World systems."""
from __future__ import annotations

from collections.abc import Iterable

from core.scheduler import Phase
from .system import System
from .system_registry import SystemRegistry


class SystemSchedule:
    """Builds a stable topological order and runs systems for one frame phase."""

    def __init__(self, registry: SystemRegistry):
        if not isinstance(registry, SystemRegistry):
            raise TypeError("registry must be a SystemRegistry")
        self.registry = registry
        self._ordered: dict[Phase, tuple[System, ...]] = {}
        self.rebuild()

    def rebuild(self) -> None:
        self.registry.validate()
        systems = self.registry.snapshot()
        ordered: dict[Phase, tuple[System, ...]] = {}
        for phase in Phase:
            members = [system for system in systems if system.phase is phase]
            ordered[phase] = self._sort_phase(members)
        self._ordered = ordered

    @staticmethod
    def _sort_phase(systems: Iterable[System]) -> tuple[System, ...]:
        members = {system.name: system for system in systems}
        outgoing = {name: set() for name in members}
        indegree = {name: 0 for name in members}

        for system in members.values():
            for target in system.before:
                if target in members:
                    outgoing[system.name].add(target)
            for source in system.after:
                if source in members:
                    outgoing[source].add(system.name)

        for targets in outgoing.values():
            for target in targets:
                indegree[target] += 1

        ready = [system for name, system in members.items() if indegree[name] == 0]
        result: list[System] = []
        while ready:
            ready.sort(key=lambda item: (-item.priority, item.name))
            current = ready.pop(0)
            result.append(current)
            for target in sorted(outgoing[current.name]):
                indegree[target] -= 1
                if indegree[target] == 0:
                    ready.append(members[target])

        if len(result) != len(members):
            raise ValueError("System ordering cycle detected")
        return tuple(result)

    def systems_for(self, phase: Phase) -> tuple[System, ...]:
        return self._ordered[Phase(phase)]

    def run(self, phase: Phase, world, delta_time: float) -> int:
        if delta_time < 0:
            raise ValueError("delta_time must be non-negative")
        executed = 0
        for system in self.systems_for(phase):
            if system.run(world, delta_time):
                executed += 1
        return executed

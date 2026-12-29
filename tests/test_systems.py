"""Tests for World system registration and execution contracts."""

import unittest

from core import Phase, System, SystemRegistry, SystemSchedule
from core.errors import DuplicateRegistrationError, MissingDependencyError


class RecordingSystem(System):
    def __init__(self, name, calls, **kwargs):
        super().__init__(name=name, **kwargs)
        self.calls = calls

    def process(self, world, delta_time):
        self.calls.append((self.name, world, delta_time))


class SystemContractsTests(unittest.TestCase):
    def test_schedule_orders_dependencies_before_priority(self):
        calls = []
        registry = SystemRegistry()
        registry.register(RecordingSystem("input", calls, priority=0))
        registry.register(RecordingSystem("movement", calls, after=("input",), priority=100))
        registry.register(RecordingSystem("audio", calls, priority=10))
        schedule = SystemSchedule(registry)

        world = object()
        self.assertEqual(schedule.run(Phase.UPDATE, world, 0.25), 3)
        self.assertEqual([item[0] for item in calls], ["audio", "input", "movement"])
        self.assertTrue(all(item[1] is world for item in calls))
        self.assertTrue(all(item[2] == 0.25 for item in calls))

    def test_disabled_system_is_skipped(self):
        calls = []
        registry = SystemRegistry()
        registry.register(RecordingSystem("disabled", calls, enabled=False))
        self.assertEqual(SystemSchedule(registry).run(Phase.UPDATE, object(), 0.1), 0)
        self.assertEqual(calls, [])

    def test_registry_registers_interdependent_systems_atomically(self):
        calls = []
        registry = SystemRegistry()
        registry.register_many((
            RecordingSystem("movement", calls, after=("input",)),
            RecordingSystem("input", calls),
        ))
        schedule = SystemSchedule(registry)
        self.assertEqual(
            [system.name for system in schedule.systems_for(Phase.UPDATE)],
            ["input", "movement"],
        )

    def test_registry_rejects_duplicate_names(self):
        registry = SystemRegistry()
        registry.register(RecordingSystem("render", []))
        with self.assertRaises(DuplicateRegistrationError):
            registry.register(RecordingSystem("render", []))

    def test_registry_rejects_missing_ordering_dependency_atomically(self):
        registry = SystemRegistry()
        with self.assertRaises(MissingDependencyError):
            registry.register(RecordingSystem("movement", [], after=("input",)))
        self.assertEqual(len(registry), 0)

    def test_registry_rejects_ordering_cycles(self):
        registry = SystemRegistry()
        registry.register(RecordingSystem("input", []))
        registry.register(RecordingSystem("movement", [], after=("input",)))
        with self.assertRaises(ValueError):
            registry.register(RecordingSystem("input", [], after=("movement",)), replace=True)
        self.assertEqual(registry.get("input").after, ())

    def test_phase_ordering_is_validated(self):
        registry = SystemRegistry()
        registry.register(RecordingSystem("render", [], phase=Phase.RENDER))
        with self.assertRaises(ValueError):
            registry.register(RecordingSystem("update", [], phase=Phase.UPDATE,
                                              after=("render",)))

    def test_unregister_preserves_registry_when_dependents_exist(self):
        registry = SystemRegistry()
        registry.register(RecordingSystem("input", []))
        registry.register(RecordingSystem("movement", [], after=("input",)))
        with self.assertRaises(MissingDependencyError):
            registry.unregister("input")
        self.assertTrue(registry.contains("input"))

    def test_schedule_rebuild_picks_up_new_registrations(self):
        calls = []
        registry = SystemRegistry()
        registry.register(RecordingSystem("first", calls))
        schedule = SystemSchedule(registry)
        registry.register(RecordingSystem("second", calls, priority=5))
        schedule.rebuild()
        self.assertEqual([item.name for item in schedule.systems_for(Phase.UPDATE)],
                         ["second", "first"])

    def test_negative_delta_is_rejected(self):
        schedule = SystemSchedule(SystemRegistry())
        with self.assertRaises(ValueError):
            schedule.run(Phase.UPDATE, object(), -0.1)


if __name__ == "__main__":
    unittest.main()

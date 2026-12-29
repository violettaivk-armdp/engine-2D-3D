"""End-to-end runtime composition tests."""

import unittest

from core import EngineRuntime, Phase, System
from core.systems.scene import Scene, SceneFactory, SceneManager


class RecordingSystem(System):
    def __init__(self, name, calls, **kwargs):
        super().__init__(name=name, **kwargs)
        self.calls = calls

    def process(self, world, delta_time):
        self.calls.append((self.name, world, delta_time))


class RuntimeOrchestrationTests(unittest.TestCase):
    def test_runtime_executes_batched_system_graph_in_phase_order(self):
        world = object()
        calls = []
        runtime = EngineRuntime(world=world)
        runtime.register_systems((
            RecordingSystem("movement", calls, after=("input",)),
            RecordingSystem("input", calls),
            RecordingSystem("render", calls, phase=Phase.RENDER),
        ))

        runtime.initialize()
        runtime.start()
        runtime.advance(0.25)
        runtime.render_phase(0.25)
        runtime.late_phase(0.25)

        self.assertEqual([item[0] for item in calls], ["input", "movement", "render"])
        self.assertTrue(all(item[1] is world for item in calls))
        self.assertTrue(all(item[2] == 0.25 for item in calls))
        runtime.dispose()

    def test_system_lifecycle_restarts_when_runtime_restarts(self):
        calls = []
        runtime = EngineRuntime(world=object())
        runtime.register_system(RecordingSystem("update", calls))
        runtime.initialize()
        runtime.start()
        runtime.advance(0.1)
        runtime.stop()
        runtime.start()
        runtime.advance(0.1)
        self.assertEqual(len(calls), 2)
        runtime.dispose()

    def test_runtime_rejects_system_execution_without_world(self):
        runtime = EngineRuntime()
        runtime.register_system(RecordingSystem("update", []))
        runtime.initialize()
        runtime.start()
        with self.assertRaisesRegex(RuntimeError, "no World"):
            runtime.advance(0.1)
        runtime.dispose()

    def test_scene_transitions_commit_at_runtime_frame_boundary(self):
        factory = SceneFactory()
        factory.register("next", lambda payload: Scene(payload, name="next"))
        manager = SceneManager(factory)
        manager.set_initial(Scene("initial", name="initial"))
        runtime = EngineRuntime(scene_manager=manager)
        runtime.initialize()
        runtime.start()

        manager.request_transition("next", payload="next-world")
        runtime.advance(0.1)

        self.assertEqual(manager.active_scene.name, "next")
        self.assertEqual(manager.active_scene.world, "next-world")
        runtime.dispose()

    def test_diagnostics_cover_advance_render_and_late_phases(self):
        class Diagnostics:
            def __init__(self):
                self.phases = []
                self.frames = []

            def begin_frame(self, index, delta):
                self.frames.append(("begin", index, delta))

            def phase(self, name, elapsed):
                self.phases.append(name)

            def metric(self, name, value):
                pass

            def end_frame(self, work, loop):
                self.frames.append(("end", work, loop))

            def close(self):
                pass

        diagnostics = Diagnostics()
        runtime = EngineRuntime(diagnostics=diagnostics)
        runtime.initialize()
        runtime.start()
        runtime.advance(0.1)
        runtime.render_phase(0.1)
        runtime.late_phase(0.1)

        self.assertEqual(diagnostics.frames[0], ("begin", 1, 0.1))
        self.assertEqual(diagnostics.frames[-1][0], "end")
        self.assertIn("render", diagnostics.phases)
        self.assertIn("late", diagnostics.phases)
        runtime.dispose()


if __name__ == "__main__":
    unittest.main()

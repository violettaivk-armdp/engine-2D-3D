""""Tests for scene ownership and deferred transitions."""

import unittest

from core import Scene, SceneFactory, SceneManager, SceneState
from core.systems.scene import SceneTransitionQueue


class TestScene(Scene):
    def __init__(self, label, events):
        super().__init__(object(), name=label)
        self.events = events

    def on_world_initialize(self):
        self.events.append((self.name, "initialize"))

    def on_activate(self):
        self.events.append((self.name, "activate"))

    def on_pause(self):
        self.events.append((self.name, "pause"))

    def on_dispose(self):
        self.events.append((self.name, "dispose"))


class SceneContractsTests(unittest.TestCase):
    def test_manager_preserves_injected_empty_transition_queue(self):
        queue = SceneTransitionQueue()
        manager = SceneManager(transition_queue=queue)
        self.assertIs(manager.transitions, queue)

    def test_scene_lifecycle_states(self):
        scene = TestScene("menu", [])
        self.assertEqual(scene.scene_state, SceneState.CREATED)
        scene.initialize()
        self.assertEqual(scene.scene_state, SceneState.CREATED)
        scene.start()
        self.assertEqual(scene.scene_state, SceneState.ACTIVE)
        scene.stop()
        self.assertEqual(scene.scene_state, SceneState.PAUSED)
        scene.start()
        self.assertEqual(scene.scene_state, SceneState.ACTIVE)
        scene.stop()
        scene.dispose()
        self.assertEqual(scene.scene_state, SceneState.DESTROYED)

    def test_factory_validates_builder_result(self):
        factory = SceneFactory()
        factory.register("menu", lambda payload: TestScene("menu", []))
        self.assertIsInstance(factory.create("menu"), Scene)
        factory.register("bad", lambda payload: object())
        with self.assertRaises(TypeError):
            factory.create("bad")

    def test_transition_is_deferred_until_commit(self):
        events = []
        factory = SceneFactory()
        factory.register("game", lambda payload: TestScene("game", events))
        manager = SceneManager(factory)
        first = TestScene("menu", events)
        manager.set_initial(first)
        manager.request_transition("game")
        self.assertIs(manager.active_scene, first)
        self.assertEqual(len(manager.transitions), 1)
        self.assertEqual(manager.commit_pending(), 1)
        self.assertEqual(manager.active_scene.name, "game")
        self.assertEqual(first.scene_state, SceneState.DESTROYED)

    def test_failed_factory_keeps_active_scene_and_pending_transition(self):
        manager = SceneManager()
        first = TestScene("menu", [])
        manager.set_initial(first)
        manager.request_transition("missing")
        with self.assertRaises(KeyError):
            manager.commit_pending()
        self.assertIs(manager.active_scene, first)
        self.assertEqual(len(manager.transitions), 1)
        self.assertEqual(manager.transitions.peek().target, "missing")

    def test_failed_scene_initialization_can_be_retried(self):
        events = []
        attempts = 0

        def build(payload):
            nonlocal attempts
            attempts += 1
            scene = TestScene("game", events)
            if attempts == 1:
                original_initialize = scene.initialize

                def fail_once():
                    raise RuntimeError("temporary initialization failure")

                scene.initialize = fail_once
            return scene

        factory = SceneFactory()
        factory.register("game", build)
        manager = SceneManager(factory)
        first = TestScene("menu", events)
        manager.set_initial(first)
        manager.request_transition("game")

        with self.assertRaisesRegex(RuntimeError, "temporary initialization failure"):
            manager.commit_pending()
        self.assertIs(manager.active_scene, first)
        self.assertEqual(len(manager.transitions), 1)

        self.assertEqual(manager.commit_pending(), 1)
        self.assertEqual(manager.active_scene.name, "game")
        self.assertEqual(len(manager.transitions), 0)

    def test_transition_limit_preserves_remaining_requests(self):
        events = []
        factory = SceneFactory()
        factory.register("one", lambda payload: TestScene("one", events))
        factory.register("two", lambda payload: TestScene("two", events))
        manager = SceneManager(factory)
        manager.set_initial(TestScene("start", events))
        manager.request_transition("one")
        manager.request_transition("two")
        self.assertEqual(manager.commit_pending(limit=1), 1)
        self.assertEqual(len(manager.transitions), 1)
        self.assertEqual(manager.commit_pending(), 1)
        self.assertEqual(manager.active_scene.name, "two")


if __name__ == "__main__":
    unittest.main()
"
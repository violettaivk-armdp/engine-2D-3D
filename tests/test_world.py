"""End-to-end tests for World ownership, hierarchy, physics and camera."""
import unittest

from core.lifecycle import LifecycleState
from core.runtime import EngineRuntime
from core.systems.scene import SceneManager
from core.scheduler import Phase
from core.systems.scene import Scene
from core.world import (World, Component, BoxCollider, CollisionSystem,
                        RigidBody2D, PhysicsSystem, Camera2D)


class Probe(Component):
    def __init__(self):
        super().__init__()
        self.events=[]
    def on_attach(self, entity): self.events.append(("attach", entity.id))
    def on_detach(self, entity): self.events.append(("detach", entity.id))
    def on_start(self): self.events.append(("start", self.entity.id))
    def on_stop(self): self.events.append(("stop", self.entity.id))


class WorldTests(unittest.TestCase):
    def test_dispatch_runs_on_owner_thread_and_isolates_failures(self):
        import threading

        world = World()
        owner = threading.get_ident()
        applied = []
        futures = []

        def producer():
            futures.append(world.dispatch(lambda: applied.append(threading.get_ident())))
            futures.append(world.dispatch(lambda: (_ for _ in ()).throw(ValueError("bad command"))))
            futures.append(world.dispatch(lambda: applied.append("after error")))

        thread = threading.Thread(target=producer)
        thread.start()
        thread.join()
        self.assertEqual(applied, [])
        self.assertEqual(world.process_commands(), 3)
        self.assertEqual(applied, [owner, "after error"])
        self.assertTrue(futures[0].done())
        with self.assertRaises(ValueError):
            futures[1].result()
        self.assertIsNone(futures[2].result())

    def test_dispatch_rejects_drain_from_non_owner_thread(self):
        import threading

        world = World()
        errors = []
        thread = threading.Thread(target=lambda: self._capture_error(world.process_commands, errors))
        thread.start()
        thread.join()
        self.assertIsInstance(errors[0], RuntimeError)

    @staticmethod
    def _capture_error(callback, errors):
        try:
            callback()
        except BaseException as exc:
            errors.append(exc)

    def test_entity_create_component_remove_and_destroy(self):
        world=World()
        entity=world.create_entity("player")
        component=entity.add_component(Probe())
        world.initialize(); world.start()
        self.assertEqual(component.state, LifecycleState.STARTED)
        self.assertTrue(entity.remove_component(Probe))
        self.assertEqual(component.events[-2:], [("stop", entity.id), ("detach", entity.id)])
        self.assertTrue(world.destroy_entity(entity))
        self.assertEqual(world.entity_count, 0)

    def test_hierarchy_propagates_transform_and_preserves_world_position(self):
        world=World()
        parent=world.create_entity("parent")
        child=world.create_entity("child")
        parent.transform.position=(10, 20)
        child.transform.position=(3, 4)
        child.set_parent(parent)
        self.assertEqual(child.transform.world[:2], (13.0, 24.0))
        grandparent=world.create_entity("grandparent")
        grandparent.transform.position=(100, 100)
        parent.set_parent(grandparent)
        self.assertEqual(child.transform.world[:2], (103.0, 104.0))
        child.set_parent(None, keep_world=True)
        self.assertEqual(child.transform.world[:2], (103.0, 104.0))
        with self.assertRaises(ValueError): parent.set_parent(child)

    def test_scene_requires_and_owns_world_lifecycle(self):
        with self.assertRaises(TypeError): Scene(1)
        world=World()
        scene=Scene(world, name="level")
        scene.initialize(); scene.start()
        self.assertEqual(world.state, LifecycleState.STARTED)
        scene.stop(); self.assertEqual(world.state, LifecycleState.STOPPED)
        scene.dispose(); self.assertEqual(world.state, LifecycleState.DISPOSED)

    def test_fixed_step_physics_and_collision_system(self):
        world=World()
        world.register_system(CollisionSystem())
        world.register_system(PhysicsSystem(gravity=(0, 0)))
        first=world.create_entity("moving")
        first.transform.position=(0, 0)
        first.add_component(BoxCollider(2, 2))
        first.add_component(RigidBody2D(velocity=(10, 0)))
        second=world.create_entity("wall")
        second.transform.position=(1.5, 0)
        second.add_component(BoxCollider(2, 2))
        second.add_component(RigidBody2D(is_static=True))
        world.initialize(); world.start()
        world.advance(1/60, fixed_delta=1/60)
        collisions=world.systems.get("collisions").collisions
        self.assertEqual(len(collisions), 1)
        self.assertLess(first.transform.x, 1.0)

    def test_runtime_drives_active_world_systems(self):
        world=World()
        world.register_system(PhysicsSystem(gravity=(0, 0)))
        entity=world.create_entity("actor")
        body=entity.add_component(RigidBody2D(velocity=(60, 0)))
        manager=SceneManager()
        manager.set_initial(Scene(world, name="runtime-world"))
        runtime=EngineRuntime(scene_manager=manager, fixed_delta=1/60)
        runtime.initialize(); runtime.start()
        runtime.advance(1/60)
        self.assertAlmostEqual(entity.transform.x, 1.0)
        runtime.stop(); runtime.dispose()

    def test_camera_round_trip(self):
        world=World()
        entity=world.create_entity("camera")
        entity.transform.position=(20, 30)
        camera=entity.add_component(Camera2D(viewport=(800, 600), zoom=2))
        point=(45, 55)
        self.assertEqual(camera.screen_to_world(camera.world_to_screen(point)), point)


if __name__ == "__main__": unittest.main()

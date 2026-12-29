"""Contract tests for the engine-independent core package."""

import unittest

from core import (
    GpuResourceId, ResourceObjectId, Configuration, ConfigField, DependencyContainer, EntityId, Err, Event,
    EventHub, EventQueue, FixedStepAccumulator, Lifecycle, LifecycleState,
    EngineRuntime, MonotonicClock, Ok, Phase, Scheduler, TimeStep,
)
from core.errors import DependencyCycleError, LifecycleError, MissingDependencyError
from render.resources import GpuResource


class CoreContractsTests(unittest.TestCase):
    def test_identifier_round_trip(self):
        identifier = EntityId.new("entity")
        self.assertEqual(str(EntityId.parse(str(identifier), "entity")), str(identifier))

    def test_resource_identity_types_are_distinct(self):
        runtime_id = ResourceObjectId.new("texture")
        gpu_id = GpuResourceId.new("texture")
        self.assertIsNot(type(runtime_id), type(gpu_id))
        self.assertNotEqual(runtime_id, gpu_id)

    def test_result_success_and_failure(self):
        self.assertTrue(Ok(None).is_ok)
        self.assertEqual(Ok(4).map(lambda value: value * 2).unwrap(), 8)
        with self.assertRaises(ValueError):
            Err(ValueError("invalid")).unwrap()

    def test_configuration_validation_and_defaults(self):
        config = Configuration(
            {"width": 640},
            {
                "width": ConfigField(int, validator=lambda value: value > 0),
                "fullscreen": ConfigField(bool, required=False, default=False),
            },
        )
        config.validate()
        self.assertFalse(config.get("fullscreen"))
        self.assertEqual(config.require("width"), 640)

    def test_fixed_step_accumulator(self):
        accumulator = FixedStepAccumulator(0.1, max_steps=4)
        self.assertEqual(accumulator.consume(0.25), 2)
        self.assertAlmostEqual(accumulator.interpolation, 0.5)

    def test_scheduler_phase_priority_and_cancellation(self):
        scheduler = Scheduler()
        calls = []
        scheduler.schedule(lambda dt: calls.append("low"), priority=0)
        handle = scheduler.schedule(lambda dt: calls.append("high"), priority=5)
        scheduler.schedule(lambda dt: calls.append("other"), phase=Phase.RENDER)
        handle.cancel()
        scheduler.run(Phase.UPDATE, 1 / 60)
        self.assertEqual(calls, ["low"])

    def test_event_hub_snapshot_dispatch(self):
        hub = EventHub()
        received = []
        subscription = hub.subscribe("ready", lambda event: received.append(event.payload))
        self.assertEqual(hub.publish(Event("ready", 7)), 1)
        subscription.cancel()
        hub.publish("ready", 8)
        self.assertEqual(received, [7])

    def test_event_queue_fifo_and_drain_limit(self):
        queue = EventQueue(3)
        queue.put("a")
        queue.put("b")
        queue.put("c")
        self.assertEqual(queue.drain(2), ["a", "b"])
        self.assertEqual(queue.get(), "c")

    def test_lifecycle_transitions(self):
        lifecycle = Lifecycle()
        lifecycle.initialize()
        lifecycle.start()
        lifecycle.stop()
        lifecycle.dispose()
        self.assertEqual(lifecycle.state, LifecycleState.DISPOSED)
        lifecycle.dispose()

    def test_lifecycle_dispose_failure_can_be_retried(self):
        class Component(Lifecycle):
            def __init__(self):
                super().__init__()
                self.attempts = 0

            def on_dispose(self):
                self.attempts += 1
                if self.attempts == 1:
                    raise RuntimeError("partial cleanup")

        component = Component()
        component.initialize()
        with self.assertRaisesRegex(RuntimeError, "partial cleanup"):
            component.dispose()
        self.assertEqual(component.state, LifecycleState.DISPOSE_FAILED)
        component.dispose()
        self.assertEqual(component.state, LifecycleState.DISPOSED)
        self.assertEqual(component.attempts, 2)

    def test_lifecycle_failed_cleanup_resumes_and_runs_completed_steps_once(self):
        calls = []

        class Component(Lifecycle):
            def __init__(self):
                super().__init__()
                self.fail = True

            def on_dispose(self):
                self.dispose_step("release-a", lambda: calls.append("a"))
                if self.fail:
                    self.fail = False
                    raise RuntimeError("release-b failed")
                self.dispose_step("release-b", lambda: calls.append("b"))

        component = Component()
        component.initialize()
        with self.assertRaisesRegex(RuntimeError, "release-b failed"):
            component.dispose()
        self.assertEqual(component.state, LifecycleState.DISPOSE_FAILED)
        self.assertIsInstance(component.dispose_error, RuntimeError)
        component.dispose()
        self.assertEqual(component.state, LifecycleState.DISPOSED)
        self.assertEqual(calls, ["a", "b"])
        self.assertIsNone(component.dispose_error)

    def test_lifecycle_stop_failure_is_retryable(self):
        class Component(Lifecycle):
            def __init__(self):
                super().__init__()
                self.stop_attempts = 0

            def on_stop(self):
                self.stop_attempts += 1
                if self.stop_attempts == 1:
                    raise RuntimeError("stop failed")

        component = Component()
        component.initialize()
        component.start()
        with self.assertRaisesRegex(RuntimeError, "stop failed"):
            component.dispose()
        self.assertEqual(component.state, LifecycleState.DISPOSE_FAILED)
        component.dispose()
        self.assertEqual(component.state, LifecycleState.DISPOSED)
        self.assertEqual(component.stop_attempts, 2)

    def test_lifecycle_cleanup_step_requires_disposal(self):
        lifecycle = Lifecycle()
        with self.assertRaises(LifecycleError):
            lifecycle.dispose_step("invalid", lambda: None)

    def test_dependency_container_replacement_disposes_existing_singleton(self):
        calls = []

        class Service:
            def __init__(self, label):
                self.label = label

            def dispose(self):
                calls.append(self.label)

        container = DependencyContainer()
        old = Service("old")
        new = Service("new")
        container.register_instance("service", old, owned=True)
        container.register_instance("service", new, replace=True, owned=True)
        self.assertEqual(calls, ["old"])
        self.assertIs(container.resolve("service"), new)
        container.close()
        self.assertEqual(calls, ["old", "new"])

    def test_dependency_container_clear_continues_after_disposal_error(self):
        calls = []

        class Service:
            def __init__(self, label, fail=False):
                self.label = label
                self.fail = fail

            def dispose(self):
                calls.append(self.label)
                if self.fail:
                    self.fail = False
                    raise RuntimeError(self.label)

        container = DependencyContainer()
        container.register_instance("first", Service("first", fail=True), owned=True)
        container.register_instance("second", Service("second"), owned=True)
        with self.assertRaises(ExceptionGroup):
            container.clear(dispose=True)
        self.assertCountEqual(calls, ["first", "second"])
        container.close()
        self.assertEqual(calls.count("first"), 2)
        self.assertEqual(calls.count("second"), 1)

    def test_dependency_container_scope_owns_only_local_instances(self):
        calls = []

        class Service:
            def __init__(self, label):
                self.label = label

            def dispose(self):
                calls.append(self.label)

        root = DependencyContainer()
        root.register_instance("root", Service("root"), owned=True)
        child = root.create_scope("scene")
        child.register_instance("scene", Service("scene"), owned=True)
        self.assertIs(child.resolve("root"), root.resolve("root"))
        child.close()
        self.assertEqual(calls, ["scene"])
        self.assertFalse(root.closed)
        root.close()
        self.assertEqual(calls, ["scene", "root"])

    def test_dependency_container_disposes_dependents_before_dependencies(self):
        calls = []

        class Service:
            def __init__(self, label):
                self.label = label

            def dispose(self):
                calls.append(self.label)

        container = DependencyContainer()
        container.register_instance("database", Service("database"), owned=True)
        container.register_instance(
            "repository", Service("repository"), owned=True, dependencies=("database",)
        )
        container.register_instance(
            "controller", Service("controller"), owned=True, dependencies=("repository",)
        )
        container.close()
        self.assertEqual(calls, ["controller", "repository", "database"])

    def test_dependency_container_replacement_failure_preserves_registration(self):
        class Service:
            def dispose(self):
                raise RuntimeError("cannot release")

        container = DependencyContainer()
        old = Service()
        container.register_instance("service", old, owned=True)
        with self.assertRaisesRegex(RuntimeError, "cannot release"):
            container.register_instance("service", object(), replace=True)
        self.assertIs(container.resolve("service"), old)

    def test_runtime_disposes_dependency_container(self):
        calls = []

        class Service:
            def dispose(self):
                calls.append("disposed")

        runtime = EngineRuntime()
        runtime.container.register_instance("service", Service(), owned=True)
        runtime.initialize()
        runtime.start()
        runtime.dispose()
        self.assertEqual(calls, ["disposed"])
        self.assertTrue(runtime.container.closed)

    def test_dependency_container_transient_instances_are_disposed(self):
        calls = []

        class Service:
            def dispose(self):
                calls.append("disposed")

        container = DependencyContainer()
        container.register("service", Service, lifetime="transient")
        container.resolve("service")
        container.resolve("service")
        container.close()
        self.assertEqual(calls, ["disposed", "disposed"])

    def test_dependency_container_parent_lookup_does_not_cache_parent_instance(self):
        root = DependencyContainer()
        instance = object()
        root.register_instance("shared", instance, owned=True)
        child = root.create_scope()
        self.assertIs(child.resolve("shared"), instance)
        child.close()
        self.assertIs(root.resolve("shared"), instance)
        root.close()

    def test_dependency_container_closed_scope_rejects_resolution(self):
        container = DependencyContainer()
        container.close()
        with self.assertRaises(RuntimeError):
            container.resolve("anything")

    def test_dependency_container_transient_dependency_order(self):
        calls = []

        class Service:
            def __init__(self, label):
                self.label = label

            def dispose(self):
                calls.append(self.label)

        container = DependencyContainer()
        container.register("dependency", lambda: Service("dependency"), lifetime="transient")
        container.register(
            "owner", lambda: Service("owner"), lifetime="transient", dependencies=("dependency",)
        )
        container.resolve("owner")
        container.close()
        self.assertEqual(calls, ["owner", "dependency"])

    def test_dependency_container_clear_retry_keeps_failed_instances(self):
        calls = []

        class Service:
            def __init__(self):
                self.fail = True

            def dispose(self):
                calls.append("attempt")
                if self.fail:
                    self.fail = False
                    raise RuntimeError("temporary")

        container = DependencyContainer()
        service = Service()
        container.register_instance("service", service, owned=True)
        with self.assertRaises(ExceptionGroup):
            container.clear(dispose=True)
        container.close()
        self.assertEqual(calls, ["attempt", "attempt"])

    def test_dependency_container_clear_non_disposing_drops_owned_instances(self):
        calls = []

        class Service:
            def dispose(self):
                calls.append("disposed")

        container = DependencyContainer()
        container.register_instance("service", Service(), owned=True)
        container.clear(dispose=False)
        container.close()
        self.assertEqual(calls, [])

    def test_dependency_container_lifetimes_and_cycles(self):
        container = DependencyContainer()
        container.register("singleton", object)
        self.assertIs(container.resolve("singleton"), container.resolve("singleton"))
        container.register("transient", object, lifetime="transient")
        self.assertIsNot(container.resolve("transient"), container.resolve("transient"))
        container.register("a", lambda: container.resolve("b"))
        container.register("b", lambda: container.resolve("a"))
        with self.assertRaises(DependencyCycleError):
            container.resolve("a")
        with self.assertRaises(MissingDependencyError):
            container.resolve("missing")



    def test_dependency_container_aliases_share_one_owned_instance_and_all_edges(self):
        calls = []

        class Service:
            def __init__(self, label):
                self.label = label

            def dispose(self):
                calls.append(self.label)

        container = DependencyContainer()
        first_dependency = Service("first")
        second_dependency = Service("second")
        shared = Service("shared")
        container.register_instance("first", first_dependency, owned=True)
        container.register_instance("second", second_dependency, owned=True)
        container.register_instance(
            "primary", shared, owned=True, dependencies=("first",)
        )
        container.register_instance(
            "alias", shared, owned=True, dependencies=("second",)
        )

        self.assertIs(container.resolve("primary"), shared)
        self.assertIs(container.resolve("alias"), shared)
        container.close()

        self.assertEqual(calls.count("shared"), 1)
        self.assertEqual(calls.count("first"), 1)
        self.assertEqual(calls.count("second"), 1)
        self.assertLess(calls.index("shared"), calls.index("first"))
        self.assertLess(calls.index("shared"), calls.index("second"))

    def test_dependency_container_replacing_one_alias_keeps_shared_instance_owned(self):
        calls = []

        class Service:
            def __init__(self, label):
                self.label = label

            def dispose(self):
                calls.append(self.label)

        container = DependencyContainer()
        shared = Service("shared")
        replacement = Service("replacement")
        container.register_instance("primary", shared, owned=True)
        container.register_instance("alias", shared, owned=True)
        container.register_instance("primary", replacement, replace=True, owned=True)

        self.assertEqual(calls, [])
        self.assertIs(container.resolve("alias"), shared)
        self.assertIs(container.resolve("primary"), replacement)
        container.close()
        self.assertEqual(calls.count("shared"), 1)
        self.assertEqual(calls.count("replacement"), 1)

    def test_dependency_container_alias_dependencies_are_rebuilt_for_every_key(self):
        calls = []

        class Service:
            def __init__(self, label):
                self.label = label

            def dispose(self):
                calls.append(self.label)

        container = DependencyContainer()
        dependency_a = Service("A")
        dependency_b = Service("B")
        shared = Service("shared")
        container.register_instance("dep_a", dependency_a, owned=True)
        container.register_instance("dep_b", dependency_b, owned=True)
        container.register_instance("first_alias", shared, owned=True, dependencies=("dep_a",))
        container.register_instance("second_alias", shared, owned=True, dependencies=("dep_b",))

        container._dependencies[id(shared)].clear()
        container._disposal_order()
        self.assertEqual(
            container._dependencies[id(shared)],
            {id(dependency_a), id(dependency_b)},
        )
        container.close()
        self.assertLess(calls.index("shared"), calls.index("A"))
        self.assertLess(calls.index("shared"), calls.index("B"))

    def test_dependency_container_mixed_lifetimes_follow_instance_dependency_order(self):
        calls = []

        class Service:
            def __init__(self, label):
                self.label = label

            def dispose(self):
                calls.append(self.label)

        container = DependencyContainer()
        container.register("c", lambda: Service("C"))
        container.register(
            "b", lambda: Service("B"), lifetime="transient", dependencies=("c",)
        )
        container.register("a", lambda: Service("A"), dependencies=("b",))
        container.resolve("a")
        container.close()
        self.assertEqual(calls, ["A", "B", "C"])

    def test_dependency_container_failed_dependent_keeps_its_dependencies_alive(self):
        calls = []

        class Service:
            def __init__(self, label, fail=False):
                self.label = label
                self.fail = fail

            def dispose(self):
                calls.append(self.label)
                if self.fail:
                    self.fail = False
                    raise RuntimeError(self.label)

        container = DependencyContainer()
        container.register("c", lambda: Service("C"))
        container.register(
            "b", lambda: Service("B", fail=True), lifetime="transient",
            dependencies=("c",),
        )
        container.register("a", lambda: Service("A"), dependencies=("b",))
        container.register("independent", lambda: Service("independent"))
        container.resolve("a")
        independent = container.resolve("independent")
        dependent = next(
            instance for instance in container._owned.values()
            if instance.label == "B"
        )
        dependency = next(
            instance for instance in container._owned.values()
            if instance.label == "C"
        )

        with self.assertRaises(ExceptionGroup) as raised:
            container.close()

        self.assertEqual(len(raised.exception.exceptions), 1)
        self.assertIsInstance(raised.exception.exceptions[0], RuntimeError)
        self.assertEqual(str(raised.exception.exceptions[0]), "B")
        self.assertEqual(calls, ["A", "B", "independent"])
        self.assertIn(id(dependent), container._owned)
        self.assertIn(id(dependency), container._owned)
        self.assertNotIn(id(independent), container._owned)

        container.close()

        self.assertEqual(calls, ["A", "B", "independent", "B", "C"])
        self.assertFalse(container._owned)

    def test_dependency_container_tracks_each_transient_dependency_instance(self):
        calls = []

        class Service:
            def __init__(self, label):
                self.label = label

            def dispose(self):
                calls.append(self.label)

        container = DependencyContainer()
        container.register("leaf", lambda: Service("leaf"), lifetime="transient")
        container.register(
            "owner", lambda: Service("owner"), lifetime="transient",
            dependencies=("leaf",),
        )
        first = container.resolve("owner")
        second = container.resolve("owner")
        self.assertIsNot(first, second)
        container.close()
        self.assertEqual(calls, ["owner", "leaf", "owner", "leaf"])

    def test_dependency_container_alias_resolution_does_not_create_self_dependency(self):
        calls = []

        class Service:
            def dispose(self):
                calls.append("disposed")

        container = DependencyContainer()
        shared = Service()
        container.register_instance("alias", shared, owned=True)
        container.register("owner", lambda: container.resolve("alias"))

        self.assertIs(container.resolve("owner"), shared)
        self.assertEqual(container._dependencies[id(shared)], set())
        container.close()
        self.assertEqual(calls, ["disposed"])

    def test_dependency_container_dynamic_singleton_dependency_is_recorded_once(self):
        calls = []

        class Service:
            def __init__(self, label):
                self.label = label

            def dispose(self):
                calls.append(self.label)

        container = DependencyContainer()
        dependency = Service("dependency")
        container.register_instance("dependency", dependency, owned=True)
        owner = Service("owner")

        def create_owner():
            container.resolve("dependency")
            return owner

        container.register("owner", create_owner)
        self.assertIs(container.resolve("owner"), owner)
        self.assertIs(container.resolve("owner"), owner)
        self.assertEqual(container._dependencies[id(owner)], {id(dependency)})
        container.close()
        self.assertEqual(calls, ["owner", "dependency"])

    def test_dependency_container_declared_and_dynamic_edges_are_independent_on_replace(self):
        calls = []

        class Service:
            def __init__(self, label):
                self.label = label

            def dispose(self):
                calls.append(self.label)

        container = DependencyContainer()
        declared = Service("declared")
        dynamic = Service("dynamic")
        owner = Service("owner")
        container.register_instance("declared", declared, owned=True)
        container.register_instance("dynamic", dynamic, owned=True)

        def create_owner():
            container.resolve("dynamic")
            return owner

        container.register("owner", create_owner, dependencies=("declared",))
        container.resolve("owner")
        self.assertEqual(
            container._declared_edges[id(owner)], {"owner": {id(declared)}}
        )
        self.assertEqual(
            container._dependencies[id(owner)], {id(declared), id(dynamic)}
        )
        self.assertEqual(
            container._runtime_dependencies[id(owner)], {id(dynamic)}
        )

        container.register("owner", lambda: Service("replacement"), replace=True)
        self.assertNotIn(id(owner), container._owned)
        container.close()
        self.assertCountEqual(calls, ["owner", "declared", "dynamic", "replacement"])

    def test_dependency_container_dynamic_singleton_transient_singleton_chain(self):
        calls = []

        class Service:
            def __init__(self, label):
                self.label = label

            def dispose(self):
                calls.append(self.label)

        container = DependencyContainer()
        singleton = Service("singleton")
        container.register_instance("singleton", singleton, owned=True)

        def create_transient():
            container.resolve("singleton")
            return Service("transient")

        container.register("transient", create_transient, lifetime="transient")

        def create_owner():
            container.resolve("transient")
            return Service("owner")

        container.register("owner", create_owner)
        owner = container.resolve("owner")
        self.assertIs(container.resolve("owner"), owner)

        transient = next(
            instance for instance in container._owned.values()
            if instance.label == "transient"
        )
        self.assertEqual(
            container._dependencies[id(owner)], {id(transient)}
        )
        self.assertEqual(
            container._dependencies[id(transient)], {id(singleton)}
        )
        container.close()
        self.assertEqual(calls, ["owner", "transient", "singleton"])

    def test_dependency_container_transient_owners_keep_their_own_dependency_instances(self):
        calls = []

        class Service:
            def __init__(self, label):
                self.label = label

            def dispose(self):
                calls.append(self.label)

        container = DependencyContainer()
        container.register("dependency", lambda: Service("dependency"), lifetime="transient")
        container.register(
            "owner", lambda: Service("owner"), lifetime="transient",
            dependencies=("dependency",),
        )
        first = container.resolve("owner")
        second = container.resolve("owner")
        first_dependency = next(
            dependency_id
            for dependency_id in container._dependencies[id(first)]
        )
        second_dependency = next(
            dependency_id
            for dependency_id in container._dependencies[id(second)]
        )
        self.assertNotEqual(first_dependency, second_dependency)
        self.assertEqual(container._dependencies[id(first)], {first_dependency})
        self.assertEqual(container._dependencies[id(second)], {second_dependency})
        container.close()
        self.assertEqual(calls, ["owner", "dependency", "owner", "dependency"])

    def test_dependency_container_replacing_alias_removes_only_its_declared_edges(self):
        calls = []

        class Service:
            def __init__(self, label):
                self.label = label

            def dispose(self):
                calls.append(self.label)

        container = DependencyContainer()
        dependency_a = Service("A")
        dependency_b = Service("B")
        shared = Service("shared")
        replacement = Service("replacement")
        container.register_instance("a", dependency_a, owned=True)
        container.register_instance("b", dependency_b, owned=True)
        container.register_instance(
            "first", shared, owned=True, dependencies=("a",)
        )
        container.register_instance(
            "second", shared, owned=True, dependencies=("b",)
        )

        container.register_instance("first", replacement, replace=True, owned=True)
        container._rebuild_declared_edges()
        self.assertEqual(
            container._declared_edges[id(shared)], {"second": {id(dependency_b)}}
        )
        self.assertEqual(
            container._dependencies[id(shared)], {id(dependency_b)}
        )
        container.close()
        self.assertLess(calls.index("shared"), calls.index("B"))
        self.assertEqual(calls.count("shared"), 1)
        self.assertEqual(calls.count("replacement"), 1)

    def test_dependency_container_replace_rejects_live_declared_and_dynamic_dependencies(self):
        class Service:
            def dispose(self):
                pass

        for dynamic in (False, True):
            with self.subTest(dynamic=dynamic):
                container = DependencyContainer()
                original = Service()
                replacement = Service()
                container.register_instance("dependency", original, owned=True)

                def create_owner():
                    if dynamic:
                        container.resolve("dependency")
                    return Service()

                container.register(
                    "owner", create_owner,
                    dependencies=() if dynamic else ("dependency",),
                )
                container.resolve("owner")

                with self.assertRaisesRegex(RuntimeError, "dependents are still alive"):
                    container.register_instance(
                        "dependency", replacement, replace=True, owned=True
                    )
                self.assertIs(container.resolve("dependency"), original)
                container.close()

    def test_dependency_container_provider_exception_keeps_resolved_dependencies_owned(self):
        calls = []

        class Service:
            def __init__(self, label):
                self.label = label

            def dispose(self):
                calls.append(self.label)

        container = DependencyContainer()
        container.register(
            "transient", lambda: Service("transient"), lifetime="transient"
        )

        def failing_provider():
            container.resolve("transient")
            raise RuntimeError("provider failed")

        container.register("owner", failing_provider)
        with self.assertRaisesRegex(RuntimeError, "provider failed"):
            container.resolve("owner")
        container.close()
        self.assertEqual(calls, ["transient"])

    def test_dependency_container_declared_transient_chain_survives_nested_resolution(self):
        calls = []

        class Service:
            def __init__(self, label):
                self.label = label

            def dispose(self):
                calls.append(self.label)

        container = DependencyContainer()
        container.register("leaf", lambda: Service("leaf"))
        container.register(
            "middle", lambda: Service("middle"), lifetime="transient",
            dependencies=("leaf",),
        )
        container.register(
            "root", lambda: Service("root"), dependencies=("middle",)
        )
        root = container.resolve("root")
        middle_id = next(
            instance_id for instance_id, instance in container._owned.items()
            if instance.label == "middle"
        )
        leaf_id = next(
            instance_id for instance_id, instance in container._owned.items()
            if instance.label == "leaf"
        )
        self.assertEqual(container._dependencies[id(root)], {middle_id})
        self.assertEqual(container._dependencies[middle_id], {leaf_id})
        container.close()
        self.assertEqual(calls, ["root", "middle", "leaf"])

    def test_clock_and_timestep(self):
        self.assertGreaterEqual(MonotonicClock().now(), 0)
        self.assertTrue(TimeStep.fixed_step(1 / 60).fixed)

    def test_runtime_queues_events_and_runs_frame_phases(self):
        runtime = EngineRuntime()
        received = []
        phases = []
        runtime.subscribe('input', lambda event: received.append(event.payload))
        runtime.scheduler.schedule(lambda dt: phases.append(('update', dt)), Phase.UPDATE)
        runtime.scheduler.schedule(lambda dt: phases.append(('render', dt)), Phase.RENDER)
        runtime.initialize()
        runtime.start()
        runtime.post('input', {'key': 'space'})
        step = runtime.advance(0.025)
        runtime.render_phase(step.delta)
        self.assertEqual(received, [{'key': 'space'}])
        self.assertEqual(phases, [('update', 0.025), ('render', 0.025)])
        self.assertEqual(runtime.frame, 1)
        runtime.dispose()

    def test_runtime_runs_fixed_updates_without_blocking_variable_updates(self):
        runtime = EngineRuntime(fixed_delta=0.01, max_fixed_steps=4)
        fixed = []
        variable = []
        runtime.scheduler.schedule(lambda dt: fixed.append(dt), Phase.FIXED_UPDATE)
        runtime.scheduler.schedule(lambda dt: variable.append(dt), Phase.UPDATE)
        runtime.initialize()
        runtime.start()
        runtime.advance(0.025)
        self.assertEqual(fixed, [0.01, 0.01])
        self.assertEqual(variable, [0.025])
        self.assertEqual(runtime.fixed_steps_last_frame, 2)
        runtime.dispose()

    def test_gpu_resource_uses_shared_identity_and_disposes_once(self):
        released = []
        resource = GpuResource('texture', lambda: released.append(True))
        identifier = resource.gpu_resource_id
        resource.dispose()
        resource.dispose()
        self.assertEqual(identifier.kind, 'texture')
        self.assertEqual(len(released), 1)


if __name__ == "__main__":
    unittest.main()

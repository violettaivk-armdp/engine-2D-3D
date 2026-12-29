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

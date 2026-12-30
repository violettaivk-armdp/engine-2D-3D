"""Tests for the standard host/resource/runtime application lifecycle."""

import unittest

from core.application import EngineApplication
from core.lifecycle import Lifecycle


class FakeHost:
    def __init__(self, calls):
        self.calls = calls
        self._running = False

    @property
    def running(self):
        return self._running

    def start(self):
        self.calls.append("host.start")
        self._running = True

    def gl(self):
        return object()

    def display(self):
        return (640, 480)

    def poll(self):
        return None

    def present(self):
        self.calls.append("host.present")

    def shutdown(self):
        self.calls.append("host.shutdown")
        self._running = False


class FakeResources:
    def __init__(self, calls, index):
        self.calls = calls
        self.index = index

    def close(self):
        self.calls.append(f"resources.close.{self.index}")


class FakeRuntime(Lifecycle):
    def __init__(self, calls):
        super().__init__()
        self.calls = calls

    def on_initialize(self):
        self.calls.append("runtime.initialize")

    def on_start(self):
        self.calls.append("runtime.start")

    def on_stop(self):
        self.calls.append("runtime.stop")

    def on_dispose(self):
        self.calls.append("runtime.dispose")


class EngineApplicationTests(unittest.TestCase):
    def make_application(self, calls):
        host = FakeHost(calls)
        resource_index = [0]

        def make_resources(_host):
            resource_index[0] += 1
            calls.append(f"resources.create.{resource_index[0]}")
            return FakeResources(calls, resource_index[0])

        def make_runtime(_host, resources):
            self.assertIsNotNone(resources)
            calls.append("runtime.create")
            return FakeRuntime(calls)

        return EngineApplication(
            host,
            resource_manager_factory=make_resources,
            runtime_factory=make_runtime,
        )

    def test_start_uses_mandatory_dependency_order(self):
        calls = []
        app = self.make_application(calls)
        app.start()

        self.assertEqual(calls[:5], [
            "host.start", "resources.create.1", "runtime.create",
            "runtime.initialize", "runtime.start",
        ])
        self.assertTrue(app.running)
        app.close()

    def test_shutdown_releases_runtime_resources_then_host(self):
        calls = []
        app = self.make_application(calls)
        app.start()
        app.close()

        self.assertEqual(calls[-4:], [
            "runtime.stop", "runtime.dispose", "resources.close.1",
            "host.shutdown",
        ])
        app.close()
        self.assertEqual(calls.count("host.shutdown"), 1)

    def test_runtime_creation_failure_rolls_back_prior_stages(self):
        calls = []
        host = FakeHost(calls)
        resources = FakeResources(calls, 1)

        def fail_runtime(_host, _resources):
            calls.append("runtime.create")
            raise ValueError("runtime setup failed")

        app = EngineApplication(
            host,
            resource_manager_factory=lambda _host: resources,
            runtime_factory=fail_runtime,
        )
        with self.assertRaisesRegex(ValueError, "runtime setup failed"):
            app.start()

        self.assertEqual(calls, [
            "host.start", "runtime.create", "resources.close.1",
            "host.shutdown",
        ])

    def test_context_resource_recreation_keeps_runtime_alive(self):
        calls = []
        app = self.make_application(calls)
        app.start()
        runtime = app.runtime

        resources = app.recreate_resources()

        self.assertIs(app.runtime, runtime)
        self.assertIs(app.resources, resources)
        self.assertIn("resources.close.1", calls)
        self.assertIn("resources.create.2", calls)
        app.close()


if __name__ == "__main__":
    unittest.main()

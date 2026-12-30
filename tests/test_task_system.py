import threading
import time
import unittest

from core.task_system import (
    TaskSystem, TaskState, TaskExecutionError, delay, join, race,
)


class TaskSystemTests(unittest.TestCase):
    def setUp(self):
        self.tasks = TaskSystem(max_workers=2)

    def tearDown(self):
        self.tasks.close()

    def test_delay_resumes_without_blocking_other_tasks(self):
        events = []

        def delayed():
            events.append("start")
            yield delay(1.0)
            events.append("finish")

        self.tasks.spawn(delayed)
        self.tasks.spawn(lambda: events.append("other"))
        self.tasks.update(0.1)
        self.assertEqual(events, ["start", "other"])
        self.tasks.update(0.5)
        self.assertEqual(events, ["start", "other"])
        self.tasks.update(0.5)
        self.assertEqual(events, ["start", "other", "finish"])

    def test_join_returns_child_results(self):
        def value(number):
            if False:
                yield None
            return number

        first = self.tasks.spawn(value, 2)
        second = self.tasks.spawn(value, 3)
        output = []

        def parent():
            output.extend((yield join(first, second)))

        parent_handle = self.tasks.spawn(parent)
        self.tasks.update(0.016)
        self.tasks.update(0.016)
        self.assertTrue(parent_handle.done)
        self.assertEqual(output, [2, 3])

    def test_race_returns_first_completed_task(self):
        slow = self.tasks.spawn(lambda: self._delayed_value(10, 1.0))
        fast = self.tasks.spawn(lambda: self._delayed_value(20, 0.1))
        output = []

        def parent():
            output.append((yield race(slow, fast)))

        parent_handle = self.tasks.spawn(parent)
        self.tasks.update(0.1)
        self.tasks.update(0.1)
        self.tasks.update(0.1)
        self.assertTrue(parent_handle.done)
        self.assertEqual(output[0].winner, fast)
        self.assertEqual(output[0].value, 20)

    @staticmethod
    def _delayed_value(value, seconds):
        yield delay(seconds)
        return value

    def test_race_chooses_earliest_completion_not_handle_order(self):
        first = self.tasks.spawn(lambda: 1)
        second = self.tasks.spawn(lambda: 2)

        # Complete in reverse registration order before the race is polled.
        self.tasks._finish(second._task, TaskState.SUCCEEDED)
        second._task.result = "second"
        self.tasks._finish(first._task, TaskState.SUCCEEDED)
        first._task.result = "first"

        output = []

        def parent():
            output.append((yield race(first, second)))

        handle = self.tasks.spawn(parent)
        self.tasks.update(0)
        self.tasks.update(0)

        self.assertTrue(handle.done)
        self.assertIs(output[0].winner, second)
        self.assertEqual(output[0].value, "second")

    def test_cancel_closes_generator_and_runs_finally(self):
        events = []

        def worker():
            try:
                yield delay(10)
            finally:
                events.append("closed")

        handle = self.tasks.spawn(worker)
        self.tasks.update(0)
        self.assertTrue(handle.cancel())
        self.tasks.update(0)
        self.assertEqual(handle.state, TaskState.CANCELLED)
        self.assertEqual(events, ["closed"])

    def test_join_propagates_child_error(self):
        def fail():
            raise ValueError("child failed")
            yield None

        child = self.tasks.spawn(fail)
        failures = []

        def parent():
            try:
                yield join(child)
            except TaskExecutionError as exc:
                failures.append(exc.__cause__)

        parent_handle = self.tasks.spawn(parent)
        self.tasks.update(0)
        self.tasks.update(0)
        self.assertTrue(parent_handle.done)
        self.assertIsInstance(failures[0], ValueError)

    def test_group_cancels_siblings_after_failure(self):
        group = self.tasks.group()
        def fail():
            raise RuntimeError("failure")
            yield None
        def waiting():
            yield delay(50)
        failed = group.spawn(fail)
        sibling = group.spawn(waiting)
        self.tasks.update(0)
        self.tasks.update(0)
        self.assertEqual(failed.state, TaskState.FAILED)
        self.assertTrue(sibling.cancelled)
        self.assertEqual(len(group.errors), 1)

    def test_background_operation_does_not_block_update(self):
        gate = threading.Event()
        operation = self.tasks.submit_background(lambda: (gate.wait(2), 42)[1])
        output = []

        def parent():
            output.append((yield operation))

        handle = self.tasks.spawn(parent)
        self.tasks.update(0)
        self.assertFalse(handle.done)
        gate.set()
        for _ in range(100):
            self.tasks.update(0.01)
            if handle.done:
                break
            time.sleep(0.005)
        self.assertEqual(output, [42])

    def test_background_queue_is_bounded_and_capacity_is_released(self):
        from core.task_system import BackgroundQueueFullError

        gate = threading.Event()
        system = TaskSystem(max_workers=1, max_pending_background=1)
        try:
            operation = system.submit_background(lambda: (gate.wait(2), 1)[1])
            self.assertEqual(system.background_in_flight, 1)
            with self.assertRaises(BackgroundQueueFullError):
                system.submit_background(lambda: 2)
            gate.set()
            self.assertEqual(operation.future.result(timeout=1), 1)
            self.assertEqual(system.background_in_flight, 0)
            next_operation = system.submit_background(lambda: 3)
            self.assertEqual(next_operation.future.result(timeout=1), 3)
            self.assertEqual(system.background_in_flight, 0)
        finally:
            gate.set()
            system.close()

    def test_background_capacity_released_when_submit_is_cancelled(self):
        gate = threading.Event()
        system = TaskSystem(max_workers=1, max_pending_background=2)
        try:
            first = system.submit_background(lambda: (gate.wait(2), 1)[1])
            second = system.submit_background(lambda: 2)
            self.assertTrue(second.future.cancel())
            self.assertEqual(system.background_in_flight, 1)
            gate.set()
            first.future.result(timeout=1)
            self.assertEqual(system.background_in_flight, 0)
        finally:
            gate.set()
            system.close()

    def test_update_respects_step_budget_and_rotates_tasks_fairly(self):
        system = TaskSystem(max_steps_per_update=2, max_update_time=None)
        events = []
        try:
            handles = []
            for number in range(5):
                def worker(value=number):
                    events.append(value)
                    yield delay(10)
                handles.append(system.spawn(worker))

            system.update(0)
            self.assertEqual(system.last_update_steps, 2)
            self.assertEqual(events, [0, 1])
            system.update(0)
            self.assertEqual(system.last_update_steps, 2)
            self.assertEqual(events, [0, 1, 2, 3])
            system.update(0)
            self.assertEqual(system.last_update_steps, 1)
            self.assertEqual(events, [0, 1, 2, 3, 4])
        finally:
            system.close()

    def test_tasks_spawned_during_update_wait_for_next_frame(self):
        system = TaskSystem(max_steps_per_update=10, max_update_time=None)
        events = []
        try:
            def parent():
                events.append("parent")
                system.spawn(lambda: events.append("child"))
                yield delay(1)
            system.spawn(parent)
            system.update(0)
            self.assertEqual(events, ["parent"])
            system.update(0)
            self.assertEqual(events, ["parent", "child"])
        finally:
            system.close()

    def test_submit_world_task_applies_result_on_world_owner_thread(self):
        from core.world import World
        from core.scheduler import Phase

        world = World()
        world.initialize()
        world.start()
        owner_thread = threading.get_ident()
        worker_threads = []
        applied = []

        def load_enemy():
            worker_threads.append(threading.get_ident())
            return {"kind": "enemy", "health": 100}

        def create_enemy(target_world, data):
            applied.append(threading.get_ident())
            return target_world.create_entity(data["kind"]).id

        handle = self.tasks.submit_world_task(world, load_enemy, create_enemy)
        try:
            for _ in range(100):
                self.tasks.update(0.01)
                if applied:
                    break
                time.sleep(0.005)
            self.assertEqual(applied, [])
            world.run_phase(Phase.PRE_UPDATE, 0)
            self.tasks.update(0)
            self.assertTrue(handle.done)
            self.assertEqual(world.entity_count, 1)
            self.assertEqual(applied, [owner_thread])
            self.assertNotEqual(worker_threads[0], owner_thread)
            self.assertEqual(handle.result(), 1)
        finally:
            world.dispose()

    def test_completion_callback_and_result(self):
        completed = []
        system = TaskSystem(on_completed=lambda handle: completed.append(handle))
        try:
            handle = system.spawn(lambda: 7)
            system.update(0)
            self.assertEqual(handle.result(), 7)
            self.assertEqual(completed, [handle])
        finally:
            system.close()

    def test_completion_callback_error_does_not_interrupt_other_tasks(self):
        events = []

        def on_completed(handle):
            events.append(("callback", handle.result()))
            if handle.result() == 1:
                raise RuntimeError("completion callback failed")

        system = TaskSystem(on_completed=on_completed)
        try:
            first = system.spawn(lambda: 1)
            second = system.spawn(lambda: events.append(("task", 2)))
            system.update(0)

            self.assertEqual(first.result(), 1)
            self.assertTrue(second.done)
            self.assertEqual(events, [("callback", 1), ("task", 2), ("callback", None)])
            self.assertEqual(len(system.callback_errors), 1)
            self.assertIsInstance(system.callback_errors[0], RuntimeError)
            self.assertEqual(str(system.callback_errors[0]), "completion callback failed")
        finally:
            system.close()

    def test_failure_callback_error_does_not_interrupt_other_tasks(self):
        events = []

        def on_failed(handle, error):
            events.append(("failed", str(error)))
            raise RuntimeError("failure callback failed")

        system = TaskSystem(on_failed=on_failed)
        try:
            def fail():
                raise ValueError("task failed")
                yield None

            failed = system.spawn(fail)
            succeeded = system.spawn(lambda: events.append(("task", "continued")))
            system.update(0)

            self.assertEqual(failed.state, TaskState.FAILED)
            self.assertTrue(succeeded.done)
            self.assertEqual(events, [("failed", "task failed"), ("task", "continued")])
            self.assertEqual(len(system.callback_errors), 1)
            self.assertEqual(str(system.callback_errors[0]), "failure callback failed")
        finally:
            system.close()


if __name__ == "__main__":
    unittest.main()

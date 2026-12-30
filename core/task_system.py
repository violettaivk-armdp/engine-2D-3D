"""Cooperative frame-driven tasks and bounded background work."""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from enum import Enum
from threading import BoundedSemaphore, Lock
from collections import deque
from time import perf_counter, perf_counter_ns
from collections.abc import Callable
from typing import Any


class TaskState(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING = "waiting"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class Delay:
    seconds: float


@dataclass(frozen=True, slots=True)
class Join:
    handles: tuple[TaskHandle, ...]


@dataclass(frozen=True, slots=True)
class Race:
    handles: tuple[TaskHandle, ...]


@dataclass(frozen=True, slots=True)
class RaceResult:
    winner: TaskHandle
    value: Any


@dataclass(frozen=True, slots=True)
class BackgroundOperation:
    future: Future


@dataclass(frozen=True, slots=True)
class _Resume:
    value: Any = None
    error: BaseException | None = None


class TaskCancelledError(Exception):
    pass


class BackgroundQueueFullError(RuntimeError):
    pass


class TaskExecutionError(Exception):
    pass


class _Task:
    def __init__(self, factory, args, kwargs, name, group):
        self.factory = factory
        self.args = args
        self.kwargs = kwargs
        self.iterator = None
        self.name = name
        self.group = group
        self.state = TaskState.PENDING
        self.cancel_requested = False
        self.waiting = None
        self.remaining = 0.0
        self.result = None
        self.exception = None
        self.started = False
        self.completed_at_ns = None
        self.completion_order = None


class TaskHandle:
    def __init__(self, task: _Task):
        self._task = task

    @property
    def state(self) -> TaskState:
        return self._task.state

    @property
    def done(self) -> bool:
        return self.state in (TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED)

    @property
    def cancelled(self) -> bool:
        return self.state is TaskState.CANCELLED

    @property
    def exception(self) -> BaseException | None:
        return self._task.exception

    def result(self) -> Any:
        if not self.done:
            raise RuntimeError("Task has not completed")
        if self.exception is not None:
            raise self.exception
        if self.cancelled:
            raise TaskCancelledError("Task was cancelled")
        return self._task.result

    def cancel(self) -> bool:
        if self.done:
            return False
        self._task.cancel_requested = True
        return True


class TaskGroup:
    def __init__(self, system: TaskSystem, *, cancel_on_error: bool = True):
        self.system = system
        self.cancel_on_error = cancel_on_error
        self._handles: list[TaskHandle] = []
        self._closed = False
        self.errors: list[BaseException] = []

    @property
    def handles(self) -> tuple[TaskHandle, ...]:
        return tuple(self._handles)

    @property
    def done(self) -> bool:
        return all(handle.done for handle in self._handles)

    def spawn(self, factory: Callable, *args, name: str = "", **kwargs) -> TaskHandle:
        if self._closed:
            raise RuntimeError("TaskGroup is closed")
        handle = self.system.spawn(factory, *args, name=name, group=self, **kwargs)
        self._handles.append(handle)
        return handle

    def cancel(self) -> None:
        for handle in self._handles:
            handle.cancel()

    def join(self) -> Join:
        return Join(self.handles)

    def _completed(self, task: _Task) -> None:
        if task.exception is not None:
            self.errors.append(task.exception)
            if self.cancel_on_error:
                self.cancel()

    def close(self, *, cancel: bool = False) -> None:
        if cancel:
            self.cancel()
        self._closed = True


class TaskSystem:
    """Runs cooperative generators on frame ticks and blocking work in workers."""

    def __init__(self, *, max_workers: int = 2, max_pending_background: int = 64,
                 max_steps_per_update: int = 256, max_update_time: float | None = 0.004,
                 on_completed: Callable[[TaskHandle], None] | None = None,
                 on_failed: Callable[[TaskHandle, BaseException], None] | None = None):
        if max_workers < 1:
            raise ValueError("max_workers must be positive")
        if max_pending_background < 1:
            raise ValueError("max_pending_background must be positive")
        if max_steps_per_update < 1:
            raise ValueError("max_steps_per_update must be positive")
        if max_update_time is not None and max_update_time <= 0:
            raise ValueError("max_update_time must be positive or None")
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="engine-task")
        self._background_slots = BoundedSemaphore(max_pending_background)
        self._background_lock = Lock()
        self._background_in_flight = 0
        self.max_pending_background = max_pending_background
        self.max_steps_per_update = max_steps_per_update
        self.max_update_time = max_update_time
        self.last_update_steps = 0
        self.last_update_duration = 0.0
        self._tasks: deque[_Task] = deque()
        self._closed = False
        self.on_completed = on_completed
        self.on_failed = on_failed
        self.callback_errors: list[Exception] = []
        self._completion_order = 0

    def group(self, *, cancel_on_error: bool = True) -> TaskGroup:
        self._ensure_open()
        return TaskGroup(self, cancel_on_error=cancel_on_error)

    def spawn(self, factory: Callable, *args, name: str = "",
              group: TaskGroup | None = None, **kwargs) -> TaskHandle:
        self._ensure_open()
        if not callable(factory):
            raise TypeError("factory must be callable")
        task = _Task(factory, args, kwargs, name or getattr(factory, "__name__", "task"), group)
        self._tasks.append(task)
        return TaskHandle(task)

    @property
    def background_in_flight(self) -> int:
        with self._background_lock:
            return self._background_in_flight

    def submit_background(self, function: Callable, *args, **kwargs) -> BackgroundOperation:
        self._ensure_open()
        if not callable(function):
            raise TypeError("function must be callable")
        if not self._background_slots.acquire(blocking=False):
            raise BackgroundQueueFullError(
                f"Background capacity reached ({self.max_pending_background} in-flight operations)"
            )
        with self._background_lock:
            self._background_in_flight += 1
        try:
            future = self._executor.submit(function, *args, **kwargs)
        except BaseException:
            with self._background_lock:
                self._background_in_flight -= 1
            self._background_slots.release()
            raise

        def release_slot(_future: Future) -> None:
            with self._background_lock:
                self._background_in_flight -= 1
            self._background_slots.release()

        future.add_done_callback(release_slot)
        return BackgroundOperation(future)

    def update(self, delta_time: float) -> None:
        self._ensure_open()
        if delta_time < 0:
            raise ValueError("delta_time must be non-negative")
        started_at = perf_counter()
        steps = 0
        remaining = len(self._tasks)
        terminal = (TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED)
        while remaining and self._tasks and steps < self.max_steps_per_update:
            if self.max_update_time is not None and steps and perf_counter() - started_at >= self.max_update_time:
                break
            task = self._tasks.popleft()
            remaining -= 1
            if task.state not in terminal:
                self._advance_task(task, delta_time)
                steps += 1
            if task.state not in terminal:
                self._tasks.append(task)
        self.last_update_steps = steps
        self.last_update_duration = perf_counter() - started_at

    def _advance_task(self, task: _Task, delta_time: float) -> None:
        if task.cancel_requested:
            try:
                if task.iterator is not None:
                    task.iterator.close()
            finally:
                self._finish(task, TaskState.CANCELLED)
            return
        resume = _Resume()
        if task.state is TaskState.WAITING:
            resume = self._poll_wait(task, delta_time)
            if resume is None:
                return
        task.state = TaskState.RUNNING
        try:
            if resume.error is not None:
                yielded = task.iterator.throw(resume.error)
            elif not task.started:
                task.started = True
                produced = task.factory(*task.args, **task.kwargs)
                if hasattr(produced, "send") and hasattr(produced, "throw"):
                    task.iterator = produced
                    yielded = next(task.iterator)
                else:
                    task.result = produced
                    self._finish(task, TaskState.SUCCEEDED)
                    return
            else:
                yielded = task.iterator.send(resume.value)
        except StopIteration as stop:
            task.result = stop.value
            self._finish(task, TaskState.SUCCEEDED)
            return
        except BaseException as exc:
            task.exception = exc
            self._finish(task, TaskState.FAILED)
            return
        self._set_wait(task, yielded)

    def _set_wait(self, task: _Task, yielded: Any) -> None:
        if yielded is None:
            task.waiting = Delay(0)
            task.remaining = 0
        elif isinstance(yielded, Delay):
            if yielded.seconds < 0:
                task.exception = ValueError("delay must be non-negative")
                self._finish(task, TaskState.FAILED)
                return
            task.waiting = yielded
            task.remaining = yielded.seconds
        elif isinstance(yielded, (Join, Race, BackgroundOperation)):
            task.waiting = yielded
        else:
            task.exception = TypeError(f"Unsupported task yield: {type(yielded).__name__}")
            self._finish(task, TaskState.FAILED)
            return
        task.state = TaskState.WAITING

    def _poll_wait(self, task: _Task, delta_time: float) -> _Resume | None:
        waiting = task.waiting
        if isinstance(waiting, Delay):
            task.remaining -= delta_time
            if task.remaining > 0:
                return None
            task.waiting = None
            return _Resume()
        if isinstance(waiting, BackgroundOperation):
            if not waiting.future.done():
                return None
            task.waiting = None
            try:
                return _Resume(waiting.future.result())
            except BaseException as exc:
                return _Resume(error=exc)
        handles = waiting.handles
        if isinstance(waiting, Join):
            if not all(handle.done for handle in handles):
                return None
            errors = [handle.exception for handle in handles if handle.exception is not None]
            if errors:
                error = TaskExecutionError("A joined task failed")
                error.__cause__ = errors[0]
                task.waiting = None
                return _Resume(error=error)
            try:
                values = tuple(handle.result() for handle in handles)
            except BaseException as exc:
                return _Resume(error=exc)
            task.waiting = None
            return _Resume(values)
        if not handles:
            task.waiting = None
            return _Resume(error=ValueError("Race requires at least one task"))
        completed = min(
            (handle for handle in handles if handle.done),
            key=lambda handle: (
                handle._task.completed_at_ns
                if handle._task.completed_at_ns is not None else float("inf"),
                handle._task.completion_order
                if handle._task.completion_order is not None else float("inf"),
            ),
            default=None,
        )
        if completed is None:
            return None
        task.waiting = None
        try:
            return _Resume(RaceResult(completed, completed.result()))
        except BaseException as exc:
            return _Resume(error=exc)

    def _finish(self, task: _Task, state: TaskState) -> None:
        if task.state in (TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED):
            return
        self._completion_order += 1
        task.completed_at_ns = perf_counter_ns()
        task.completion_order = self._completion_order
        task.state = state
        handle = TaskHandle(task)
        if task.group is not None:
            task.group._completed(task)
        try:
            if state is TaskState.FAILED:
                if self.on_failed is not None:
                    self.on_failed(handle, task.exception)
            elif self.on_completed is not None:
                self.on_completed(handle)
        except Exception as exc:
            self.callback_errors.append(exc)

    def submit_world_task(self, world, function: Callable, apply: Callable,
                          *args, name: str = "", **kwargs) -> TaskHandle:
        """Run work in a worker and apply its result on the world's owner thread."""
        self._ensure_open()
        if not callable(function) or not callable(apply):
            raise TypeError("function and apply must be callable")
        if not callable(getattr(world, "dispatch", None)):
            raise TypeError("world must provide thread-safe dispatch()")

        def pipeline():
            result = yield self.submit_background(function, *args, **kwargs)
            command = world.dispatch(apply, world, result)
            try:
                return (yield BackgroundOperation(command))
            finally:
                if not command.done():
                    command.cancel()

        return self.spawn(pipeline, name=name or getattr(function, "__name__", "world-task"))

    def cancel_all(self) -> None:
        for task in self._tasks:
            task.cancel_requested = True

    def close(self) -> None:
        if self._closed:
            return
        self.cancel_all()
        self._executor.shutdown(wait=False, cancel_futures=True)
        for task in tuple(self._tasks):
            if task.state not in (TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED):
                try:
                    if task.iterator is not None:
                        task.iterator.close()
                finally:
                    self._finish(task, TaskState.CANCELLED)
        self._tasks.clear()
        self._closed = True

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("TaskSystem is closed")


def delay(seconds: float) -> Delay:
    return Delay(float(seconds))


def join(*handles: TaskHandle) -> Join:
    return Join(tuple(handles))


def race(*handles: TaskHandle) -> Race:
    return Race(tuple(handles))

"""Deterministic phase scheduler for cooperative engine tasks."""

from dataclasses import dataclass, field
from enum import IntEnum
from itertools import count
from collections.abc import Callable
from .errors import SchedulerError


class Phase(IntEnum):
    PRE_UPDATE = 0
    FIXED_UPDATE = 1
    UPDATE = 2
    POST_UPDATE = 3
    RENDER = 4
    LATE = 5


@dataclass(order=True, slots=True)
class ScheduledTask:
    sort_key: tuple[int, int]
    callback: Callable[[float], None] = field(compare=False)
    phase: Phase = field(compare=False)
    cancelled: bool = field(default=False, compare=False)
    name: str = field(default="", compare=False)


class TaskHandle:
    def __init__(self, task: ScheduledTask):
        self._task = task

    @property
    def cancelled(self) -> bool:
        return self._task.cancelled

    def cancel(self) -> None:
        self._task.cancelled = True


class Scheduler:
    def __init__(self):
        self._sequence = count()
        self._tasks: list[ScheduledTask] = []

    def schedule(self, callback: Callable[[float], None], phase: Phase = Phase.UPDATE,
                 priority: int = 0, name: str = "") -> TaskHandle:
        if not callable(callback):
            raise TypeError("callback must be callable")
        task = ScheduledTask((-priority, next(self._sequence)), callback, Phase(phase), name=name)
        self._tasks.append(task)
        return TaskHandle(task)

    def run(self, phase: Phase, delta_time: float) -> None:
        if delta_time < 0:
            raise ValueError("delta_time must be non-negative")
        phase = Phase(phase)
        snapshot = sorted(task for task in self._tasks if task.phase == phase and not task.cancelled)
        for task in snapshot:
            if task.cancelled:
                continue
            try:
                task.callback(delta_time)
            except Exception as exc:
                raise SchedulerError(f"Scheduled task failed: {task.name or task.callback!r}") from exc
        self._tasks = [task for task in self._tasks if not task.cancelled]

    def clear(self) -> None:
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()

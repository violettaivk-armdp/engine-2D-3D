"""Application runtime coordinating shared engine-core services."""

from collections.abc import Callable
from .clock import MonotonicClock
from .dependency_container import DependencyContainer
from .event_queue import EventQueue
from .events import Event, EventHub
from .lifecycle import Lifecycle
from .scheduler import Phase, Scheduler
from .task_system import TaskSystem
from .timestep import FixedStepAccumulator, TimeStep


class EngineRuntime(Lifecycle):
    """Owns frame services and the root dependency scope."""

    def __init__(self, *, event_capacity: int = 4096, fixed_delta: float | None = None,
                 max_fixed_steps: int = 8):
        super().__init__()
        self.clock = MonotonicClock()
        self.scheduler = Scheduler()
        self.tasks = TaskSystem()
        self.container = DependencyContainer(name="engine")
        self.events = EventHub()
        self.event_queue = EventQueue(event_capacity)
        self._last_time = None
        self._frame = 0
        self._fixed_accumulator = (FixedStepAccumulator(fixed_delta, max_fixed_steps)
                                   if fixed_delta is not None else None)
        self._last_fixed_steps = 0

    @property
    def frame(self) -> int:
        return self._frame

    def post(self, event: Event | str, payload=None) -> None:
        self.event_queue.put(event if isinstance(event, Event) else Event(event, payload))

    def subscribe(self, name: str, handler: Callable[[Event], None]):
        return self.events.subscribe(name, handler)

    @property
    def fixed_steps_last_frame(self) -> int:
        return self._last_fixed_steps

    def advance(self, delta: float) -> TimeStep:
        if self.state.value != "started":
            raise RuntimeError("EngineRuntime must be started before advancing")
        step = TimeStep.variable(delta)
        self._frame += 1
        for event in self.event_queue.drain():
            self.events.publish(event)
        self.scheduler.run(Phase.PRE_UPDATE, step.seconds)
        self._last_fixed_steps = 0
        if self._fixed_accumulator is not None:
            self._last_fixed_steps = self._fixed_accumulator.consume(step.seconds)
            for _ in range(self._last_fixed_steps):
                self.scheduler.run(Phase.FIXED_UPDATE, self._fixed_accumulator.step)
        self.scheduler.run(Phase.UPDATE, step.seconds)
        self.scheduler.run(Phase.POST_UPDATE, step.seconds)
        self.tasks.update(step.seconds)
        return step

    def render_phase(self, delta: float = 0.0) -> None:
        if self.state.value != "started":
            raise RuntimeError("EngineRuntime must be started before rendering")
        self.scheduler.run(Phase.RENDER, delta)

    def late_phase(self, delta: float = 0.0) -> None:
        if self.state.value != "started":
            raise RuntimeError("EngineRuntime must be started before late phase")
        self.scheduler.run(Phase.LATE, delta)

    def on_initialize(self) -> None:
        self._last_time = self.clock.now()

    def on_start(self) -> None:
        self._last_time = self.clock.now()

    def on_stop(self) -> None:
        self.event_queue.clear()

    def on_dispose(self) -> None:
        errors: list[BaseException] = []
        for callback in (
            self.scheduler.clear,
            self.tasks.close,
            self.events.clear,
            self.event_queue.clear,
            self.container.close,
        ):
            try:
                callback()
            except BaseException as error:
                errors.append(error)
        if errors:
            raise BaseExceptionGroup("EngineRuntime cleanup failed", errors)

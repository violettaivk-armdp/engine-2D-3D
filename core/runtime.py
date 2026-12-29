"""Application runtime coordinating shared engine-core services."""

from collections.abc import Callable
from .clock import MonotonicClock
from .event_queue import EventQueue
from .events import Event, EventHub
from .lifecycle import Lifecycle
from .scheduler import Phase, Scheduler
from .timestep import TimeStep


class EngineRuntime(Lifecycle):
    """Owns the frame clock, phase scheduler and queued event pipeline."""

    def __init__(self, *, event_capacity: int = 4096):
        super().__init__()
        self.clock = MonotonicClock()
        self.scheduler = Scheduler()
        self.events = EventHub()
        self.event_queue = EventQueue(event_capacity)
        self._last_time = None
        self._frame = 0

    @property
    def frame(self) -> int:
        return self._frame

    def post(self, event: Event | str, payload=None) -> None:
        self.event_queue.put(event if isinstance(event, Event) else Event(event, payload))

    def subscribe(self, name: str, handler: Callable[[Event], None]):
        return self.events.subscribe(name, handler)

    def advance(self, delta: float) -> TimeStep:
        if self.state.value != "started":
            raise RuntimeError("EngineRuntime must be started before advancing")
        step = TimeStep.variable(delta)
        self._frame += 1
        for event in self.event_queue.drain():
            self.events.publish(event)
        for phase in (Phase.PRE_UPDATE, Phase.UPDATE, Phase.POST_UPDATE):
            self.scheduler.run(phase, step.seconds)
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
        self.scheduler.clear()
        self.events.clear()
        self.event_queue.clear()

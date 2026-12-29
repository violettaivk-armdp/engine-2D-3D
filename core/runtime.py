"""Application runtime coordinating frame services and world execution."""

from collections.abc import Callable
from time import perf_counter_ns

from .clock import MonotonicClock
from .dependency_container import DependencyContainer
from .event_queue import EventQueue
from .events import Event, EventHub
from .lifecycle import Lifecycle, LifecycleState
from .scheduler import Phase, Scheduler
from .task_system import TaskSystem
from .timestep import FixedStepAccumulator, TimeStep
from .systems import System, SystemRegistry, SystemSchedule
from .systems.scene import SceneManager


class EngineRuntime(Lifecycle):
    """Owns frame services and composes systems, scenes and optional diagnostics."""

    def __init__(
        self,
        *,
        event_capacity: int = 4096,
        fixed_delta: float | None = None,
        max_fixed_steps: int = 8,
        world=None,
        scene_manager: SceneManager | None = None,
        system_registry: SystemRegistry | None = None,
        diagnostics=None,
    ):
        super().__init__()
        self.clock = MonotonicClock()
        self.scheduler = Scheduler()
        self.tasks = TaskSystem()
        self.container = DependencyContainer(name="engine")
        self.events = EventHub()
        self.event_queue = EventQueue(event_capacity)
        self.system_registry = system_registry if system_registry is not None else SystemRegistry()
        self.system_schedule = SystemSchedule(self.system_registry)
        self.scene_manager = scene_manager
        self.world = world
        self.diagnostics = diagnostics
        self._last_time = None
        self._frame = 0
        self._fixed_accumulator = (
            FixedStepAccumulator(fixed_delta, max_fixed_steps)
            if fixed_delta is not None else None
        )
        self._last_fixed_steps = 0
        self._diagnostic_started_ns: int | None = None

    @property
    def frame(self) -> int:
        return self._frame

    @property
    def active_world(self):
        scene = self.scene_manager.active_scene if self.scene_manager is not None else None
        return scene.world if scene is not None else self.world

    @property
    def fixed_steps_last_frame(self) -> int:
        return self._last_fixed_steps

    def post(self, event: Event | str, payload=None) -> None:
        self.event_queue.put(event if isinstance(event, Event) else Event(event, payload))

    def subscribe(self, name: str, handler: Callable[[Event], None]):
        return self.events.subscribe(name, handler)

    def set_world(self, world) -> None:
        self.world = world

    def set_scene_manager(self, manager: SceneManager | None) -> None:
        if manager is not None and not isinstance(manager, SceneManager):
            raise TypeError("manager must be a SceneManager or None")
        self.scene_manager = manager

    def register_system(self, system: System, *, replace: bool = False) -> System:
        registered = self.system_registry.register(system, replace=replace)
        try:
            if self.state in (LifecycleState.INITIALIZED, LifecycleState.STARTED):
                if registered.state is LifecycleState.NEW:
                    registered.initialize()
                if self.state is LifecycleState.STARTED and registered.state is not LifecycleState.STARTED:
                    registered.start()
            self.system_schedule.rebuild()
        except BaseException:
            self.system_registry.unregister(registered.name)
            self.system_schedule.rebuild()
            raise
        return registered

    def unregister_system(self, name: str) -> System:
        system = self.system_registry.get(name)
        removed = self.system_registry.unregister(name)
        self.system_schedule.rebuild()
        errors = []
        try:
            if system.state is LifecycleState.STARTED:
                system.stop()
        except BaseException as error:
            errors.append(error)
        try:
            system.dispose()
        except BaseException as error:
            errors.append(error)
        if errors:
            raise BaseExceptionGroup(f"System {name!r} cleanup failed", errors)
        return removed

    def _run_phase(self, phase: Phase, delta: float) -> None:
        started = perf_counter_ns()
        self.scheduler.run(phase, delta)
        if self.system_schedule.systems_for(phase):
            world = self.active_world
            if world is None:
                raise RuntimeError(
                    f"Systems are registered for {phase.name}, but EngineRuntime has no World"
                )
            self.system_schedule.run(phase, world, delta)
        if self.diagnostics is not None:
            self.diagnostics.phase(phase.name.lower(), perf_counter_ns() - started)

    def advance(self, delta: float) -> TimeStep:
        if self.state is not LifecycleState.STARTED:
            raise RuntimeError("EngineRuntime must be started before advancing")
        step = TimeStep.variable(delta)
        self._frame += 1
        self._diagnostic_started_ns = perf_counter_ns()
        if self.diagnostics is not None:
            self.diagnostics.begin_frame(self._frame, step.seconds)
        if self.scene_manager is not None:
            self.scene_manager.commit_pending()
        for event in self.event_queue.drain():
            self.events.publish(event)
        self._run_phase(Phase.PRE_UPDATE, step.seconds)
        self._last_fixed_steps = 0
        if self._fixed_accumulator is not None:
            self._last_fixed_steps = self._fixed_accumulator.consume(step.seconds)
            for _ in range(self._last_fixed_steps):
                self._run_phase(Phase.FIXED_UPDATE, self._fixed_accumulator.step)
        self._run_phase(Phase.UPDATE, step.seconds)
        self._run_phase(Phase.POST_UPDATE, step.seconds)
        task_started = perf_counter_ns()
        self.tasks.update(step.seconds)
        if self.diagnostics is not None:
            self.diagnostics.phase("tasks", perf_counter_ns() - task_started)
            self.diagnostics.metric("fixed_steps", self._last_fixed_steps)
        return step

    def render_phase(self, delta: float = 0.0) -> None:
        if self.state is not LifecycleState.STARTED:
            raise RuntimeError("EngineRuntime must be started before rendering")
        self._run_phase(Phase.RENDER, delta)

    def late_phase(self, delta: float = 0.0) -> None:
        if self.state is not LifecycleState.STARTED:
            raise RuntimeError("EngineRuntime must be started before late phase")
        self._run_phase(Phase.LATE, delta)
        if self.diagnostics is not None and self._diagnostic_started_ns is not None:
            elapsed = perf_counter_ns() - self._diagnostic_started_ns
            self.diagnostics.end_frame(elapsed, elapsed)
        self._diagnostic_started_ns = None

    def on_initialize(self) -> None:
        self._last_time = self.clock.now()
        initialized = []
        try:
            for system in self.system_registry.snapshot():
                if system.state is LifecycleState.NEW:
                    system.initialize()
                    initialized.append(system)
        except BaseException:
            for system in reversed(initialized):
                system.dispose()
            raise
        self.system_schedule.rebuild()

    def on_start(self) -> None:
        self._last_time = self.clock.now()
        started = []
        try:
            for system in self.system_registry.snapshot():
                if system.state is LifecycleState.INITIALIZED:
                    system.start()
                    started.append(system)
        except BaseException:
            for system in reversed(started):
                system.stop()
            raise

    def on_stop(self) -> None:
        self.event_queue.clear()
        errors = []
        for system in reversed(self.system_registry.snapshot()):
            if system.state is LifecycleState.STARTED:
                try:
                    system.stop()
                except BaseException as error:
                    errors.append(error)
        if errors:
            raise BaseExceptionGroup("System shutdown failed", errors)

    def on_dispose(self) -> None:
        errors: list[BaseException] = []
        callbacks = [
            self.scheduler.clear,
            self.tasks.close,
            self.events.clear,
            self.event_queue.clear,
            self.container.close,
        ]
        if self.scene_manager is not None:
            callbacks.append(self.scene_manager.close)
        if self.diagnostics is not None:
            callbacks.append(self.diagnostics.close)
        for callback in callbacks:
            try:
                callback()
            except BaseException as error:
                errors.append(error)
        for system in reversed(self.system_registry.snapshot()):
            try:
                system.dispose()
            except BaseException as error:
                errors.append(error)
        if errors:
            raise BaseExceptionGroup("EngineRuntime cleanup failed", errors)

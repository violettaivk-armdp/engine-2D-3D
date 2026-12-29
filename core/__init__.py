"""Stable public contracts for engine-independent infrastructure."""

from .types import (
    T, EventHandler, SupportsUpdate, ClockProtocol, Disposable,
    Configurable, ReadOnlyMapping, JsonValue, ConfigurationValues,
)
from .identifiers import Identifier, EntityId, GameObjectId, ResourceObjectId, GpuResourceId
from .result import Result, Ok, Err
from .errors import (
    EngineError, ConfigurationError, DuplicateRegistrationError,
    MissingDependencyError, DependencyCycleError, LifecycleError,
    SchedulerError, EventDispatchError,
)
from .configuration import Configuration, ConfigField
from .clock import MonotonicClock, Stopwatch
from .timestep import TimeStep, FixedStepAccumulator
from .scheduler import Scheduler, ScheduledTask, TaskHandle, Phase
from .events import Event, EventHub, Subscription
from .event_queue import EventQueue
from .lifecycle import Lifecycle, LifecycleState
from .dependency_container import DependencyContainer, Lifetime
from .runtime import EngineRuntime

__all__ = [
    "T", "EventHandler", "SupportsUpdate", "ClockProtocol", "Disposable",
    "Configurable", "ReadOnlyMapping", "JsonValue", "ConfigurationValues",
    "Identifier", "EntityId", "GameObjectId", "ResourceObjectId", "GpuResourceId",
    "Result", "Ok", "Err", "EngineError", "ConfigurationError",
    "DuplicateRegistrationError", "MissingDependencyError",
    "DependencyCycleError", "LifecycleError", "SchedulerError",
    "EventDispatchError", "Configuration", "ConfigField",
    "MonotonicClock", "Stopwatch", "TimeStep", "FixedStepAccumulator",
    "Scheduler", "ScheduledTask", "TaskHandle", "Phase", "Event",
    "EventHub", "Subscription", "EventQueue", "Lifecycle",
    "LifecycleState", "DependencyContainer", "Lifetime", "EngineRuntime",
]

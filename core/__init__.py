"""Stable public contracts for engine-independent infrastructure."""

from .identifiers import Identifier, EntityId, ResourceId, GameObjectId
from .result import Result, Ok, Err
from .errors import EngineError, ConfigurationError
from .configuration import Configuration, ConfigField
from .clock import MonotonicClock, Stopwatch
from .timestep import TimeStep, FixedStepAccumulator
from .scheduler import Scheduler, ScheduledTask, TaskHandle, Phase
from .events import Event, EventHub, Subscription
from .event_queue import EventQueue
from .lifecycle import Lifecycle, LifecycleState
from .dependency_container import DependencyContainer, Lifetime

__all__ = [
    "Identifier", "EntityId", "ResourceId", "GameObjectId",
    "Result", "Ok", "Err", "EngineError", "ConfigurationError",
    "Configuration", "ConfigField", "MonotonicClock", "Stopwatch",
    "TimeStep", "FixedStepAccumulator", "Scheduler", "ScheduledTask",
    "TaskHandle", "Phase", "Event", "EventHub", "Subscription",
    "EventQueue", "Lifecycle", "LifecycleState", "DependencyContainer",
    "Lifetime",
]

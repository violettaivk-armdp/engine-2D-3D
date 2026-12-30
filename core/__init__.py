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
from .task_system import (TaskSystem, TaskGroup, TaskState, TaskCancelledError,
                          TaskExecutionError, Delay, Join, Race, RaceResult,
                          BackgroundOperation, delay, join, race)
from .events import Event, EventHub, Subscription
from .event_queue import EventQueue
from .lifecycle import Lifecycle, LifecycleState
from .dependency_container import DependencyContainer, Lifetime
from .runtime import EngineRuntime
from .application import EngineApplication
from .graphics_lifecycle import GraphicsContext, GraphicsContextParticipant
from .input import InputSnapshot
from .systems import System, SystemRegistry, SystemSchedule
from .systems.scene import (Scene, SceneState, SceneManager, SceneTransition,
                            SceneTransitionQueue, SceneFactory)
from .world import (WorldCommandQueue, World, Entity, Component, Transform, AABB, BoxCollider, Collision,
                    CollisionSystem, RigidBody2D, PhysicsSystem, Camera2D)

__all__ = [
    "T", "EventHandler", "SupportsUpdate", "ClockProtocol", "Disposable",
    "Configurable", "ReadOnlyMapping", "JsonValue", "ConfigurationValues",
    "Identifier", "EntityId", "GameObjectId", "ResourceObjectId", "GpuResourceId",
    "Result", "Ok", "Err", "EngineError", "ConfigurationError",
    "DuplicateRegistrationError", "MissingDependencyError",
    "DependencyCycleError", "LifecycleError", "SchedulerError",
    "EventDispatchError", "Configuration", "ConfigField",
    "MonotonicClock", "Stopwatch", "TimeStep", "FixedStepAccumulator",
    "Scheduler", "ScheduledTask", "TaskHandle", "Phase", "TaskSystem",
    "TaskGroup", "TaskState", "TaskCancelledError", "TaskExecutionError",
    "Delay", "Join", "Race", "RaceResult", "BackgroundOperation",
    "delay", "join", "race", "Event",
    "EventHub", "Subscription", "EventQueue", "Lifecycle",
    "LifecycleState", "DependencyContainer", "Lifetime", "EngineRuntime", "EngineApplication", "GraphicsContext", "GraphicsContextParticipant",
    "InputSnapshot",
    "System", "SystemRegistry", "SystemSchedule", "Scene", "SceneState",
    "SceneManager", "SceneTransition", "SceneTransitionQueue", "SceneFactory",
    "WorldCommandQueue", "World", "Entity", "Component", "Transform", "AABB", "BoxCollider",
    "Collision", "CollisionSystem", "RigidBody2D", "PhysicsSystem", "Camera2D",
]

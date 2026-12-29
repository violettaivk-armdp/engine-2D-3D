"""Base exception hierarchy for engine infrastructure."""


class EngineError(Exception):
    """Base class for expected engine-level failures."""


class ConfigurationError(EngineError, ValueError):
    """Raised when configuration values violate a declared contract."""


class DuplicateRegistrationError(EngineError):
    """Raised when a key or service is registered more than once."""


class MissingDependencyError(EngineError, LookupError):
    """Raised when a requested dependency is not registered."""


class DependencyCycleError(EngineError):
    """Raised when dependency resolution encounters a cycle."""


class LifecycleError(EngineError):
    """Raised when a lifecycle transition is invalid."""


class SchedulerError(EngineError):
    """Raised when scheduling or executing a task fails."""


class EventDispatchError(EngineError):
    """Raised when event dispatch cannot complete."""

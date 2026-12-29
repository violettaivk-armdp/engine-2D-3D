"""Shared structural types used across engine subsystems."""

from collections.abc import Callable, Mapping
from typing import Any, Protocol, TypeVar, runtime_checkable

T = TypeVar("T")
EventHandler = Callable[[Any], None]


@runtime_checkable
class SupportsUpdate(Protocol):
    def update(self, delta_time: float) -> None: ...


@runtime_checkable
class ClockProtocol(Protocol):
    def now(self) -> float: ...


@runtime_checkable
class Disposable(Protocol):
    def dispose(self) -> None: ...


@runtime_checkable
class Configurable(Protocol):
    def validate(self) -> None: ...


class ReadOnlyMapping(Protocol[T]):
    def __getitem__(self, key: str) -> T: ...
    def __iter__(self): ...
    def __len__(self) -> int: ...


JsonValue = type(None) | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
ConfigurationValues = Mapping[str, Any]

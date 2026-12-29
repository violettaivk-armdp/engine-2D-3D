"""Explicit success/failure contract for operations."""

from dataclasses import dataclass
from typing import Generic, TypeVar, Callable, cast

T = TypeVar("T")
U = TypeVar("U")


@dataclass(frozen=True, slots=True)
class Result(Generic[T]):
    value: T | None = None
    error: Exception | None = None

    def __post_init__(self):
        if (self.error is None) == (self.value is None):
            raise ValueError("Result must contain exactly one of value or error")

    @property
    def is_ok(self) -> bool:
        return self.error is None

    @property
    def is_err(self) -> bool:
        return self.error is not None

    def unwrap(self) -> T:
        if self.error is not None:
            raise self.error
        return cast(T, self.value)

    def map(self, fn: Callable[[T], U]) -> "Result[U]":
        if self.error is not None:
            return Err(self.error)
        try:
            return Ok(fn(cast(T, self.value)))
        except Exception as exc:
            return Err(exc)


def Ok(value: T) -> Result[T]:
    if value is None:
        raise ValueError("None is reserved; use an explicit domain value")
    return Result(value=value)


def Err(error: Exception) -> Result[T]:
    if not isinstance(error, Exception):
        raise TypeError("error must be an Exception")
    return Result(error=error)

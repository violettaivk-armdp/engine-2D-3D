"""Immutable path geometry retaining mathematical line and Bezier segments.

This module deliberately has no flattening, polygonization, or tessellation API.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite, sqrt
from typing import TypeAlias

from .primitives import Vector2


@dataclass(frozen=True, slots=True)
class Bounds2D:
    """Axis-aligned bounds in the same coordinate space as the source geometry."""

    min_x: float
    min_y: float
    max_x: float
    max_y: float

    def __post_init__(self) -> None:
        values = (self.min_x, self.min_y, self.max_x, self.max_y)
        if not all(isfinite(value) for value in values):
            raise ValueError("bounds must be finite")
        if self.min_x > self.max_x or self.min_y > self.max_y:
            raise ValueError("bounds minimum must not exceed maximum")

    @property
    def width(self) -> float:
        return self.max_x - self.min_x

    @property
    def height(self) -> float:
        return self.max_y - self.min_y

    def contains(self, point: Vector2, *, epsilon: float = 0.0) -> bool:
        if not isfinite(epsilon) or epsilon < 0.0:
            raise ValueError("epsilon must be finite and non-negative")
        return (
            self.min_x - epsilon <= point.x <= self.max_x + epsilon
            and self.min_y - epsilon <= point.y <= self.max_y + epsilon
        )


@dataclass(frozen=True, slots=True)
class MoveTo:
    point: Vector2


@dataclass(frozen=True, slots=True)
class LineTo:
    point: Vector2


@dataclass(frozen=True, slots=True)
class QuadraticTo:
    control: Vector2
    end: Vector2


@dataclass(frozen=True, slots=True)
class CubicTo:
    control1: Vector2
    control2: Vector2
    end: Vector2


@dataclass(frozen=True, slots=True)
class ClosePath:
    """Close the current contour with a mathematically straight segment."""


PathCommand: TypeAlias = MoveTo | LineTo | QuadraticTo | CubicTo | ClosePath


def _quadratic_value(p0: float, p1: float, p2: float, t: float) -> float:
    one_minus_t = 1.0 - t
    return one_minus_t * one_minus_t * p0 + 2.0 * one_minus_t * t * p1 + t * t * p2


def _cubic_value(p0: float, p1: float, p2: float, p3: float, t: float) -> float:
    one_minus_t = 1.0 - t
    return (
        one_minus_t**3 * p0
        + 3.0 * one_minus_t**2 * t * p1
        + 3.0 * one_minus_t * t * t * p2
        + t**3 * p3
    )



def _validate_parameter(t: float) -> None:
    if not isfinite(t) or not 0.0 <= t <= 1.0:
        raise ValueError("Bezier parameter t must be finite and in [0, 1]")


def evaluate_quadratic(start: Vector2, control: Vector2, end: Vector2, t: float) -> Vector2:
    """Evaluate a quadratic Bezier segment directly from its polynomial definition."""
    _validate_parameter(t)
    return Vector2(
        _quadratic_value(start.x, control.x, end.x, t),
        _quadratic_value(start.y, control.y, end.y, t),
    )


def evaluate_cubic(
    start: Vector2, control1: Vector2, control2: Vector2, end: Vector2, t: float
) -> Vector2:
    """Evaluate a cubic Bezier segment directly from its polynomial definition."""
    _validate_parameter(t)
    return Vector2(
        _cubic_value(start.x, control1.x, control2.x, end.x, t),
        _cubic_value(start.y, control1.y, control2.y, end.y, t),
    )

def _quadratic_extrema(p0: float, p1: float, p2: float) -> tuple[float, ...]:
    denominator = p0 - 2.0 * p1 + p2
    if denominator == 0.0:
        return ()
    t = (p0 - p1) / denominator
    return (t,) if 0.0 < t < 1.0 else ()


def _cubic_extrema(p0: float, p1: float, p2: float, p3: float) -> tuple[float, ...]:
    # Roots of the derivative: A*t^2 + B*t + C = 0. Degenerate cases are
    # reduced to a linear equation instead of approximating the curve.
    a = -p0 + 3.0 * p1 - 3.0 * p2 + p3
    b = 2.0 * (p0 - 2.0 * p1 + p2)
    c = p1 - p0
    if a == 0.0:
        if b == 0.0:
            return ()
        t = -c / b
        return (t,) if 0.0 < t < 1.0 else ()
    discriminant = b * b - 4.0 * a * c
    if discriminant < 0.0:
        return ()
    root = sqrt(discriminant)
    candidates = ((-b - root) / (2.0 * a), (-b + root) / (2.0 * a))
    return tuple(t for t in candidates if 0.0 < t < 1.0)


@dataclass(frozen=True, slots=True)
class VectorPath:
    """An exact path made of lines and quadratic/cubic Bezier segments.

    Curve control points are preserved as authored. Bounds are computed from
    endpoints and analytic derivative roots; no polyline approximation occurs.
    """

    commands: tuple[PathCommand, ...]
    fill_rule: str = "non_zero"

    def __post_init__(self) -> None:
        if not isinstance(self.commands, tuple):
            object.__setattr__(self, "commands", tuple(self.commands))
        if not self.commands:
            raise ValueError("a vector path must contain at least one command")
        if not isinstance(self.commands[0], MoveTo):
            raise ValueError("each vector path must begin with MoveTo")
        if self.fill_rule not in {"non_zero", "even_odd"}:
            raise ValueError("fill_rule must be 'non_zero' or 'even_odd'")
        current: Vector2 | None = None
        contour_start: Vector2 | None = None
        for command in self.commands:
            if isinstance(command, MoveTo):
                current = command.point
                contour_start = command.point
            elif isinstance(command, ClosePath):
                if current is None or contour_start is None:
                    raise ValueError("ClosePath requires an active contour")
                current = contour_start
            else:
                if current is None:
                    raise ValueError("drawing commands require a preceding MoveTo")
                current = command.point if isinstance(command, LineTo) else command.end

    @property
    def bounds(self) -> Bounds2D:
        points_x: list[float] = []
        points_y: list[float] = []
        current: Vector2 | None = None
        contour_start: Vector2 | None = None

        def add(point: Vector2) -> None:
            points_x.append(point.x)
            points_y.append(point.y)

        for command in self.commands:
            if isinstance(command, MoveTo):
                current = command.point
                contour_start = command.point
                add(command.point)
            elif isinstance(command, LineTo):
                assert current is not None
                add(current)
                add(command.point)
                current = command.point
            elif isinstance(command, QuadraticTo):
                assert current is not None
                add(current)
                add(command.end)
                for t in _quadratic_extrema(current.x, command.control.x, command.end.x):
                    points_x.append(_quadratic_value(current.x, command.control.x, command.end.x, t))
                for t in _quadratic_extrema(current.y, command.control.y, command.end.y):
                    points_y.append(_quadratic_value(current.y, command.control.y, command.end.y, t))
                current = command.end
            elif isinstance(command, CubicTo):
                assert current is not None
                add(current)
                add(command.end)
                for t in _cubic_extrema(current.x, command.control1.x, command.control2.x, command.end.x):
                    points_x.append(_cubic_value(current.x, command.control1.x, command.control2.x, command.end.x, t))
                for t in _cubic_extrema(current.y, command.control1.y, command.control2.y, command.end.y):
                    points_y.append(_cubic_value(current.y, command.control1.y, command.control2.y, command.end.y, t))
                current = command.end
            elif isinstance(command, ClosePath):
                assert current is not None and contour_start is not None
                add(current)
                add(contour_start)
                current = contour_start
        return Bounds2D(min(points_x), min(points_y), max(points_x), max(points_y))

    @property
    def is_closed(self) -> bool:
        return bool(self.commands) and isinstance(self.commands[-1], ClosePath)


__all__ = [
    "Bounds2D", "ClosePath", "CubicTo", "LineTo", "MoveTo", "PathCommand",
    "QuadraticTo", "VectorPath", "evaluate_cubic", "evaluate_quadratic",
]

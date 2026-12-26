"""Basic immutable vector-space primitives."""
from dataclasses import dataclass
from math import hypot, isfinite


@dataclass(frozen=True, slots=True)
class Vector2:
    """A two-dimensional vector expressed in a caller-defined coordinate space."""

    x: float
    y: float

    def __post_init__(self) -> None:
        if not isfinite(self.x) or not isfinite(self.y):
            raise ValueError("vector coordinates must be finite")

    def distance_to(self, other: "Vector2") -> float:
        """Return Euclidean distance to another vector."""
        return hypot(self.x - other.x, self.y - other.y)


@dataclass(frozen=True, slots=True)
class Circle:
    """A circle described in world-space units."""

    center: Vector2
    radius: float

    def __post_init__(self) -> None:
        if not isfinite(self.radius) or self.radius < 0.0:
            raise ValueError("circle radius must be finite and non-negative")

    def signed_distance(self, point: Vector2) -> float:
        """Return exact Euclidean signed distance; negative values are inside."""
        return point.distance_to(self.center) - self.radius

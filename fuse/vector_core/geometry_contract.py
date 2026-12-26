"""Shared geometry contract for physics narrow phase and curve-accurate rendering.

World-space path math is the single source of truth. Screen scale, camera zoom and
renderer LOD must not change collision results. Tolerances below are absolute
world units unless a function documents otherwise.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

# Default absolute world-unit tolerance for certified curve distance / contact.
DEFAULT_GEOMETRY_TOLERANCE = 1e-6
# Slightly looser default for continuous sweeps (binary search termination).
DEFAULT_SWEEP_TOLERANCE = 1e-5
# Maximum branch-and-bound nodes for path distance (deterministic work bound).
DEFAULT_DISTANCE_MAX_NODES = 100_000


@dataclass(frozen=True, slots=True)
class GeometryTolerance:
    """Numeric policy shared by narrow phase and CPU SDF references."""

    absolute: float = DEFAULT_GEOMETRY_TOLERANCE
    sweep: float = DEFAULT_SWEEP_TOLERANCE
    max_nodes: int = DEFAULT_DISTANCE_MAX_NODES

    def __post_init__(self) -> None:
        if not isfinite(self.absolute) or self.absolute <= 0:
            raise ValueError("absolute tolerance must be finite and positive")
        if not isfinite(self.sweep) or self.sweep <= 0:
            raise ValueError("sweep tolerance must be finite and positive")
        if not isinstance(self.max_nodes, int) or self.max_nodes < 1:
            raise ValueError("max_nodes must be a positive integer")


# Process-wide default; tests may construct local GeometryTolerance instances.
DEFAULT_TOLERANCE = GeometryTolerance()


@dataclass(frozen=True, slots=True)
class GeometrySpace:
    """Declares that a quantity is expressed in canonical world geometry space.

    Renderer screen mapping (cover scale, zoom, DPI) is explicitly *not* part of
    this space. Converting world → pixels is a presentation concern only.
    """

    label: str = "world"


WORLD_SPACE = GeometrySpace("world")
SCREEN_SPACE = GeometrySpace("screen")


def assert_world_space(space: GeometrySpace) -> None:
    if space.label != "world":
        raise ValueError(
            "collision and curve distance require world-space geometry; "
            "screen-space approximations are not interchangeable"
        )


__all__ = [
    "DEFAULT_DISTANCE_MAX_NODES",
    "DEFAULT_GEOMETRY_TOLERANCE",
    "DEFAULT_SWEEP_TOLERANCE",
    "DEFAULT_TOLERANCE",
    "GeometrySpace",
    "GeometryTolerance",
    "SCREEN_SPACE",
    "WORLD_SPACE",
    "assert_world_space",
]

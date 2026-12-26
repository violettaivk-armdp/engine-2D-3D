"""Immutable vector asset and style descriptors, independent of rendering backend."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import TypeAlias

from .path import Bounds2D, VectorPath

RGBA: TypeAlias = tuple[float, float, float, float]


def _validate_rgba(color: RGBA) -> None:
    if len(color) != 4 or any(not isfinite(channel) or not 0.0 <= channel <= 1.0 for channel in color):
        raise ValueError("color must be an RGBA tuple with finite channels in [0, 1]")


@dataclass(frozen=True, slots=True)
class VectorGradient:
    """Three-stop path-space gradient, shared by direct and cached GPU rendering.

    Linear geometry is (x0,y0,x1,y1); radial geometry is (focus_x,focus_y,rx,ry).
    Stops are 0, midpoint, 1. Colors are straight RGBA; coverage premultiplies once.
    """
    kind: str
    geometry: tuple[float, float, float, float]
    light: RGBA
    dark: RGBA
    midpoint: float = 0.5

    def __post_init__(self):
        for name in ("geometry", "light", "dark"):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        if self.kind not in {"linear", "radial"}:
            raise ValueError("gradient kind must be linear or radial")
        if len(self.geometry) != 4 or not all(isfinite(x) for x in self.geometry):
            raise ValueError("gradient geometry must be four finite numbers")
        x, y, a, b = self.geometry
        if self.kind == "radial" and (a <= 0 or b <= 0):
            raise ValueError("radial radii must be positive")
        if self.kind == "linear" and (a-x)**2 + (b-y)**2 < 1e-12:
            raise ValueError("linear gradient endpoints must differ")
        if not isfinite(self.midpoint) or not 0 < self.midpoint < 1:
            raise ValueError("gradient midpoint must lie in (0,1)")
        _validate_rgba(self.light)
        _validate_rgba(self.dark)


@dataclass(frozen=True, slots=True)
class VectorFill:
    """Solid or three-stop gradient fill; the path retains its own fill rule."""

    color: RGBA
    gradient: VectorGradient | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.color, tuple):
            object.__setattr__(self, "color", tuple(self.color))
        _validate_rgba(self.color)
        if self.gradient is not None and not isinstance(self.gradient, VectorGradient):
            raise ValueError("gradient must be a VectorGradient or None")


@dataclass(frozen=True, slots=True)
class VectorStroke:
    """Stroke style retained as a vector-space width, not expanded into polygons."""

    color: RGBA
    width: float
    line_cap: str = "butt"
    line_join: str = "miter"
    miter_limit: float = 4.0

    def __post_init__(self) -> None:
        if not isinstance(self.color, tuple):
            object.__setattr__(self, "color", tuple(self.color))
        _validate_rgba(self.color)
        if not isfinite(self.width) or self.width < 0.0:
            raise ValueError("stroke width must be finite and non-negative")
        if self.line_cap not in {"butt", "round", "square"}:
            raise ValueError("line_cap must be butt, round, or square")
        if self.line_join not in {"miter", "round", "bevel"}:
            raise ValueError("line_join must be miter, round, or bevel")
        if not isfinite(self.miter_limit) or self.miter_limit < 1.0:
            raise ValueError("miter_limit must be finite and at least 1")


@dataclass(frozen=True, slots=True)
class VectorAsset:
    """Named, reproducible vector asset retaining source path commands verbatim."""

    asset_id: str
    path: VectorPath
    fill: VectorFill | None = None
    stroke: VectorStroke | None = None
    seed: int = 0
    parameters: tuple[tuple[str, float | int | str | bool], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.parameters, tuple):
            object.__setattr__(self, "parameters", tuple(self.parameters))
        if not self.asset_id.strip():
            raise ValueError("asset_id must not be empty")
        if self.fill is None and self.stroke is None:
            raise ValueError("a vector asset must have a fill, a stroke, or both")
        if not isinstance(self.seed, int):
            raise ValueError("asset seed must be an integer")
        if len({key for key, _ in self.parameters}) != len(self.parameters):
            raise ValueError("asset parameter names must be unique")
        for key, value in self.parameters:
            if not key:
                raise ValueError("asset parameter names must not be empty")
            if not isinstance(value, (float, int, str, bool)):
                raise ValueError("asset parameters must be scalar values")
            if isinstance(value, float) and not isfinite(value):
                raise ValueError("asset float parameters must be finite")

    @property
    def bounds(self) -> Bounds2D:
        """Exact geometric path bounds; stroke expansion is renderer-dependent."""
        return self.path.bounds


__all__ = ["RGBA", "VectorAsset", "VectorFill", "VectorGradient", "VectorStroke"]

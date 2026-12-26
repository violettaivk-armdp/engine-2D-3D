"""CPU reference and GPU parameter model for procedural curve deformation."""
from __future__ import annotations
from collections.abc import Callable
from dataclasses import dataclass
from math import isfinite
from typing import Literal
from .path import ClosePath, CubicTo, LineTo, MoveTo, PathCommand, QuadraticTo, VectorPath
from .primitives import Vector2

Displacement = Callable[[Vector2], Vector2]
DeformationMode = Literal["none", "wave_y", "wave_x", "radial_pulse"]

@dataclass(frozen=True, slots=True)
class CurveDeformation:
    """GPU-evaluated deformation parameters; no path/mesh regeneration per frame.

    ``wave_y`` offsets points along Y based on X, ``wave_x`` does the inverse,
    and ``radial_pulse`` displaces points radially around ``origin``. Amplitude is
    in asset-local units; time is supplied by the caller so simulation stays deterministic.
    """
    mode: DeformationMode = "none"
    amplitude: float = 0.0
    frequency: float = 1.0
    phase: float = 0.0
    time: float = 0.0
    origin: Vector2 = Vector2(0.0, 0.0)

    def __post_init__(self) -> None:
        if self.mode not in {"none", "wave_y", "wave_x", "radial_pulse"}:
            raise ValueError(f"unsupported GPU curve deformation mode: {self.mode}")
        if not all(isfinite(v) for v in (self.amplitude, self.frequency, self.phase, self.time, self.origin.x, self.origin.y)):
            raise ValueError("curve deformation parameters must be finite")
        if self.amplitude < 0:
            raise ValueError("curve deformation amplitude must be non-negative")
        if self.frequency < 0:
            raise ValueError("curve deformation frequency must be non-negative")

def deform_path(path: VectorPath, displacement: Displacement) -> VectorPath:
    """Apply a deterministic point displacement to anchors and Bezier controls.

    CPU reference implementation for offline edits and tests. Runtime animation should
    use ``CurveDeformation`` on ``VectorInstance`` to evaluate in the GPU fragment shader.
    """
    def point(p: Vector2) -> Vector2:
        delta=displacement(p)
        if not isinstance(delta, Vector2): raise TypeError("displacement must return Vector2")
        return Vector2(p.x+delta.x,p.y+delta.y)
    result: list[PathCommand]=[]
    for cmd in path.commands:
        if isinstance(cmd,MoveTo): result.append(MoveTo(point(cmd.point)))
        elif isinstance(cmd,LineTo): result.append(LineTo(point(cmd.point)))
        elif isinstance(cmd,QuadraticTo): result.append(QuadraticTo(point(cmd.control),point(cmd.end)))
        elif isinstance(cmd,CubicTo): result.append(CubicTo(point(cmd.control1),point(cmd.control2),point(cmd.end)))
        elif isinstance(cmd,ClosePath): result.append(cmd)
    return VectorPath(tuple(result),path.fill_rule)

__all__=["Displacement","DeformationMode","CurveDeformation","deform_path"]

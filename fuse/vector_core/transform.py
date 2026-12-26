"""Affine transformations that preserve authored Bezier command topology."""
from __future__ import annotations
from dataclasses import dataclass
from math import cos, isfinite, sin
from .path import ClosePath, CubicTo, LineTo, MoveTo, PathCommand, QuadraticTo, VectorPath
from .primitives import Vector2

@dataclass(frozen=True, slots=True)
class Affine2D:
    """2D affine matrix [a c tx; b d ty; 0 0 1]."""
    a: float = 1.0
    b: float = 0.0
    c: float = 0.0
    d: float = 1.0
    tx: float = 0.0
    ty: float = 0.0
    def __post_init__(self) -> None:
        # Direct calls instead of all(<genexpr>): one Affine2D is built per drawn
        # instance per frame, and the generator frame plus temporary tuple cost
        # several times more than the six checks themselves.
        if not (isfinite(self.a) and isfinite(self.b) and isfinite(self.c)
                and isfinite(self.d) and isfinite(self.tx) and isfinite(self.ty)):
            raise ValueError("affine matrix values must be finite")
    def apply(self, p: Vector2) -> Vector2:
        return Vector2(self.a*p.x+self.c*p.y+self.tx, self.b*p.x+self.d*p.y+self.ty)
    def compose(self, other: "Affine2D") -> "Affine2D":
        """Return self(other(point))."""
        return Affine2D(self.a*other.a+self.c*other.b, self.b*other.a+self.d*other.b,
            self.a*other.c+self.c*other.d, self.b*other.c+self.d*other.d,
            self.a*other.tx+self.c*other.ty+self.tx, self.b*other.tx+self.d*other.ty+self.ty)
    @classmethod
    def translation(cls, x: float, y: float) -> "Affine2D": return cls(tx=x,ty=y)
    @classmethod
    def scaling(cls, x: float, y: float | None = None) -> "Affine2D": return cls(a=x,d=x if y is None else y)
    @classmethod
    def rotation(cls, radians: float) -> "Affine2D":
        if not isfinite(radians): raise ValueError("rotation must be finite")
        c,s=cos(radians),sin(radians)
        return cls(c,s,-s,c)
    def transform_path(self, path: VectorPath) -> VectorPath:
        """Transform every endpoint and control point; never flatten curves."""
        out: list[PathCommand]=[]
        for cmd in path.commands:
            if isinstance(cmd,MoveTo): out.append(MoveTo(self.apply(cmd.point)))
            elif isinstance(cmd,LineTo): out.append(LineTo(self.apply(cmd.point)))
            elif isinstance(cmd,QuadraticTo): out.append(QuadraticTo(self.apply(cmd.control),self.apply(cmd.end)))
            elif isinstance(cmd,CubicTo): out.append(CubicTo(self.apply(cmd.control1),self.apply(cmd.control2),self.apply(cmd.end)))
            elif isinstance(cmd,ClosePath): out.append(cmd)
        return VectorPath(tuple(out), path.fill_rule)

@dataclass(frozen=True, slots=True)
class TransformKeyframe:
    time: float
    transform: Affine2D
    def __post_init__(self) -> None:
        if not isfinite(self.time): raise ValueError("keyframe time must be finite")

@dataclass(frozen=True, slots=True)
class TransformTrack:
    """Linear matrix-component interpolation; does not touch or regenerate geometry."""
    keyframes: tuple[TransformKeyframe, ...]
    def __post_init__(self) -> None:
        if not self.keyframes: raise ValueError("transform track requires keyframes")
        if any(b.time <= a.time for a,b in zip(self.keyframes,self.keyframes[1:])):
            raise ValueError("transform keyframe times must be strictly increasing")
    def sample(self, time: float) -> Affine2D:
        if not isfinite(time): raise ValueError("sample time must be finite")
        if time <= self.keyframes[0].time: return self.keyframes[0].transform
        if time >= self.keyframes[-1].time: return self.keyframes[-1].transform
        for left,right in zip(self.keyframes,self.keyframes[1:]):
            if left.time <= time <= right.time:
                t=(time-left.time)/(right.time-left.time)
                return Affine2D(*(a+(b-a)*t for a,b in zip(
                    (left.transform.a,left.transform.b,left.transform.c,left.transform.d,left.transform.tx,left.transform.ty),
                    (right.transform.a,right.transform.b,right.transform.c,right.transform.d,right.transform.tx,right.transform.ty))))
        raise RuntimeError("unreachable transform interpolation state")

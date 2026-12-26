"""Curve-aware point distance using Bezier subdivision and certified bounds.

This computes unsigned Euclidean distance to the original line/quadratic/cubic
segments. It does not polygonize curves. The returned interval bounds the true
minimum within the requested tolerance; callers must inspect ``converged``.
Signed fill distance and MSDF edge coloring are separate, not implied here.
"""
from __future__ import annotations
from dataclasses import dataclass
from array import array
from functools import lru_cache
from heapq import heappop, heappush
from itertools import count
from math import hypot, isfinite, inf
from .path import ClosePath, CubicTo, LineTo, MoveTo, QuadraticTo, VectorPath
from .primitives import Vector2

@dataclass(frozen=True, slots=True)
class CurveDistanceResult:
    distance: float
    lower_bound: float
    upper_bound: float
    evaluations: int
    converged: bool

@dataclass(frozen=True, slots=True)
class _Bezier:
    points: tuple[Vector2, ...]
    def at(self,t:float)->Vector2:
        row=list(self.points)
        while len(row)>1:
            row=[Vector2(row[i].x*(1-t)+row[i+1].x*t,row[i].y*(1-t)+row[i+1].y*t) for i in range(len(row)-1)]
        return row[0]
    def split(self)->tuple["_Bezier","_Bezier"]:
        levels=[list(self.points)]
        while len(levels[-1])>1:
            r=levels[-1]; levels.append([Vector2((r[i].x+r[i+1].x)*.5,(r[i].y+r[i+1].y)*.5) for i in range(len(r)-1)])
        left=tuple(level[0] for level in levels)
        right=tuple(level[-1] for level in reversed(levels))
        return _Bezier(left),_Bezier(right)
    def lower(self,p:Vector2)->float:
        # Distance to the control-point AABB is a conservative lower bound,
        # because the complete Bezier lies inside its convex hull/AABB.
        xs=[q.x for q in self.points]; ys=[q.y for q in self.points]
        dx=max(min(xs)-p.x,0.0,p.x-max(xs)); dy=max(min(ys)-p.y,0.0,p.y-max(ys))
        return hypot(dx,dy)


_collision_core = None
_native_core_checked = False
_vector_native = None
_vector_native_checked = False


def _get_native_collision_core():
    """Load the runtime extension lazily to avoid a world_runtime import cycle."""
    global _collision_core, _native_core_checked
    if not _native_core_checked:
        _native_core_checked = True
        try:
            from ...world_runtime.native import collision_core
        except (ImportError, OSError):
            collision_core = None
        _collision_core = collision_core
    return _collision_core


def _get_native_vector_core():
    global _vector_native, _vector_native_checked
    if not _vector_native_checked:
        _vector_native_checked = True
        try:
            from . import vector_geometry_core
        except (ImportError, OSError):
            vector_geometry_core = None
        _vector_native = vector_geometry_core
    return _vector_native

@lru_cache(maxsize=256)
def _native_path_buffers(commands: tuple):
    """Pack immutable source commands once; cached buffers are private and read-only by convention."""
    degrees = array("i")
    points = array("d")
    current = start = None

    def append(degree: int, values: tuple[float, ...]) -> None:
        degrees.append(degree)
        packed = list(values)
        packed.extend([0.0] * (8 - len(packed)))
        points.extend(packed)

    for command in commands:
        if isinstance(command, MoveTo):
            current = start = command.point
        elif isinstance(command, LineTo):
            append(1, (current.x, current.y, command.point.x, command.point.y))
            current = command.point
        elif isinstance(command, QuadraticTo):
            append(2, (current.x, current.y, command.control.x, command.control.y,
                       command.end.x, command.end.y))
            current = command.end
        elif isinstance(command, CubicTo):
            append(3, (current.x, current.y, command.control1.x, command.control1.y,
                       command.control2.x, command.control2.y, command.end.x, command.end.y))
            current = command.end
        elif isinstance(command, ClosePath):
            if current != start:
                append(1, (current.x, current.y, start.x, start.y))
            current = start
    return degrees, points


def _segments(path:VectorPath):
    current=None; start=None
    for cmd in path.commands:
        if isinstance(cmd,MoveTo): current=cmd.point; start=cmd.point
        elif isinstance(cmd,LineTo):
            yield _Bezier((current,cmd.point)); current=cmd.point
        elif isinstance(cmd,QuadraticTo):
            yield _Bezier((current,cmd.control,cmd.end)); current=cmd.end
        elif isinstance(cmd,CubicTo):
            yield _Bezier((current,cmd.control1,cmd.control2,cmd.end)); current=cmd.end
        elif isinstance(cmd,ClosePath):
            if current != start: yield _Bezier((current,start))
            current=start

@dataclass(frozen=True, slots=True)
class ClosestPointResult:
    """Nearest point on the original path centerline (no polyline substitution)."""

    point: Vector2
    distance: float
    lower_bound: float
    upper_bound: float
    evaluations: int
    converged: bool


def closest_point_to_path(
    point: Vector2,
    path: VectorPath,
    *,
    tolerance: float = 1e-7,
    max_nodes: int = 100000,
) -> ClosestPointResult:
    """Locate the closest centerline point with a certified distance interval.

    Curve segments are refined by de Casteljau subdivision only — the path is
    never replaced by a flattened polyline used as geometry.
    """
    if not isfinite(tolerance) or tolerance <= 0:
        raise ValueError("tolerance must be finite and positive")
    if not isinstance(max_nodes, int) or max_nodes < 1:
        raise ValueError("max_nodes must be a positive integer")
    vector_native = _get_native_vector_core()
    native = getattr(vector_native, "query_path_native", None) if vector_native is not None else None
    if native is not None:
        degrees, controls = _native_path_buffers(path.commands)
        x, y, distance, lower, _winding, evaluations, converged = native(
            degrees, controls, point.x, point.y, tolerance, max_nodes, 0
        )
        return ClosestPointResult(Vector2(x, y), distance, lower, distance, evaluations, converged)
    collision_core = _get_native_collision_core()
    native = getattr(collision_core, "closest_point_beziers_native", None) if collision_core is not None else None
    if native is not None:
        degrees, controls = _native_path_buffers(path.commands)
        x, y, distance, lower, evaluations, converged = native(
            degrees, controls, point.x, point.y, tolerance, max_nodes
        )
        return ClosestPointResult(Vector2(x, y), distance, lower, distance, evaluations, converged)
    queue: list = []
    serial = count()
    best = inf
    best_point: Vector2 | None = None
    evaluations = 0

    def consider(candidate: Vector2) -> None:
        nonlocal best, best_point, evaluations
        d = point.distance_to(candidate)
        evaluations += 1
        if d < best:
            best = d
            best_point = candidate

    for seg in _segments(path):
        if len(seg.points) == 2:
            a, b = seg.points
            dx, dy = b.x - a.x, b.y - a.y
            denom = dx * dx + dy * dy
            t = 0.0 if denom == 0.0 else max(0.0, min(1.0, ((point.x - a.x) * dx + (point.y - a.y) * dy) / denom))
            consider(Vector2(a.x + t * dx, a.y + t * dy))
            continue
        for t in (0.0, 0.5, 1.0):
            consider(seg.at(t))
        lb = seg.lower(point)
        heappush(queue, (lb, next(serial), seg))
    if best_point is None:
        raise ValueError("path contains no measurable segments")
    if not queue:
        return ClosestPointResult(best_point, best, best, best, evaluations, True)
    nodes = 0
    while queue and nodes < max_nodes:
        global_lb = queue[0][0]
        if best - global_lb <= tolerance:
            break
        lb, _, seg = heappop(queue)
        if lb >= best:
            continue
        left, right = seg.split()
        for child in (left, right):
            mid = child.at(0.5)
            consider(mid)
            child_lb = child.lower(point)
            if child_lb < best:
                heappush(queue, (child_lb, next(serial), child))
        nodes += 1
    lower = min(best, queue[0][0] if queue else best)
    return ClosestPointResult(
        best_point, best, lower, best, evaluations, best - lower <= tolerance
    )



def evaluate_path_segments(path: VectorPath, t: float) -> tuple[array, array]:
    """Evaluate every original path segment at parameter t in the native geometry kernel."""
    if not isfinite(t) or not 0.0 <= t <= 1.0:
        raise ValueError("Bezier parameter t must be finite and in [0, 1]")
    native = _get_native_vector_core()
    if native is None or not hasattr(native, "evaluate_segments_native"):
        raise RuntimeError("native vector geometry backend is unavailable")
    degrees, controls = _native_path_buffers(path.commands)
    return native.evaluate_segments_native(degrees, controls, t)


def distance_to_path(
    point: Vector2,
    path: VectorPath,
    *,
    tolerance: float = 1e-7,
    max_nodes: int = 100000,
) -> CurveDistanceResult:
    """Find distance to path centerline with an explicit error interval.

    The best sampled point is an upper bound; minimum control-box distance over
    the active branch-and-bound queue is a lower bound. No line-segment fallback
    is used for curved commands. ``max_nodes`` bounds work deterministically.
    """
    closest = closest_point_to_path(point, path, tolerance=tolerance, max_nodes=max_nodes)
    return CurveDistanceResult(
        closest.distance,
        closest.lower_bound,
        closest.upper_bound,
        closest.evaluations,
        closest.converged,
    )


__all__ = ["ClosestPointResult", "CurveDistanceResult", "closest_point_to_path", "distance_to_path", "evaluate_path_segments"]

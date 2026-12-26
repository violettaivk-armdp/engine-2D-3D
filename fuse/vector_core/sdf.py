"""Reference signed-distance, MSDF edge assignment and scale-aware raster helpers.

The CPU implementation is the semantic oracle. GPU sampling shader is provided
separately so a backend can compare output against this implementation.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Literal

from .distance import distance_to_path, _get_native_vector_core, _native_path_buffers
from .path import ClosePath, CubicTo, LineTo, MoveTo, QuadraticTo, VectorPath
from .primitives import Vector2

DistanceMode = Literal["sdf", "msdf", "msdfa"]

@dataclass(frozen=True, slots=True)
class SignedDistanceResult:
    distance: float
    inside: bool
    boundary: bool
    converged: bool

@dataclass(frozen=True, slots=True)
class ColoredEdge:
    start: Vector2
    command: LineTo | QuadraticTo | CubicTo
    color: int
    contour: int

@dataclass(frozen=True, slots=True)
class DistanceField:
    width: int
    height: int
    channels: int
    values: tuple[float, ...]
    mode: DistanceMode
    scale: float

    def pixel(self, x: int, y: int) -> tuple[float, ...]:
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise IndexError("pixel coordinate outside distance field")
        i = (y * self.width + x) * self.channels
        return self.values[i:i + self.channels]


def _coords(command: LineTo | QuadraticTo | CubicTo, start: Vector2, axis: str) -> tuple[float, ...]:
    if isinstance(command, LineTo): return (getattr(start, axis), getattr(command.point, axis))
    if isinstance(command, QuadraticTo): return (getattr(start, axis), getattr(command.control, axis), getattr(command.end, axis))
    return (getattr(start, axis), getattr(command.control1, axis), getattr(command.control2, axis), getattr(command.end, axis))


def _eval(values: tuple[float, ...], t: float) -> float:
    row = list(values)
    while len(row) > 1:
        row = [row[i] + (row[i + 1] - row[i]) * t for i in range(len(row) - 1)]
    return row[0]


def _derivative_roots(v: tuple[float, ...]) -> tuple[float, ...]:
    if len(v) == 2:
        return ()
    if len(v) == 3:
        d = v[0] - 2 * v[1] + v[2]
        if abs(d) < 1e-15: return ()
        t = (v[0] - v[1]) / d
        return (t,) if 0 < t < 1 else ()
    # derivative of cubic Bezier is quadratic; solve via stable enough coefficient form.
    a = -v[0] + 3*v[1] - 3*v[2] + v[3]
    b = 2*(v[0] - 2*v[1] + v[2])
    c = v[1] - v[0]
    if abs(a) < 1e-15:
        if abs(b) < 1e-15: return ()
        t = -c / b
        return (t,) if 0 < t < 1 else ()
    disc = b*b - 4*a*c
    if disc <= 0: return ()
    root = disc**0.5
    return tuple(t for t in ((-b-root)/(2*a), (-b+root)/(2*a)) if 0 < t < 1)


def _ray_winding(point: Vector2, path: VectorPath) -> int:
    """Count rightward crossings on monotone curve intervals (half-open endpoints)."""
    winding = 0
    current = start = None
    closed_commands = []
    contour = []
    for command in path.commands:
        if isinstance(command, MoveTo):
            contour = [command]
        elif isinstance(command, ClosePath):
            contour.append(command)
            closed_commands.extend(contour)
            contour = [MoveTo(start)] if start is not None else []
        else:
            contour.append(command)
        if isinstance(command, MoveTo):
            start = command.point
    for cmd in closed_commands:
        if isinstance(cmd, MoveTo): current = start = cmd.point; continue
        if isinstance(cmd, ClosePath):
            if current is not None and start is not None and current != start:
                winding += _line_crossing(point, current, start)
            current = start
            continue
        assert current is not None
        ys = _coords(cmd, current, "y")
        xs = _coords(cmd, current, "x")
        cuts = (0.0, *sorted(_derivative_roots(ys)), 1.0)
        for lo, hi in zip(cuts, cuts[1:]):
            y0, y1 = _eval(ys, lo), _eval(ys, hi)
            # Half-open intervals count shared vertices once and discard tangencies.
            if not ((y0 <= point.y < y1) or (y1 <= point.y < y0)):
                continue
            left, right = lo, hi
            rising = y1 > y0
            for _ in range(48):
                mid = (left + right) * 0.5
                ym = _eval(ys, mid)
                if (ym < point.y) == rising: left = mid
                else: right = mid
            t = (left + right) * 0.5
            if _eval(xs, t) > point.x:
                winding += 1 if rising else -1
        current = cmd.point if isinstance(cmd, LineTo) else cmd.end
    return winding


def _line_crossing(p: Vector2, a: Vector2, b: Vector2) -> int:
    if not ((a.y <= p.y < b.y) or (b.y <= p.y < a.y)): return 0
    x = a.x + (p.y-a.y)*(b.x-a.x)/(b.y-a.y)
    if x <= p.x: return 0
    return 1 if b.y > a.y else -1


def _all_contours_closed(path: VectorPath) -> bool:
    active = False
    closed = True
    for command in path.commands:
        if isinstance(command, MoveTo):
            if active:
                closed = False
            active = True
        elif isinstance(command, ClosePath):
            active = False
    return closed and not active


def stroke_distance_to_path(point: Vector2, path: VectorPath, *, width: float,
                            line_cap: str = "butt", line_join: str = "miter",
                            tolerance: float = 1e-5) -> tuple[float, bool]:
    if not isfinite(width) or width < 0:
        raise ValueError("stroke width must be finite and non-negative")
    caps = {"butt": 0, "round": 1, "square": 2}
    joins = {"miter": 0, "round": 1, "bevel": 2}
    if line_cap not in caps or line_join not in joins:
        raise ValueError("unsupported line cap or join")
    native = _get_native_vector_core()
    if native is not None and hasattr(native, "stroke_distance_native"):
        degrees, controls = _native_path_buffers(path.commands)
        return native.stroke_distance_native(degrees, controls, point.x, point.y, width,
                                             caps[line_cap], joins[line_join])
    result = distance_to_path(point, path, tolerance=tolerance)
    return result.distance - width * 0.5, result.converged


def rasterize_coverage(path: VectorPath, *, width: int, height: int, scale: float = 1.0,
                       origin: Vector2 = Vector2(0, 0), tolerance: float = 1e-4) -> tuple[float, ...]:
    if width < 1 or height < 1:
        raise ValueError("width and height must be positive")
    if not isfinite(scale) or scale <= 0:
        raise ValueError("scale must be finite and positive")
    native = _get_native_vector_core()
    if native is None or not hasattr(native, "rasterize_coverage_native"):
        raise RuntimeError("native vector geometry backend is unavailable")
    if not _all_contours_closed(path):
        raise ValueError("native coverage rasterizer currently requires closed contours")
    degrees, controls = _native_path_buffers(path.commands)
    return tuple(native.rasterize_coverage_native(degrees, controls, width, height, scale, scale,
                                                  origin.x, origin.y, tolerance, scale, 1 if path.fill_rule == "even_odd" else 0))


def signed_distance_to_path(point: Vector2, path: VectorPath, *, tolerance: float = 1e-5) -> SignedDistanceResult:
    """Return negative-inside distance, honoring non-zero/even-odd fill rules.

    Open contours contribute to boundary distance but not a closed fill region.
    The distance sign is only meaningful where the nearest-distance solver converges.
    """
    native = _get_native_vector_core()
    if native is not None and hasattr(native, "query_path_native") and _all_contours_closed(path):
        degrees, controls = _native_path_buffers(path.commands)
        _x, _y, distance, _lower, winding, _evaluations, converged = native.query_path_native(
            degrees, controls, point.x, point.y, tolerance, 100000, 0
        )
    else:
        nearest = distance_to_path(point, path, tolerance=tolerance)
        distance, converged = nearest.distance, nearest.converged
        winding = _ray_winding(point, path)
    boundary = distance <= tolerance
    inside = (winding != 0) if path.fill_rule == "non_zero" else (abs(winding) % 2 == 1)
    signed = 0.0 if boundary else (-distance if inside else distance)
    return SignedDistanceResult(signed, inside and not boundary, boundary, converged)


def color_edges(path: VectorPath) -> tuple[ColoredEdge, ...]:
    """Assign cyclic RGB channels to source edges; source curves remain unchanged.

    Coloring is deterministic and contour-local. It deliberately avoids geometric
    rewriting; corner-aware production coloring may override channel assignments.
    """
    edges: list[ColoredEdge] = []
    current = start = None
    contour = -1
    color = 0
    for cmd in path.commands:
        if isinstance(cmd, MoveTo): current = start = cmd.point; contour += 1; color = 0
        elif isinstance(cmd, ClosePath):
            if current is not None and start is not None and current != start:
                edges.append(ColoredEdge(current, LineTo(start), color, contour)); color = (color+1)%3
            current = start
        else:
            assert current is not None
            edges.append(ColoredEdge(current, cmd, color, contour)); color = (color+1)%3
            current = cmd.point if isinstance(cmd, LineTo) else cmd.end
    return tuple(edges)


def median3(a: float, b: float, c: float) -> float:
    return max(min(a, b), min(max(a, b), c))


def decode_msdf(rgb: tuple[float, float, float], *, range_value: float = 1.0) -> float:
    if not isfinite(range_value) or range_value <= 0: raise ValueError("range_value must be finite and positive")
    return (median3(*rgb) - 0.5) * range_value


def rasterize_reference(path: VectorPath, *, width: int, height: int, scale: float = 1.0,
                        mode: DistanceMode = "sdf", origin: Vector2 = Vector2(0, 0),
                        tolerance: float = 1e-4) -> DistanceField:
    """Rasterize signed distances at pixel centers in path units, for reference tests."""
    if width < 1 or height < 1: raise ValueError("width and height must be positive")
    if not isfinite(scale) or scale <= 0: raise ValueError("scale must be finite and positive")
    if mode not in ("sdf", "msdf", "msdfa"): raise ValueError("unsupported distance-field mode")
    channels = 1 if mode == "sdf" else (4 if mode == "msdfa" else 3)
    edges = color_edges(path)
    values: list[float] = []
    for y in range(height):
        for x in range(width):
            p = Vector2(origin.x + (x + 0.5)/scale, origin.y + (y + 0.5)/scale)
            result = signed_distance_to_path(p, path, tolerance=tolerance)
            if channels == 1: values.append(result.distance * scale)
            else:
                distances = [float("inf")] * 3
                # Channel-wise nearest distance is the CPU MSDF oracle; sign comes from fill rule.
                for edge in edges:
                    edge_path = VectorPath((MoveTo(edge.start), edge.command))
                    d = distance_to_path(p, edge_path, tolerance=tolerance).distance
                    distances[edge.color] = min(distances[edge.color], d)
                sign = -1.0 if result.inside else 1.0
                rgb = [sign * d * scale if isfinite(d) else result.distance * scale for d in distances]
                values.extend(rgb)
                if channels == 4: values.append(result.distance * scale)
    return DistanceField(width, height, channels, tuple(values), mode, scale)


MSDF_FRAGMENT_GLSL = r'''#version 330 core
in vec2 v_uv;
uniform sampler2D u_distance_field;
uniform vec4 u_fill_color;
uniform float u_px_range;
out vec4 frag_color;
float median3(vec3 v) { return max(min(v.r, v.g), min(max(v.r, v.g), v.b)); }
void main() {
    vec3 encoded = texture(u_distance_field, v_uv).rgb;
    float sd = (median3(encoded) - 0.5) * u_px_range;
    float aa = max(fwidth(sd), 1e-5);
    float alpha = clamp(0.5 - sd / aa, 0.0, 1.0);
    frag_color = vec4(u_fill_color.rgb, u_fill_color.a * alpha);
}
'''


MSDFA_FRAGMENT_GLSL = r'''#version 330 core
in vec2 v_uv;
uniform sampler2D u_distance_field;
uniform vec4 u_fill_color;
uniform vec4 u_shadow_color;
uniform float u_px_range;
uniform float u_shadow_spread;
out vec4 frag_color;
float median3(vec3 v) { return max(min(v.r, v.g), min(max(v.r, v.g), v.b)); }
void main() {
    vec4 encoded = texture(u_distance_field, v_uv);
    float fill_sd = (median3(encoded.rgb) - 0.5) * u_px_range;
    float shadow_sd = (encoded.a - 0.5) * u_px_range - u_shadow_spread;
    float fill_aa = max(fwidth(fill_sd), 1e-5);
    float shadow_aa = max(fwidth(shadow_sd), 1e-5);
    float fill_alpha = clamp(0.5 - fill_sd / fill_aa, 0.0, 1.0);
    float shadow_alpha = clamp(0.5 - shadow_sd / shadow_aa, 0.0, 1.0);
    float fill_opacity = u_fill_color.a * fill_alpha;
    float shadow_opacity = u_shadow_color.a * shadow_alpha;
    float output_alpha = fill_opacity + shadow_opacity * (1.0 - fill_opacity);
    vec3 output_rgb = (
        u_fill_color.rgb * fill_opacity
        + u_shadow_color.rgb * shadow_opacity * (1.0 - fill_opacity)
    ) / max(output_alpha, 1e-5);
    frag_color = vec4(output_rgb, output_alpha);
}
'''



MSDF_FRAGMENT_GLSL_ES300 = r'''#version 300 es
precision highp float;
in vec2 v_uv;
uniform sampler2D u_distance_field;
uniform vec4 u_fill_color;
uniform float u_px_range;
out vec4 frag_color;
float median3(vec3 v) { return max(min(v.r, v.g), min(max(v.r, v.g), v.b)); }
void main() {
    vec3 encoded = texture(u_distance_field, v_uv).rgb;
    float sd = (median3(encoded) - 0.5) * u_px_range;
    float aa = max(fwidth(sd), 1e-5);
    float alpha = clamp(0.5 - sd / aa, 0.0, 1.0);
    frag_color = vec4(u_fill_color.rgb, u_fill_color.a * alpha);
}
'''


MSDFA_FRAGMENT_GLSL_ES300 = r'''#version 300 es
precision highp float;
in vec2 v_uv;
uniform sampler2D u_distance_field;
uniform vec4 u_fill_color;
uniform vec4 u_shadow_color;
uniform float u_px_range;
uniform float u_shadow_spread;
out vec4 frag_color;
float median3(vec3 v) { return max(min(v.r, v.g), min(max(v.r, v.g), v.b)); }
void main() {
    vec4 encoded = texture(u_distance_field, v_uv);
    float fill_sd = (median3(encoded.rgb) - 0.5) * u_px_range;
    float shadow_sd = (encoded.a - 0.5) * u_px_range - u_shadow_spread;
    float fill_aa = max(fwidth(fill_sd), 1e-5);
    float shadow_aa = max(fwidth(shadow_sd), 1e-5);
    float fill_alpha = clamp(0.5 - fill_sd / fill_aa, 0.0, 1.0);
    float shadow_alpha = clamp(0.5 - shadow_sd / shadow_aa, 0.0, 1.0);
    float fill_opacity = u_fill_color.a * fill_alpha;
    float shadow_opacity = u_shadow_color.a * shadow_alpha;
    float output_alpha = fill_opacity + shadow_opacity * (1.0 - fill_opacity);
    vec3 output_rgb = (
        u_fill_color.rgb * fill_opacity
        + u_shadow_color.rgb * shadow_opacity * (1.0 - fill_opacity)
    ) / max(output_alpha, 1e-5);
    frag_color = vec4(output_rgb, output_alpha);
}
'''

__all__ = [
    "MSDFA_FRAGMENT_GLSL",
    "MSDF_FRAGMENT_GLSL_ES300",
    "MSDFA_FRAGMENT_GLSL_ES300",
    "ColoredEdge",
    "DistanceField",
    "MSDF_FRAGMENT_GLSL",
    "SignedDistanceResult",
    "color_edges",
    "decode_msdf",
    "median3",
    "rasterize_reference",
    "rasterize_coverage",
    "stroke_distance_to_path",
    "signed_distance_to_path",
]

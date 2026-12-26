# -*- coding: utf-8 -*-
"""TrueViolet SDF rendering core.

GLSL profiles: ``es300`` (OpenGL ES 3.0 / WebGL 2) and ``desktop330``.
Importing this module does not require PyOpenGL; GL functions are loaded lazily
when compilation is requested, allowing CPU-only tests and tooling.

Mathematical contracts
----------------------
* SDF sign convention: negative inside, zero on the boundary, positive outside.
* sdCircle, sdRoundedBox and sdCapsule return Euclidean signed distance for valid
  parameters. sdRoundedBox expects non-negative half-size and corner radius;
  radius is clamped to the smaller half-size.
* smin/smax are smooth approximations, not exact Euclidean SDF composition.
* opRepeat is a domain fold. Its output is not itself a distance function; callers
  must apply an SDF to the folded point and account for cell boundaries as needed.
* linearGradT / radialGradT / radialEllipseT return normalized gradient parameters,
  not distances. Degenerate inputs have deterministic finite fallbacks.
* aaa expects a screen-space distance-like value and a derivative width. Its width
  is clamped to avoid equal smoothstep edges; this does not make a non-SDF exact.
* The demo's sinusoidal ground field ``groundY(x) - y`` is a vertical residual,
  not an exact Euclidean distance to the curve. It is suitable for a simple fill,
  but not guaranteed for metric offsets or precise strokes on the curve.
"""
from __future__ import annotations

from typing import Literal

ShaderProfile = Literal["es300", "desktop330"]

VERTEX_SHADER = r"""#version 300 es
layout(location = 0) in vec2 aPos;
out vec2 vUV;
uniform vec2 uResolution;
void main() {
    vUV.x = (aPos.x * 0.5 + 0.5) * uResolution.x;
    vUV.y = (1.0 - (aPos.y * 0.5 + 0.5)) * uResolution.y;
    gl_Position = vec4(aPos, 0.0, 1.0);
}
"""

CORE_GLSL = r"""#version 300 es
precision highp float;
precision highp int;
layout(location = 0) out vec4 fragColor;

const float TV_EPS = 1e-6;

// Analytic anti-aliasing. Positive d is outside; coverage falls from 1 to 0.
float aaa(float d, float aaf) {
    float width = max(abs(aaf), 1e-4);
    return 1.0 - smoothstep(-0.5 * width, 0.5 * width, d);
}
// Coverage of a centered stroke around an SDF boundary. thickness is in the
// same coordinate space as d; for screen-space width use a screen-space d.
float strokeAA(float d, float thickness, float aaf) {
    return aaa(abs(d) - 0.5 * max(thickness, 0.0), aaf);
}

vec2 rot(vec2 v, float a) {
    float c = cos(a), s = sin(a);
    return vec2(c * v.x + s * v.y, -s * v.x + c * v.y);
}

float hash(vec2 p) {
    return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453);
}
vec3 dither(vec3 col, vec2 fragCoord) {
    return col + (hash(fragCoord) - 0.5) / 255.0;
}

// Exact Euclidean SDFs for valid radii/half-sizes; negative inside.
float sdCircle(vec2 p, vec2 c, float r) {
    return length(p - c) - max(r, 0.0);
}
float sdBox(vec2 p, vec2 c, vec2 hs) {
    vec2 halfSize = max(abs(hs), vec2(0.0));
    vec2 delta = p - c;
    // Degenerate boxes are segments or points, whose distance is non-negative.
    if (halfSize.x <= TV_EPS && halfSize.y <= TV_EPS) return length(delta);
    if (halfSize.x <= TV_EPS) return length(vec2(delta.x, max(abs(delta.y) - halfSize.y, 0.0)));
    if (halfSize.y <= TV_EPS) return length(vec2(max(abs(delta.x) - halfSize.x, 0.0), delta.y));
    vec2 q = abs(delta) - halfSize;
    return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0);
}
float sdRoundedBox(vec2 p, vec2 c, vec2 hs, float r) {
    vec2 halfSize = max(abs(hs), vec2(0.0));
    float radius = clamp(r, 0.0, min(halfSize.x, halfSize.y));
    if (radius <= 0.0) return sdBox(p, c, halfSize);
    vec2 q = abs(p - c) - halfSize + radius;
    return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - radius;
}
float sdCapsule(vec2 p, vec2 a, vec2 b, float r) {
    vec2 pa = p - a;
    vec2 ba = b - a;
    float l2 = dot(ba, ba);
    float h = l2 <= 1e-12 ? 0.0 : clamp(dot(pa, ba) / l2, 0.0, 1.0);
    return length(pa - ba * h) - max(r, 0.0);
}
float sdSegment(vec2 p, vec2 a, vec2 b, float w) {
    return sdCapsule(p, a, b, w);
}

// Composition: hard boolean operations preserve the standard sign convention.
// Smooth min/max are visual blends and are not exact Euclidean SDFs in the blend.
float smin(float a, float b, float k) {
    if (k <= TV_EPS) return min(a, b);
    float h = clamp(0.5 + 0.5 * (b - a) / k, 0.0, 1.0);
    return mix(b, a, h) - k * h * (1.0 - h);
}
float smax(float a, float b, float k) { return -smin(-a, -b, k); }
float opUnion(float a, float b) { return min(a, b); }
float opSubtract(float a, float b) { return max(-a, b); }
float opIntersect(float a, float b) { return max(a, b); }

// Domain operations. A zero repeat period leaves that coordinate unchanged.
vec2 opRepeat(vec2 p, vec2 c) {
    vec2 q = p;
    if (abs(c.x) > TV_EPS) q.x = p.x - c.x * floor(p.x / c.x + 0.5);
    if (abs(c.y) > TV_EPS) q.y = p.y - c.y * floor(p.y / c.y + 0.5);
    return q;
}
vec2 opMirrorX(vec2 p) { return vec2(abs(p.x), p.y); }
vec2 opMirrorY(vec2 p) { return vec2(p.x, abs(p.y)); }

// Gradient parameter helpers; these are normalized coordinates, not distances.
float linearGradT(vec2 p, vec2 start, vec2 end) {
    vec2 d = end - start;
    float denom = dot(d, d);
    if (denom <= 1e-12) return 0.0;
    return clamp(dot(p - start, d) / denom, 0.0, 1.0);
}
float linearGradByAngle(vec2 p, vec2 center, float angle, float len) {
    if (abs(len) <= TV_EPS) return 0.5;
    vec2 dir = vec2(cos(angle), sin(angle));
    return clamp(dot(p - center, dir) / abs(len) + 0.5, 0.0, 1.0);
}
float radialGradT(vec2 p, vec2 center, float radius) {
    if (abs(radius) <= TV_EPS) return length(p - center) <= TV_EPS ? 0.0 : 1.0;
    return clamp(length(p - center) / abs(radius), 0.0, 1.0);
}
float radialEllipseT(vec2 p, vec2 center, vec2 radii) {
    vec2 delta = p - center;
    vec2 safeRadii = max(abs(radii), vec2(TV_EPS));
    return clamp(length(delta / safeRadii), 0.0, 1.0);
}
vec3 easedGrad(float t, vec3 c0, vec3 c1) {
    float s = t * t * (3.0 - 2.0 * t);
    return mix(c0, c1, s);
}
vec3 grad3(float t, vec3 c0, vec3 c1, vec3 c2) {
    t = clamp(t, 0.0, 1.0);
    return t < 0.5 ? mix(c0, c1, t * 2.0) : mix(c1, c2, (t - 0.5) * 2.0);
}
vec3 grad4(float t, vec3 c0, vec3 c1, vec3 c2, vec3 c3) {
    t = clamp(t, 0.0, 1.0);
    if (t < 1.0 / 3.0) return mix(c0, c1, t * 3.0);
    if (t < 2.0 / 3.0) return mix(c1, c2, (t - 1.0 / 3.0) * 3.0);
    return mix(c2, c3, (t - 2.0 / 3.0) * 3.0);
}
"""

# GLSL ES and desktop core use different version directives and precision rules.
VERTEX_SHADER_DESKTOP = VERTEX_SHADER.replace("#version 300 es", "#version 330 core")
CORE_GLSL_DESKTOP = CORE_GLSL.replace("#version 300 es", "#version 330 core").replace(
    "precision highp float;\nprecision highp int;\n", "")


def get_shader_prefix(profile: ShaderProfile = "es300") -> tuple[str, str]:
    """Return (vertex prefix, fragment-core prefix) for a supported GLSL profile."""
    if profile == "es300":
        return VERTEX_SHADER, CORE_GLSL
    if profile == "desktop330":
        return VERTEX_SHADER_DESKTOP, CORE_GLSL_DESKTOP
    raise ValueError(f"Unsupported shader profile {profile!r}; expected 'es300' or 'desktop330'")


def _gl_functions(gl_module=None):
    if gl_module is None:
        try:
            from OpenGL import GL as gl_module
        except ImportError as exc:
            raise RuntimeError(
                "PyOpenGL is required to compile shaders; CPU-only imports do not require it"
            ) from exc
    names = (
        "glCreateShader", "glShaderSource", "glCompileShader", "glGetShaderiv",
        "glGetShaderInfoLog", "GL_COMPILE_STATUS", "glCreateProgram", "glAttachShader",
        "glLinkProgram", "glGetProgramiv", "glGetProgramInfoLog", "GL_LINK_STATUS",
        "glDeleteShader", "glDeleteProgram", "glBindAttribLocation",
        "glGetString", "GL_VERSION", "GL_VERTEX_SHADER", "GL_FRAGMENT_SHADER",
    )
    try:
        return {name: getattr(gl_module, name) for name in names}
    except AttributeError as exc:
        raise RuntimeError(f"OpenGL module lacks required shader API member: {exc}") from exc


def _decode_log(value) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


class OpenGLContextUnavailable(RuntimeError):
    """Raised when shader compilation is attempted without a current GL context."""


def compile_shader(src: str, shader_type: int, gl_module=None) -> int:
    """Compile one shader; delete the GL shader object if compilation fails."""
    gl = _gl_functions() if gl_module is None else _gl_functions(gl_module)
    shader = gl["glCreateShader"](shader_type)
    if not shader:
        version = None
        try:
            version = gl["glGetString"](gl["GL_VERSION"])
        except Exception:
            pass
        if isinstance(version, bytes):
            version = version.decode("utf-8", "replace")
        detail = "no current OpenGL context" if not version else f"GL_VERSION={version!r}"
        raise OpenGLContextUnavailable(
            f"glCreateShader returned 0 for shader type {shader_type}; {detail}"
        )
    try:
        gl["glShaderSource"](shader, src)
        gl["glCompileShader"](shader)
        if not gl["glGetShaderiv"](shader, gl["GL_COMPILE_STATUS"]):
            log = _decode_log(gl["glGetShaderInfoLog"](shader))
            first_line = src.splitlines()[0] if src.splitlines() else "<empty source>"
            raise RuntimeError(f"Shader compilation failed (type={shader_type}, source={first_line}):\n{log}")
        return shader
    except Exception:
        try:
            gl["glDeleteShader"](shader)
        except Exception:
            pass
        raise


def compile_program(vs_src: str, fs_src: str, attrib_pos: str = "aPos", gl_module=None) -> int:
    """Compile and link a program with exception-safe GL object cleanup.

    A successful call returns a linked program ID. Ownership of that program is
    transferred to the caller, which must call glDeleteProgram while the context
    is current. Shader objects are always deleted after linking or on failure.
    """
    gl = _gl_functions() if gl_module is None else _gl_functions(gl_module)
    vs = fs = program = 0
    try:
        vs = compile_shader(vs_src, gl["GL_VERTEX_SHADER"], gl_module)
        fs = compile_shader(fs_src, gl["GL_FRAGMENT_SHADER"], gl_module)
        program = gl["glCreateProgram"]()
        if not program:
            raise RuntimeError("glCreateProgram returned 0")
        gl["glAttachShader"](program, vs)
        gl["glAttachShader"](program, fs)
        gl["glBindAttribLocation"](program, 0, attrib_pos)
        gl["glLinkProgram"](program)
        if not gl["glGetProgramiv"](program, gl["GL_LINK_STATUS"]):
            log = _decode_log(gl["glGetProgramInfoLog"](program))
            raise RuntimeError(f"Program link failed (attribute={attrib_pos!r}):\n{log}")
        return program
    except Exception:
        if program:
            try:
                gl["glDeleteProgram"](program)
            except Exception:
                pass
        raise
    finally:
        for shader in (vs, fs):
            if shader:
                try:
                    gl["glDeleteShader"](shader)
                except Exception:
                    pass


__all__ = [
    "CORE_GLSL", "CORE_GLSL_DESKTOP", "VERTEX_SHADER", "VERTEX_SHADER_DESKTOP",
    "get_shader_prefix", "compile_shader", "compile_program", "ShaderProfile",
]

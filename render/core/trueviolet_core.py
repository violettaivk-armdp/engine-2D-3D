# -*- coding: utf-8 -*-
"""
trueviolet_core.py — чистое движковое ядро векторного SDF-рендера.

Совместимо с:
  • GLSL ES 1.00 / WebGL 1 / OpenGL ES 2.0
  • PyOpenGL + pygame (DOUBLEBUF | OPENGL)

Что входит (и только это):
  • Analytic AA через fwidth + smoothstep (идеальная кривая на любом zoom)
  • SDF-примитивы: circle, rounded box, capsule/segment, soft-min/max
  • Domain ops: repeat, mirror
  • Базовые градиенты (linear, radial, ellipse) + dither
  • Минимальные helper-функции для компиляции шейдеров

Что НЕ входит (это сцена, не ядро):
  персонаж, кости, частицы, post-FX, анимация, демо-логика.

Использование:

    from trueviolet_core import CORE_GLSL, VERTEX_SHADER, compile_program

    FS = CORE_GLSL + '''
    varying vec2 vUV;
    uniform vec2 uResolution;
    void main() {
        vec2 p = vUV;
        float d = sdCircle(p, uResolution * 0.5, 80.0);
        float cov = aaa(d, fwidth(d));
        gl_FragColor = vec4(vec3(0.2, 0.6, 1.0) * cov, 1.0);
    }
    '''
    prog = compile_program(VERTEX_SHADER, FS)
"""

# PyOpenGL загружается лениво только desktop compile helpers.
# Импорт GLSL-ядра не должен зависеть от desktop libGL/GLX на Android.

# ---------------------------------------------------------------------------
#  VERTEX (fullscreen quad, UV в пикселях)
# ---------------------------------------------------------------------------
VERTEX_SHADER = """
attribute vec2 aPos;
varying vec2 vUV;
uniform vec2 uResolution;
void main() {
    vUV.x = (aPos.x * 0.5 + 0.5) * uResolution.x;
    vUV.y = (1.0 - (aPos.y * 0.5 + 0.5)) * uResolution.y;
    gl_Position = vec4(aPos, 0.0, 1.0);
}
"""

# ---------------------------------------------------------------------------
#  CORE GLSL — всё, что нужно для математически точного SDF + Analytic AA
# ---------------------------------------------------------------------------
CORE_GLSL = r"""
#extension GL_OES_standard_derivatives : enable
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif

// ============================================================
//  Analytic Anti-Aliasing
//  cov = 1 при d << 0 (внутри), 0 при d >> 0 (снаружи)
//  aaf = fwidth(d) даёт ширину перехода ровно в 1 пиксель
//  на любом масштабе без дополнительных семплов.
// ============================================================
float aaa(float d, float aaf) {
    return 1.0 - smoothstep(-aaf * 0.5, aaf * 0.5, d);
}

// ============================================================
//  Thin-feature protection
//  halfW     — локальная полутолщина (радиус по медианной оси),
//              d + halfW = расстояние до оси
//  pixelSize — шаг сетки сэмплов (логический пиксель), в единицах d
//  Если halfW < 0.5*pixelSize, порог сдвигается: d - bias <= 0,
//  и деталь раздувается ровно до 1 логического пикселя.
//  Ядро жёсткое (step), иначе дизеринг снова разобьёт линию в точки.
// ============================================================
float aaaThin(float d, float halfW, float aaf, float pixelSize) {
    // bias чуть сильнее (0.55 вместо 0.5) — стабильнее coverage при движении
    float bias = max(0.55 * pixelSize - halfW, 0.0);
    // запас на округление увеличен 0.01 → 0.06, меньше 0↔1 скачков
    float core = step(d + halfW - 0.5 * pixelSize, 0.06);
    return max(aaa(d - bias, aaf), core);
}

// ============================================================
//  Helpers
// ============================================================
vec2 rot(vec2 v, float a) {
    float c = cos(a), s = sin(a);
    return vec2(c * v.x + s * v.y, -s * v.x + c * v.y);
}

float hash(vec2 p) {
    return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453);
}

// dither против 8-bit banding
vec3 dither(vec3 col, vec2 fragCoord) {
    return col + (hash(fragCoord) - 0.5) / 255.0;
}

// ============================================================
//  SDF primitives
// ============================================================
float sdCircle(vec2 p, vec2 c, float r) {
    return length(p - c) - r;
}

float sdRoundedBox(vec2 p, vec2 c, vec2 hs, float r) {
    vec2 q = abs(p - c) - hs + r;
    return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r;
}

float sdCapsule(vec2 p, vec2 a, vec2 b, float r) {
    vec2 pa = p - a, ba = b - a;
    float h = clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0);
    return length(pa - ba * h) - r;
}

// алиас (часто удобнее по смыслу)
float sdSegment(vec2 p, vec2 a, vec2 b, float w) {
    return sdCapsule(p, a, b, w);
}

// ============================================================
//  Composition
// ============================================================
float smin(float a, float b, float k) {
    float h = clamp(0.5 + 0.5 * (b - a) / k, 0.0, 1.0);
    return mix(b, a, h) - k * h * (1.0 - h);
}
float smax(float a, float b, float k) { return -smin(-a, -b, k); }
float opUnion(float a, float b)      { return min(a, b); }
float opSubtract(float a, float b)   { return max(-a, b); }
float opIntersect(float a, float b)  { return max(a, b); }

// ============================================================
//  Domain ops
// ============================================================
vec2 opRepeat(vec2 p, vec2 c) { return p - c * floor(p / c + 0.5); }
vec2 opMirrorX(vec2 p)        { return vec2(abs(p.x), p.y); }
vec2 opMirrorY(vec2 p)        { return vec2(p.x, abs(p.y)); }

// ============================================================
//  Gradients (linear / radial) — для заливки SDF
// ============================================================
float linearGradT(vec2 p, vec2 start, vec2 end) {
    vec2 d = end - start;
    return clamp(dot(p - start, d) / dot(d, d), 0.0, 1.0);
}

float linearGradByAngle(vec2 p, vec2 center, float angle, float length) {
    vec2 dir = vec2(cos(angle), sin(angle));
    return clamp(dot(p - center, dir) / length + 0.5, 0.0, 1.0);
}

float radialGradT(vec2 p, vec2 center, float radius) {
    return clamp(length(p - center) / radius, 0.0, 1.0);
}

float radialEllipseT(vec2 p, vec2 center, vec2 radii) {
    vec2 d = (p - center) / radii;
    return clamp(length(d), 0.0, 1.0);
}

vec3 easedGrad(float t, vec3 c0, vec3 c1) {
    float s = t * t * (3.0 - 2.0 * t);
    return mix(c0, c1, s);
}

vec3 grad3(float t, vec3 c0, vec3 c1, vec3 c2) {
    t = clamp(t, 0.0, 1.0);
    return t < 0.5 ? mix(c0, c1, t * 2.0)
                   : mix(c1, c2, (t - 0.5) * 2.0);
}

vec3 grad4(float t, vec3 c0, vec3 c1, vec3 c2, vec3 c3) {
    t = clamp(t, 0.0, 1.0);
    if (t < 1.0/3.0) return mix(c0, c1, t * 3.0);
    if (t < 2.0/3.0) return mix(c1, c2, (t - 1.0/3.0) * 3.0);
    return mix(c2, c3, (t - 2.0/3.0) * 3.0);
}
"""

# ---------------------------------------------------------------------------
#  Python helpers — компиляция шейдеров
# ---------------------------------------------------------------------------
def _desktop_shader_api():
    from OpenGL.GL import (
        glCreateShader, glShaderSource, glCompileShader, glGetShaderiv,
        glGetShaderInfoLog, glDeleteShader, glCreateProgram, glAttachShader,
        glBindAttribLocation, glLinkProgram, glGetProgramiv,
        glGetProgramInfoLog, glDeleteProgram, GL_COMPILE_STATUS, GL_LINK_STATUS,
    )
    from .shader_compiler import compile_shader, compile_program

    def decode_log(value):
        return value.decode(errors="replace") if isinstance(value, bytes) else str(value)

    return {
        "create_shader": glCreateShader,
        "shader_source": glShaderSource,
        "compile_shader": glCompileShader,
        "shader_compiled": lambda shader: bool(glGetShaderiv(shader, GL_COMPILE_STATUS)),
        "shader_log": lambda shader: decode_log(glGetShaderInfoLog(shader)),
        "delete_shader": glDeleteShader,
        "create_program": glCreateProgram,
        "attach_shader": glAttachShader,
        "bind_attribute": glBindAttribLocation,
        "link_program": glLinkProgram,
        "program_linked": lambda program: bool(glGetProgramiv(program, GL_LINK_STATUS)),
        "program_log": lambda program: decode_log(glGetProgramInfoLog(program)),
        "delete_program": glDeleteProgram,
    }


def compile_shader(src: str, shader_type: int) -> int:
    """Desktop helper; PyOpenGL is imported only when compilation is requested."""
    from .shader_compiler import compile_shader as compile_common
    return compile_common(_desktop_shader_api(), src, shader_type)


def compile_program(vs_src: str, fs_src: str, attrib_pos: str = "aPos") -> int:
    """Desktop helper using the same compile/link transaction as the GLES backend."""
    from OpenGL.GL import GL_VERTEX_SHADER, GL_FRAGMENT_SHADER
    from .shader_compiler import compile_program as compile_common
    return compile_common(
        _desktop_shader_api(), vs_src, fs_src,
        GL_VERTEX_SHADER, GL_FRAGMENT_SHADER, attrib_pos,
    )

# ---------------------------------------------------------------------------
#  Удобный экспорт
# ---------------------------------------------------------------------------
__all__ = [
    "CORE_GLSL",
    "VERTEX_SHADER",
    "compile_shader",
    "compile_program",
]

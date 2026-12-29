# -*- coding: utf-8 -*-
"""CRT-проход: кинескоп поверх готового пиксельного кадра.
Оптимизировано: mediump, 2-tap scanline, bilinear+offset halo, cached sigma.
"""

_HEADER = '''#version 300 es
precision mediump float;
precision mediump sampler2D;
out vec4 fragColor;
uniform sampler2D uFrame;
uniform vec2 uResolution;
uniform float uPixelSize;
'''

# Ореол: уменьшенная в 16 раз копия кадра (4x4 логических пикселя в texel)
# Оставлен 4x4 для сохранения визуала; генерация кэшируется с CPU-стороны.
GLOW = _HEADER + r'''
void main() {
    vec2 base = floor(gl_FragCoord.xy) * 4.0;
    vec3 sum = vec3(0.0);
    for (int y = 0; y < 4; ++y)
    for (int x = 0; x < 4; ++x) {
        vec3 c = texture(uFrame, (base + vec2(x, y) + 0.5) * uPixelSize / uResolution).rgb;
        sum += c * c;                       // в линейном свете светят яркие
    }
    fragColor = vec4(sqrt(sum / 16.0), 1.0);
}
'''

SCREEN = _HEADER + r'''
uniform sampler2D uGlow;
uniform vec2 uGlowSpan;          // сколько экранных пикселей покрывает ореол

// Константы вынесены — компилятор может свернуть и использовать mad
const float CURVE    = 0.025;    // выпуклость экрана
const float SHARP    = 2.5;      // меньше = мягче по горизонтали
const float CONVERGE = 0.12;     // расхождение лучей R и B (в лог. пикселях)
const float MASK     = 0.18;     // апертурная решётка (↓ anti-shimmer vs logical grid)
const float GLOW     = 0.22;     // свечение / ореол
const float GAIN     = 1.30;     // компенсация яркости

// 2-tap pre-weighted scanline (визуально почти идентично 3-tap при SHARP=2.5)
vec3 scanline(float x, float j) {
    float i = floor(x + 0.5);
    // центр + один сосед в сторону дробной части
    float frac = x - i;
    float n0 = i;
    float n1 = i + sign(frac + 1e-5);   // сосед по направлению
    vec3 d0 = vec3(x - n0) + vec3(CONVERGE, 0.0, -CONVERGE);
    vec3 d1 = vec3(x - n1) + vec3(CONVERGE, 0.0, -CONVERGE);
    vec3 w0 = exp(-SHARP * d0 * d0);
    vec3 w1 = exp(-SHARP * d1 * d1);
    vec3 c0 = texture(uFrame, (vec2(n0, j) + 0.5) * uPixelSize / uResolution).rgb;
    vec3 c1 = texture(uFrame, (vec2(n1, j) + 0.5) * uPixelSize / uResolution).rgb;
    vec3 sum = c0 * c0 * w0 + c1 * c1 * w1;
    vec3 norm = w0 + w1;
    return sum / max(norm, vec3(1e-5));
}

// sigma вычисляется один раз и кэшируется
vec3 beam(vec3 c, float d, vec3 sigma) {
    return c * exp(-0.5 * d * d / (sigma * sigma));
}

void main() {
    // Координаты — mediump достаточно
    vec2 uv = gl_FragCoord.xy / uResolution;
    vec2 cc = uv * 2.0 - 1.0;
    // curve: mad-friendly
    cc *= 1.0 + CURVE * cc.yx * cc.yx;
    vec2 warped = cc * 0.5 + 0.5;
    if (any(lessThan(warped, vec2(0.0))) || any(greaterThan(warped, vec2(1.0)))) {
        fragColor = vec4(0.0, 0.0, 0.0, 1.0);
        return;
    }

    // Scanline grid is screen-locked in logical pixels; every physical pixel
    // inside one logical cell receives the same row and vertical phase.
    vec2 logicalPixel = floor(gl_FragCoord.xy / uPixelSize);
    vec2 pos = warped * uResolution / uPixelSize - 0.5;
    float j = logicalPixel.y;
    float f = 0.5;

    // два scanline
    vec3 s0 = scanline(pos.x, j);
    vec3 s1 = scanline(pos.x, j + 1.0);

    // sigma один раз на каждый цвет (кэш)
    vec3 sigma0 = mix(vec3(0.27), vec3(0.46), sqrt(s0));
    vec3 sigma1 = mix(vec3(0.27), vec3(0.46), sqrt(s1));
    vec3 color = beam(s0, f, sigma0) + beam(s1, 1.0 - f, sigma1);

    // Горизонтальные scanline-полосы привязаны к logical grid.
    float row = mod(logicalPixel.y, 2.0);
    float line = row < 0.5 ? 1.0 : (1.0 - MASK);
    vec3 grille = vec3(line);
    color *= grille * GAIN;

    // Halo: bilinear (LINEAR на текстуре) + 2 смещённых сэмпла
    vec2 g = warped * uResolution / uGlowSpan;
    vec2 t = 1.0 / vec2(textureSize(uGlow, 0));
    vec3 h0 = texture(uGlow, g).rgb;                    // центр (bilinear)
    vec3 h1 = texture(uGlow, g + vec2( t.x,  t.y)).rgb;
    vec3 h2 = texture(uGlow, g + vec2(-t.x, -t.y)).rgb;
    vec3 halo = (h0 * h0) * 0.5 + (h1 * h1 + h2 * h2) * 0.25;
    color += halo * GLOW;

    float vignette = pow(clamp(16.0 * warped.x * warped.y * (1.0 - warped.x) * (1.0 - warped.y), 0.0, 1.0), 0.12);
    fragColor = vec4(sqrt(clamp(color * vignette, 0.0, 1.0)), 1.0);
}
'''

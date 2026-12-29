# -*- coding: utf-8 -*-
"""Универсальный цветокор: фиксированная функция RGB555 -> RGB555.

Не зависит от сцены и картинок. Считается один раз в LUT 1024x32,
в кадре стоит две выборки (интерполяция по синему).
Порядок в пост-пассе: цветокор -> Bayer -> RGB555 -> кривая SNES.
"""

STRENGTH = 1.0        # 0.0 = без цветокора, 1.0 = полный


LUT_BODY = r'''
out vec4 fragColor;
uniform float uStrength;

// --- настройки гаммы (Oklab) ---
const float CHROMA_KNEE = 0.07;              // ниже этого цвет не меняется
const float CHROMA_ROOM = 0.055;              // насколько можно выйти выше
const vec2  SHADOW_TINT = vec2( 0.012, -0.050);   // тени в сине-фиолетовый
const vec2  LIGHT_TINT  = vec2( 0.014,  0.045);   // света в тёплый

vec3 toOklab(vec3 c) {
    vec3 l = mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(0.04045, c));
    vec3 m = pow(mat3(0.4122, 0.2119, 0.0883,
                      0.5363, 0.6807, 0.2817,
                      0.0514, 0.1074, 0.6300) * l, vec3(1.0 / 3.0));
    return mat3(0.2105, 1.9780, 0.0259,
                0.7936, -2.4286, 0.7828,
               -0.0041, 0.4506, -0.8087) * m;
}

vec3 fromOklab(vec3 lab) {
    vec3 m = mat3(1.0, 1.0, 1.0,
                  0.3963, -0.1056, -0.0895,
                  0.2158, -0.0639, -1.2915) * lab;
    vec3 l = mat3( 4.0767, -1.2684, -0.0042,
                  -3.3077,  2.6098, -0.7034,
                   0.2310, -0.3413,  1.7076) * (m * m * m);
    l = clamp(l, 0.0, 1.0);
    return mix(l * 12.92, 1.055 * pow(l, vec3(1.0 / 2.4)) - 0.055, step(0.0031308, l));
}

void main() {
    ivec2 t = ivec2(gl_FragCoord.xy);
    vec3 source = vec3(t.x % 32, t.y, t.x / 32) / 31.0;
    vec3 lab = toOklab(source);

    // 1. мягко прижимаем только кислотные цвета, оттенок сохраняется
    float C = length(lab.yz);
    float over = max(C - CHROMA_KNEE, 0.0);
    float newC = min(C, CHROMA_KNEE) + over / (1.0 + over / CHROMA_ROOM);
    lab.yz *= newC / max(C, 1e-5);

    // 2. общий "свет" на всё: холодные тени, тёплые света
    float weight = 4.0 * lab.x * (1.0 - lab.x);     // чёрный и белый не красим
    lab.yz += mix(SHADOW_TINT, LIGHT_TINT, smoothstep(0.3, 0.75, lab.x)) * clamp(weight, 0.0, 1.0);

    vec3 rgb = clamp(fromOklab(lab), 0.0, 1.0);
    // без округления: в RGB555 переведёт Bayer, и градиенты не слипнутся
    fragColor = vec4(mix(source, rgb, uStrength), 1.0);
}
'''

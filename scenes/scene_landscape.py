# -*- coding: utf-8 -*-
"""Сцена 2: PNG-фон -> пиксельарт + воздушный шар (SDF)."""
import math
from pathlib import Path
import pygame

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BG_FILE = PROJECT_ROOT / 'resources' / 'background' / '1000550891.png'

FRAGMENT_BODY = r'''
in vec2 vUV;
out vec4 fragColor;
uniform vec2 uResolution;
uniform float uTime;
uniform float uPixelSize;
uniform int uPan;                // целочисленный сдвиг в логических пикселях
uniform sampler2D uBackground;   // 1 texel = 1 логический пиксель

void main() {
    vec2 p = vUV;
    float P = uPixelSize;
    ivec2 texel = ivec2(floor(p / P)) + ivec2(uPan, 0);
    texel = clamp(texel, ivec2(0), textureSize(uBackground, 0) - 1);
    vec3 color = texelFetch(uBackground, texel, 0).rgb;

    float s = min(uResolution.x, uResolution.y) / 600.0;
    float speedLogical = floor(22.0 * s / P + 0.5);
    float spanLogical = ceil((uResolution.x + 160.0 * s) / P);
    float startLogical = floor((uResolution.x * 0.7 - 80.0 * s) / P);
    vec2 c = vec2(mod(floor(uTime * speedLogical) + startLogical, spanLogical) * P,
                  floor((uResolution.y * 0.17 + sin(uTime * 0.9) * 7.0 * s) / P) * P);
    vec2 q = p - c;

    // стропы (тоньше пикселя) и корзина
    // halfW чуть увеличен + aaaThin bias стабилизирует coverage при движении
    float rope = min(sdSegment(q, vec2(-20.0, 40.0) * s, vec2(-9.0, 76.0) * s, 0.75 * s),
                     sdSegment(q, vec2( 20.0, 40.0) * s, vec2( 9.0, 76.0) * s, 0.75 * s));
    color = mix(color, vec3(0.20, 0.10, 0.12), aaaThin(rope, 0.75 * s, fwidth(rope), P));
    float basket = sdRoundedBox(q, vec2(0.0, 84.0) * s, vec2(12.0, 9.0) * s, 3.0 * s);
    color = mix(color, vec3(0.42, 0.22, 0.12), aaa(basket, fwidth(basket)));

    // купол
    float d = smin(sdCircle(q, vec2(0.0), 46.0 * s),
                   sdCircle(q, vec2(0.0, 45.0 * s), 9.0 * s), 30.0 * s);
    float u = asin(clamp(q.x / (46.0 * s), -1.0, 1.0));
    float stripe = mod(floor(u * 2.6 + 0.5), 2.0);
    vec3 cloth = mix(vec3(0.86, 0.22, 0.18), vec3(1.0, 0.82, 0.48), stripe);
    // свет слева, от солнца на фоне
    float light = clamp(0.6 - (q.x + q.y * 0.6) / (80.0 * s), 0.0, 1.0);
    cloth *= mix(vec3(0.45, 0.32, 0.55), vec3(1.12, 1.05, 0.92), light);
    if (d > -P) cloth = vec3(0.24, 0.09, 0.17);   // контур в 1 пиксель
    color = mix(color, cloth, aaa(d, fwidth(d)));

    fragColor = vec4(clamp(color, 0.0, 1.0), 1.0);
}
'''


def load_source(screen_w, screen_h, pixel_size):
    """PNG -> исходные RGB-байты и геометрия уменьшения (cover)."""
    image = pygame.image.load(BG_FILE)
    rgb = pygame.Surface(image.get_size(), 0, 32)
    rgb.blit(image, (0, 0))
    sw, sh = rgb.get_width(), rgb.get_height()

    view_w = math.ceil(screen_w / pixel_size)
    view_h = math.ceil(screen_h / pixel_size)
    scale = max(view_w / sw, view_h / sh)
    tw = max(view_w, round(sw * scale))
    th = max(view_h, round(sh * scale))
    step = sh / th                      # исходных пикселей на логический
    origin_y = (th - view_h) // 2 * step
    return (sw, sh, pygame.image.tostring(rgb, 'RGB'),
            tw, view_h, step, origin_y, tw - view_w)


THIN_CONTRAST = 0.16   # меньше = спасает больше деталей, но больше шума

# Уменьшение PNG с защитой тонких линий. Выполняется один раз на GPU.
DOWNSCALE_BODY = r'''
out vec4 fragColor;
uniform sampler2D uSource;
uniform float uStep;        // исходных пикселей на логический
uniform float uOriginY;
uniform float uThreshold;
const float CALM = 0.25;   // допустимая пестрота фона относительно контраста линии

vec3 src(vec2 q) {
    ivec2 i = clamp(ivec2(floor(q)), ivec2(0), textureSize(uSource, 0) - 1);
    return texelFetch(uSource, i, 0).rgb;
}

void main() {
    vec2 base = floor(gl_FragCoord.xy) * uStep + vec2(0.0, uOriginY);
    int n = int(clamp(ceil(uStep), 1.0, 8.0));
    // деталь тоньше логического пикселя: фон виден по обе стороны от неё
    float r = max(1.0, ceil(uStep * 0.6));

    vec3 sum = vec3(0.0), thin = vec3(0.0);
    float best = 0.0;
    for (int y = 0; y < n; ++y)
    for (int x = 0; x < n; ++x) {
        vec2 q = base + (vec2(x, y) + 0.5) * uStep / float(n);
        vec3 c = src(q);
        sum += c;
        for (int k = 0; k < 4; ++k) {
            vec2 d = k == 0 ? vec2(r, 0) : k == 1 ? vec2(0, r)
                   : k == 2 ? vec2(r, r) : vec2(r, -r);
            vec3 a = c - src(q - d), b = c - src(q + d);
            if (dot(a, b) <= 0.0) continue;          // это край, а не линия
            float strength = min(length(a), length(b));
            if (strength <= best || strength < uThreshold) continue;
            // фон вокруг должен быть ровным; в траве и листве он пёстрый.
            // Линия пересекает кольцо в двух местах, остальное кольцо = фон.
            vec3 ground = (src(q - d) + src(q + d)) * 0.5;
            float ring = max(3.0 * uStep, 2.0 * r);
            int clutter = 0;
            for (int j = 0; j < 16; ++j) {
                float ang = 6.2831853 * float(j) / 16.0;
                vec3 v = src(q + ring * vec2(cos(ang), sin(ang)));
                if (length(v - ground) > strength * CALM) ++clutter;
            }
            if (clutter > 3) continue;
            best = strength; thin = c;
        }
    }
    vec3 average = sum / float(n * n);
    // uStep <= 1: картинка не уменьшается, спасать нечего
    float keep = uStep > 1.0 && best > 0.0 ? 1.0 : 0.0;
    fragColor = vec4(mix(average, thin, keep), 1.0);
}
'''


def pan_offset(t, slack):
    return int(slack * (0.5 - 0.45 * math.cos(t * 0.08)))

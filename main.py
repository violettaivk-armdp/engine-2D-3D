# -*- coding: utf-8 -*-
"""TrueViolet Core + Bayer 4x4 | Pixel-perfect mobile fullscreen.

Честный 1:1 texel↔pixel, 100% площади экрана.
Android / Pydroid 3, Pygame + OpenGL ES 3.0.
Зависимость: pygame==2.6.1. PyOpenGL не используется.
Ядро находится в render/core/trueviolet_core.py.

Управление:
  ESC / Back  — выход
  SPACE       — пауза
  R           — сброс анимации
  TAB / тап   — переключить сцену
  C           — цветокор вкл/выкл (сравнение)
  тап сверху  — то же для телефона (верхние 15% экрана)
  V / тап снизу — кинескоп (CRT) вкл/выкл

Пост-пасс: универсальный цветокор -> Bayer 4x4 -> RGB555 -> кривая SNES.

Структура ресурсов: render/core/trueviolet_core.py, scenes/scene_landscape.py, color_grade.py, crt.py и resources/background/1000550891.png
"""

import ctypes
import ctypes.util
import sys
import pygame
from core import EngineRuntime, Phase
from core.platforms.host_api import HostConfig
from core.platforms.pygame_host import PygameApplicationHost
from core.platforms.frame_diagnostics import FrameDiagnostics
from core.systems.scene import Scene, SceneFactory, SceneManager
from resources.core import AssetId, AssetResolver, ResourceDefinition, ResourceManager
from render.resources import GpuResource
from render.core.trueviolet_core import CORE_GLSL
from render.core.shader_compiler import compile_shader as compile_shader_common, compile_program as compile_program_common
from scenes import scene_landscape
import color_grade
import crt

# --- Параметры пост-процесса (не размеры экрана) ---
BAYER_SIZE = 4
SNES_GRADE = True          # цветокор SNES: RGB555 + гамма-кривая
COLOR_LEVELS = 32 if SNES_GRADE else 6    # 32 уровня = 5 бит на канал
PIXEL_SIZE = 4.0          # 1.0 = честный pixel-perfect

# GLES constants
GL_FALSE = 0
GL_FLOAT = 0x1406
GL_TRIANGLE_STRIP = 0x0005
GL_ARRAY_BUFFER = 0x8892
GL_STATIC_DRAW = 0x88E4
GL_TEXTURE_2D = 0x0DE1
GL_TEXTURE0 = 0x84C0
GL_TEXTURE1 = 0x84C1
GL_RGB = 0x1907
GL_RGB8 = 0x8051
GL_UNSIGNED_BYTE = 0x1401
GL_TEXTURE_MIN_FILTER = 0x2801
GL_TEXTURE_MAG_FILTER = 0x2800
GL_TEXTURE_WRAP_S = 0x2802
GL_TEXTURE_WRAP_T = 0x2803
GL_NEAREST = 0x2600
GL_LINEAR = 0x2601
GL_CLAMP_TO_EDGE = 0x812F
GL_FRAMEBUFFER = 0x8D40
GL_COLOR_ATTACHMENT0 = 0x8CE0
GL_FRAMEBUFFER_COMPLETE = 0x8CD5
GL_COLOR_BUFFER_BIT = 0x00004000
GL_DEPTH_TEST = 0x0B71
GL_VERTEX_SHADER = 0x8B31
GL_FRAGMENT_SHADER = 0x8B30
GL_COMPILE_STATUS = 0x8B81
GL_LINK_STATUS = 0x8B82
GL_INFO_LOG_LENGTH = 0x8B84
GL_VERSION = 0x1F02
GL_RENDERER = 0x1F01
GL_VENDOR = 0x1F00
GL_UNPACK_ALIGNMENT = 0x0CF5


def load_gles():
    names = (
        "libGLESv3.so", "libGLESv2.so",
        ctypes.util.find_library("GLESv3"),
        ctypes.util.find_library("GLESv2"),
    )
    errors = []
    for name in names:
        if not name:
            continue
        try:
            return ctypes.CDLL(name)
        except OSError as exc:
            errors.append(f"{name}: {exc}")
    raise RuntimeError("Не найдена библиотека OpenGL ES:\n" + "\n".join(errors))


def init_gles():
    lib = load_gles()
    u, i, f, sz, ptr, cp = (ctypes.c_uint, ctypes.c_int, ctypes.c_float,
                            ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_char_p)

    def bind(name, restype, args):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = restype, args
        return fn

    api = {}
    api['get_string'] = bind('glGetString', cp, [u])
    api['viewport'] = bind('glViewport', None, [i, i, i, i])
    api['clear_color'] = bind('glClearColor', None, [f, f, f, f])
    api['clear'] = bind('glClear', None, [u])
    api['disable'] = bind('glDisable', None, [u])
    api['pixel_store'] = bind('glPixelStorei', None, [u, i])
    api['create_shader'] = bind('glCreateShader', u, [u])
    api['shader_source'] = bind('glShaderSource', None, [u, i, ctypes.POINTER(cp), ctypes.POINTER(i)])
    api['compile_shader'] = bind('glCompileShader', None, [u])
    api['get_shader_iv'] = bind('glGetShaderiv', None, [u, u, ctypes.POINTER(i)])
    api['get_shader_log'] = bind('glGetShaderInfoLog', None, [u, i, ctypes.POINTER(i), ptr])
    api['delete_shader'] = bind('glDeleteShader', None, [u])
    api['create_program'] = bind('glCreateProgram', u, [])
    api['attach_shader'] = bind('glAttachShader', None, [u, u])
    api['bind_attrib'] = bind('glBindAttribLocation', None, [u, u, cp])
    api['link_program'] = bind('glLinkProgram', None, [u])
    api['get_program_iv'] = bind('glGetProgramiv', None, [u, u, ctypes.POINTER(i)])
    api['get_program_log'] = bind('glGetProgramInfoLog', None, [u, i, ctypes.POINTER(i), ptr])
    api['delete_program'] = bind('glDeleteProgram', None, [u])
    api['use_program'] = bind('glUseProgram', None, [u])
    api['attrib_location'] = bind('glGetAttribLocation', i, [u, cp])
    api['uniform_location'] = bind('glGetUniformLocation', i, [u, cp])
    api['uniform_1i'] = bind('glUniform1i', None, [i, i])
    api['uniform_1f'] = bind('glUniform1f', None, [i, f])
    api['uniform_2f'] = bind('glUniform2f', None, [i, f, f])
    api['gen_buffers'] = bind('glGenBuffers', None, [i, ctypes.POINTER(u)])
    api['delete_buffers'] = bind('glDeleteBuffers', None, [i, ctypes.POINTER(u)])
    api['bind_buffer'] = bind('glBindBuffer', None, [u, u])
    api['buffer_data'] = bind('glBufferData', None, [u, sz, ptr, u])
    api['enable_attrib'] = bind('glEnableVertexAttribArray', None, [u])
    api['disable_attrib'] = bind('glDisableVertexAttribArray', None, [u])
    api['attrib_pointer'] = bind('glVertexAttribPointer', None, [u, i, u, u, i, ptr])
    api['draw_arrays'] = bind('glDrawArrays', None, [u, i, i])
    api['gen_textures'] = bind('glGenTextures', None, [i, ctypes.POINTER(u)])
    api['bind_texture'] = bind('glBindTexture', None, [u, u])
    api['tex_parameter'] = bind('glTexParameteri', None, [u, u, i])
    api['tex_image'] = bind('glTexImage2D', None, [u, i, i, i, i, i, u, u, ptr])
    api['active_texture'] = bind('glActiveTexture', None, [u])
    api['delete_textures'] = bind('glDeleteTextures', None, [i, ctypes.POINTER(u)])
    api['gen_fbos'] = bind('glGenFramebuffers', None, [i, ctypes.POINTER(u)])
    api['bind_fbo'] = bind('glBindFramebuffer', None, [u, u])
    api['attach_texture'] = bind('glFramebufferTexture2D', None, [u, u, u, u, i])
    api['check_fbo'] = bind('glCheckFramebufferStatus', u, [u])
    api['delete_fbos'] = bind('glDeleteFramebuffers', None, [i, ctypes.POINTER(u)])
    # GLES 3.0 invalidate (optional, graceful if missing)
    try:
        api['invalidate_framebuffer'] = bind('glInvalidateFramebuffer', None, [u, i, ctypes.POINTER(u)])
    except AttributeError:
        api['invalidate_framebuffer'] = None
    return api


def invalidate_fbo(api, framebuffer):
    inv = api.get('invalidate_framebuffer')
    if inv is None:
        return
    api['bind_fbo'](GL_FRAMEBUFFER, framebuffer)
    attachments = (ctypes.c_uint * 1)(GL_COLOR_ATTACHMENT0)
    inv(GL_FRAMEBUFFER, 1, attachments)


def gl_text(api, key):
    value = api['get_string'](key)
    return value.decode('utf-8', 'replace') if value else 'unknown'


def get_log(api, obj, is_program=False):
    length = ctypes.c_int()
    getter = api['get_program_iv'] if is_program else api['get_shader_iv']
    getter(obj, GL_INFO_LOG_LENGTH, ctypes.byref(length))
    if length.value <= 1:
        return 'No shader/program log.'
    buffer = ctypes.create_string_buffer(length.value)
    written = ctypes.c_int()
    logger = api['get_program_log'] if is_program else api['get_shader_log']
    logger(obj, length.value, ctypes.byref(written), buffer)
    return buffer.value.decode('utf-8', 'replace')


def _shader_compiler_api(api):
    def shader_source(shader, source):
        encoded = source.encode('utf-8')
        source_ptr = ctypes.c_char_p(encoded)
        api['shader_source'](shader, 1, ctypes.byref(source_ptr), None)

    def shader_status(shader):
        status = ctypes.c_int()
        api['get_shader_iv'](shader, GL_COMPILE_STATUS, ctypes.byref(status))
        return bool(status.value)

    def program_status(program):
        status = ctypes.c_int()
        api['get_program_iv'](program, GL_LINK_STATUS, ctypes.byref(status))
        return bool(status.value)

    return {
        'create_shader': api['create_shader'],
        'shader_source': shader_source,
        'compile_shader': api['compile_shader'],
        'shader_compiled': shader_status,
        'shader_log': lambda shader: get_log(api, shader),
        'delete_shader': api['delete_shader'],
        'create_program': api['create_program'],
        'attach_shader': api['attach_shader'],
        'bind_attribute': lambda program, index, name: api['bind_attrib'](
            program, index, name.encode('utf-8')),
        'link_program': api['link_program'],
        'program_linked': program_status,
        'program_log': lambda program: get_log(api, program, True),
        'delete_program': api['delete_program'],
    }


def compile_shader(api, source, kind):
    return compile_shader_common(_shader_compiler_api(api), source, kind)


def compile_program(api, vertex_source, fragment_source):
    return compile_program_common(
        _shader_compiler_api(api), vertex_source, fragment_source,
        GL_VERTEX_SHADER, GL_FRAGMENT_SHADER,
    )

VERTEX_SHADER_300 = '''#version 300 es
precision highp float;
in vec2 aPos;
uniform vec2 uResolution;
out vec2 vUV;
void main() {
    vUV.x = (aPos.x * 0.5 + 0.5) * uResolution.x;
    vUV.y = (1.0 - (aPos.y * 0.5 + 0.5)) * uResolution.y;
    gl_Position = vec4(aPos, 0.0, 1.0);
}
'''

CORE_GLSL_300 = CORE_GLSL.replace('#extension GL_OES_standard_derivatives : enable\n', '')

SCENE_FRAGMENT = '''#version 300 es
precision highp float;
''' + CORE_GLSL_300 + r'''
in vec2 vUV;
out vec4 fragColor;
uniform vec2 uResolution;
uniform float uTime;
uniform float uPixelSize;

vec3 palette(float t) {
    return grad4(t, vec3(0.08,0.12,0.20), vec3(0.12,0.72,0.68),
                    vec3(0.95,0.48,0.22), vec3(0.95,0.88,0.68));
}

void main() {
    vec2 p = vUV;
    vec2 center = uResolution * 0.5;

    // Масштаб сцены относительно меньшей стороны (чтобы на любом aspect выглядело одинаково)
    float minSide = min(uResolution.x, uResolution.y);
    float s = minSide / 600.0;   // 600 — эталон оригинальной высоты

    float bgT = radialEllipseT(p, center, uResolution * vec2(0.78,0.92));
    vec3 color = palette(bgT * 0.82);
    color *= 0.58 + 0.42 * aaa(length((p-center)/(uResolution*0.72))-0.95, fwidth(bgT));

    float angle = uTime * 0.55;
    vec2 planet = center + vec2(cos(angle)*175.0*s, sin(angle*0.8)*42.0*s);
    planet = floor(planet / uPixelSize) * uPixelSize;
    float d = sdCircle(p, planet, 76.0*s);
    float mask = aaa(d, fwidth(d));
    vec3 planetColor = grad3(radialGradT(p,planet,76.0*s),
        vec3(1.0,0.86,0.55), vec3(0.96,0.39,0.22), vec3(0.35,0.10,0.22));
    color = mix(color, planetColor, mask);

    vec2 a = planet + rot(vec2(-105.0*s,0.0), -0.32);
    vec2 b = planet + rot(vec2(105.0*s,0.0), -0.32);
    float ring = sdCapsule(p,a,b,5.0*s);
    color = mix(color, vec3(0.30,0.92,0.83), aaaThin(ring,5.0*s,fwidth(ring),uPixelSize)*(1.0-mask*0.72));

    vec2 moon = center + vec2(-285.0*s,105.0*s) +
                vec2(cos(uTime*1.1),sin(uTime*1.1))*18.0*s;
    moon = floor(moon / uPixelSize) * uPixelSize;
    float md = sdCircle(p,moon,27.0*s);
    vec3 mc = mix(vec3(0.32,0.72,0.95),vec3(0.78,0.92,1.0),radialGradT(p,moon,27.0*s));
    color = mix(color,mc,aaa(md,fwidth(md)));

    vec2 stars = opRepeat(p-vec2(50.0*s,45.0*s),vec2(118.0*s,104.0*s));
    float sd = sdCircle(stars,vec2(0.0),1.6*s);
    float twinkle = 0.55+0.45*sin(uTime*2.4+p.x*0.025+p.y*0.018);
    color = mix(color,vec3(0.92,0.97,1.0),aaaThin(sd,1.6*s,fwidth(sd),uPixelSize*1.4143)*twinkle);

    float line = sdSegment(p,vec2(90.0*s,uResolution.y-72.0*s),
        vec2(uResolution.x-90.0*s,uResolution.y-72.0*s),1.2*s);
    color = mix(color,vec3(0.25,0.78,0.73),aaaThin(line,1.2*s,fwidth(line),uPixelSize)*0.8);

    fragColor = vec4(clamp(color,0.0,1.0),1.0);
}
'''

LANDSCAPE_FRAGMENT = '''#version 300 es
precision highp float;
''' + CORE_GLSL_300 + scene_landscape.FRAGMENT_BODY

LUT_FRAGMENT = '''#version 300 es
precision highp float;
precision highp int;
''' + color_grade.LUT_BODY

DOWNSCALE_FRAGMENT = '''#version 300 es
precision highp float;
precision highp sampler2D;
''' + scene_landscape.DOWNSCALE_BODY

POST_FRAGMENT = r'''#version 300 es
precision highp float;
in vec2 vUV;
out vec4 fragColor;
uniform sampler2D uScene;
uniform vec2 uResolution;
uniform float uMatrixSize;
uniform float uLevels;
uniform float uPixelSize;
uniform float uSnes;
uniform sampler2D uGrade;        // универсальный цветокор, LUT 1024x32
uniform float uUseGrade;

// LUT: 32 плитки 32x32; R и G интерполирует фильтр, B — вручную
vec3 applyGrade(vec3 c) {
    vec3 v = clamp(c, 0.0, 1.0) * 31.0;
    float b0 = floor(v.b);
    float b1 = min(b0 + 1.0, 31.0);
    vec2 uv = vec2((v.r + 0.5) / 1024.0, (v.g + 0.5) / 32.0);
    vec3 lo = texture(uGrade, uv + vec2(b0 / 32.0, 0.0)).rgb;
    vec3 hi = texture(uGrade, uv + vec2(b1 / 32.0, 0.0)).rgb;
    return mix(lo, hi, v.b - b0);
}

// 5-битный канал -> яркость: гамма-кривая SNES из bsnes/higan
// (таблица Overload) в виде формулы, без LUT и лишних выборок
vec3 snesRamp(vec3 c) {
    vec3 i = floor(clamp(c, 0.0, 1.0) * 31.0 + 0.5);
    vec3 low = i * (i + 1.0) * 0.5;      // 0..15: тени темнее и сочнее
    vec3 high = i * 8.0 + 8.0;           // 16..31: линейно
    return min(mix(low, high, step(16.0, i)), 255.0) / 255.0;
}

// Ранг Bayer 4x4
float bayerRank(vec2 pixel) {
    float rank = 0.0;
    for (int i=0; i<=1; ++i) {
        float scale = exp2(float(i));
        float bx = mod(floor(pixel.x/scale),2.0);
        float by = mod(floor(pixel.y/scale),2.0);
        float q = (bx<0.5) ? ((by<0.5)?0.0:3.0) : ((by<0.5)?2.0:1.0);
        rank = rank*4.0+q;
    }
    return rank;
}

void main() {
    // Честный pixel-perfect sampling: один texel → один пиксель экрана
    vec2 pixel = floor(gl_FragCoord.xy / uPixelSize);
    // всегда центр texel'а: на границе NEAREST может дать неровный шаг сетки
    vec2 samplePixel = floor(pixel * uPixelSize + vec2(uPixelSize * 0.5)) + 0.5;
    vec2 uv = samplePixel / uResolution;

    vec3 sourceColor = texture(uScene, uv).rgb;
    if (uUseGrade > 0.5) sourceColor = applyGrade(sourceColor);

    float rank = bayerRank(mod(pixel, vec2(uMatrixSize)));
    float threshold = (rank + 0.5) / (uMatrixSize * uMatrixSize) - 0.5;
    vec3 scaled = sourceColor * (uLevels - 1.0) + threshold;
    vec3 result = floor(scaled + 0.5) / (uLevels - 1.0);

    if (uSnes > 0.5) result = snesRamp(result);

    fragColor = vec4(clamp(result, 0.0, 1.0), 1.0);
}
'''


class RenderTarget:
    def __init__(self, api, width, height):
        self.api, self.width, self.height = api, width, height
        self.texture = self.framebuffer = 0
        self.owner = None
        try:
            tex, fbo = ctypes.c_uint(), ctypes.c_uint()
            api['gen_textures'](1, ctypes.byref(tex))
            self.texture = tex.value
            if not self.texture:
                raise RuntimeError('glGenTextures returned 0')
            api['gen_fbos'](1, ctypes.byref(fbo))
            self.framebuffer = fbo.value
            if not self.framebuffer:
                raise RuntimeError('glGenFramebuffers returned 0')
            api['bind_texture'](GL_TEXTURE_2D, self.texture)
            for pname, value in ((GL_TEXTURE_MIN_FILTER, GL_NEAREST),
                                 (GL_TEXTURE_MAG_FILTER, GL_NEAREST),
                                 (GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE),
                                 (GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)):
                api['tex_parameter'](GL_TEXTURE_2D, pname, value)
            api['tex_image'](GL_TEXTURE_2D, 0, GL_RGB8, width, height, 0, GL_RGB, GL_UNSIGNED_BYTE, None)
            api['bind_fbo'](GL_FRAMEBUFFER, self.framebuffer)
            api['attach_texture'](GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, self.texture, 0)
            status = api['check_fbo'](GL_FRAMEBUFFER)
            if status != GL_FRAMEBUFFER_COMPLETE:
                raise RuntimeError(f'Framebuffer incomplete: 0x{status:04X}')
            self.owner = GpuResource('render-target', self._release_gpu)
            api['bind_fbo'](GL_FRAMEBUFFER, 0)
            api['bind_texture'](GL_TEXTURE_2D, 0)
        except BaseException:
            self._release_gpu()
            raise

    @property
    def resource_id(self):
        return self.owner.gpu_resource_id

    def _release_gpu(self):
        errors = []
        for key, attr in (('delete_fbos', 'framebuffer'), ('delete_textures', 'texture')):
            handle = getattr(self, attr)
            if handle:
                try:
                    value = ctypes.c_uint(handle)
                    self.api[key](1, ctypes.byref(value))
                    setattr(self, attr, 0)
                except BaseException as exc:
                    errors.append(exc)
        if errors:
            raise ExceptionGroup('RenderTarget cleanup failed', errors)

    def bind(self):
        if self.owner is None or not self.owner.is_valid:
            raise RuntimeError('RenderTarget belongs to an unavailable GL context')
        self.api['bind_fbo'](GL_FRAMEBUFFER, self.framebuffer)
        self.api['viewport'](0, 0, self.width, self.height)

    def invalidate_color(self):
        invalidate_fbo(self.api, self.framebuffer)

    def release(self):
        if self.owner is not None:
            self.owner.dispose()


class FullscreenQuad:
    def __init__(self, api):
        self.api = api
        self.buffer = 0
        self.owner = None
        try:
            buffer = ctypes.c_uint()
            api['gen_buffers'](1, ctypes.byref(buffer))
            self.buffer = buffer.value
            if not self.buffer:
                raise RuntimeError('glGenBuffers returned 0')
            vertices = (ctypes.c_float * 8)(-1, -1, 1, -1, -1, 1, 1, 1)
            api['bind_buffer'](GL_ARRAY_BUFFER, self.buffer)
            api['buffer_data'](GL_ARRAY_BUFFER, ctypes.sizeof(vertices),
                               ctypes.cast(vertices, ctypes.c_void_p), GL_STATIC_DRAW)
            self.owner = GpuResource('fullscreen-quad', self._release_gpu)
        except BaseException:
            self._release_gpu()
            raise

    def _release_gpu(self):
        if self.buffer:
            value = ctypes.c_uint(self.buffer)
            self.api['delete_buffers'](1, ctypes.byref(value))
            self.buffer = 0

    def draw(self, program):
        if self.owner is None or not self.owner.is_valid:
            raise RuntimeError('FullscreenQuad belongs to an unavailable GL context')
        api = self.api
        loc = api['attrib_location'](program, b'aPos')
        if loc < 0:
            raise RuntimeError('Shader attribute aPos not found')
        api['bind_buffer'](GL_ARRAY_BUFFER, self.buffer)
        api['enable_attrib'](loc)
        try:
            api['attrib_pointer'](loc, 2, GL_FLOAT, GL_FALSE, 0, ctypes.c_void_p(0))
            api['draw_arrays'](GL_TRIANGLE_STRIP, 0, 4)
        finally:
            api['disable_attrib'](loc)

    def release(self):
        if self.owner is not None:
            self.owner.dispose()


def set_uniforms(api, program, values):
    api['use_program'](program)
    for name, value in values.items():
        loc = api['uniform_location'](program, name.encode('ascii'))
        if loc < 0:
            continue
        if isinstance(value, tuple):
            api['uniform_2f'](loc, float(value[0]), float(value[1]))
        elif isinstance(value, int):
            api['uniform_1i'](loc, value)
        else:
            api['uniform_1f'](loc, float(value))


def create_resources(api, w, h):
    """Создаёт / пересоздаёт FBO и uniforms под текущий размер экрана."""
    target = RenderTarget(api, w, h)
    scene_uniforms = {
        'uResolution': (float(w), float(h)),
        'uTime': 0.0,
        'uPixelSize': PIXEL_SIZE
    }
    post_uniforms = {
        'uResolution': (float(w), float(h)),
        'uMatrixSize': float(BAYER_SIZE),
        'uLevels': float(COLOR_LEVELS),
        'uPixelSize': PIXEL_SIZE,
        'uScene': 0,
        'uSnes': 1.0 if SNES_GRADE else 0.0,
        'uGrade': 1,
        'uUseGrade': 0.0
    }
    return target, scene_uniforms, post_uniforms


def bake_grade_lut(api, quad, program):
    """Один раз при запуске: запекает цветокор в текстуру 1024x32."""
    lut = RenderTarget(api, 1024, 32)
    lut.bind()
    set_uniforms(api, program, {'uStrength': float(color_grade.STRENGTH)})
    quad.draw(program)
    api['bind_texture'](GL_TEXTURE_2D, lut.texture)
    for pname in (GL_TEXTURE_MIN_FILTER, GL_TEXTURE_MAG_FILTER):
        api['tex_parameter'](GL_TEXTURE_2D, pname, GL_LINEAR)
    api['bind_texture'](GL_TEXTURE_2D, 0)
    api['bind_fbo'](GL_FRAMEBUFFER, 0)
    return lut


class CrtPass:
    """Пост-кадр -> FBO -> ореол (1/16, кэш) -> экран с эффектами кинескопа.
    Glow генерируется при use_crt каждый кадр (anti-shimmer); GLOW_EVERY оставлен для тюнинга.
    """
    GLOW_EVERY = 1  # каждый кадр — anti-shimmer (glow 1/16, дёшево)

    def __init__(self, api, w, h, glow_program=None, screen_program=None):
        self.api, self.size = api, (w, h)
        self.frame = self.halo = None
        self.glow_program = self.screen_program = 0
        self._own_glow = glow_program is None
        self._own_screen = screen_program is None
        cell = PIXEL_SIZE * 4
        gw, gh = -int(-w // cell), -int(-h // cell)
        self.span = (gw * cell, gh * cell)
        try:
            self.frame = RenderTarget(api, w, h)
            self.halo = RenderTarget(api, gw, gh)
            api['bind_texture'](GL_TEXTURE_2D, self.halo.texture)
            for pname in (GL_TEXTURE_MIN_FILTER, GL_TEXTURE_MAG_FILTER):
                api['tex_parameter'](GL_TEXTURE_2D, pname, GL_LINEAR)
            api['bind_texture'](GL_TEXTURE_2D, 0)
            self.glow_program = glow_program or compile_program(api, VERTEX_SHADER_300, crt.GLOW)
            self.screen_program = screen_program or compile_program(api, VERTEX_SHADER_300, crt.SCREEN)
            self._glow_age = 999
            self._frame_counter = 0
        except BaseException:
            self.release()
            raise


    def present(self, quad, framebuffer=0, force_glow=False):
        api, (w, h) = self.api, self.size
        common = {'uFrame': 0, 'uResolution': (float(w), float(h)),
                  'uPixelSize': PIXEL_SIZE}
        self._frame_counter += 1
        need_glow = force_glow or (self._glow_age >= self.GLOW_EVERY)
        if need_glow:
            self.halo.bind()
            api['active_texture'](GL_TEXTURE0)
            api['bind_texture'](GL_TEXTURE_2D, self.frame.texture)
            set_uniforms(api, self.glow_program, common)
            quad.draw(self.glow_program)
            self._glow_age = 0
        else:
            self._glow_age += 1

        api['bind_fbo'](GL_FRAMEBUFFER, framebuffer)
        api['viewport'](0, 0, w, h)
        api['active_texture'](GL_TEXTURE1)
        api['bind_texture'](GL_TEXTURE_2D, self.halo.texture)
        api['active_texture'](GL_TEXTURE0)
        api['bind_texture'](GL_TEXTURE_2D, self.frame.texture)
        set_uniforms(api, self.screen_program,
                     dict(common, uGlow=1, uGlowSpan=(float(self.span[0]), float(self.span[1]))))
        quad.draw(self.screen_program)

        # Invalidate only after sampling; cached halo must survive when glow is reused.
        self.frame.invalidate_color()
        if self.GLOW_EVERY == 1:
            self.halo.invalidate_color()

        api['bind_fbo'](GL_FRAMEBUFFER, framebuffer)
        api['viewport'](0, 0, w, h)

    def release(self, delete_programs=True):
        errors = []
        for target in (self.halo, self.frame):
            if target is not None:
                try:
                    target.release()
                except BaseException as exc:
                    errors.append(exc)
        if delete_programs:
            for owned, program in ((self._own_screen, self.screen_program),
                                   (self._own_glow, self.glow_program)):
                if owned and program:
                    try:
                        self.api['delete_program'](program)
                    except BaseException as exc:
                        errors.append(exc)
        if errors:
            raise ExceptionGroup('CRT resource cleanup failed', errors)


class Background:
    """Фон в логическом разрешении; тонкие линии сохраняются."""
    def __init__(self, api, quad, w, h, downscale_program=None):
        self.api = api
        self.target = None
        self.source = 0
        program = downscale_program or 0
        owns_program = downscale_program is None
        (sw, sh, data, tw, th, step, origin_y,
         self.slack) = scene_landscape.load_source(w, h, PIXEL_SIZE)
        try:
            source = ctypes.c_uint()
            api['gen_textures'](1, ctypes.byref(source))
            self.source = source.value
            if not self.source:
                raise RuntimeError('glGenTextures returned 0 for background source')
            api['active_texture'](GL_TEXTURE0)
            api['bind_texture'](GL_TEXTURE_2D, self.source)
            for pname in (GL_TEXTURE_MIN_FILTER, GL_TEXTURE_MAG_FILTER):
                api['tex_parameter'](GL_TEXTURE_2D, pname, GL_NEAREST)
            api['tex_image'](GL_TEXTURE_2D, 0, GL_RGB8, sw, sh, 0,
                             GL_RGB, GL_UNSIGNED_BYTE, data)
            self.target = RenderTarget(api, tw, th)
            self.texture = self.target.texture
            if owns_program:
                program = compile_program(api, VERTEX_SHADER_300, DOWNSCALE_FRAGMENT)
            self.target.bind()
            api['bind_texture'](GL_TEXTURE_2D, self.source)
            set_uniforms(api, program, {
                'uSource': 0, 'uStep': step, 'uOriginY': origin_y,
                'uThreshold': scene_landscape.THIN_CONTRAST})
            quad.draw(program)
        except BaseException:
            if self.target is not None:
                self.target.release()
            raise
        finally:
            if owns_program and program:
                api['delete_program'](program)
            if self.source:
                source_id = ctypes.c_uint(self.source)
                api['delete_textures'](1, ctypes.byref(source_id))
                self.source = 0
            api['bind_fbo'](GL_FRAMEBUFFER, 0)
            api['bind_texture'](GL_TEXTURE_2D, 0)

    def release(self):
        if self.target is not None:
            self.target.release()




class _ManagedValue:
    def __init__(self, value, release=None):
        self.value = value
        self._release = release or getattr(value, 'release', None)

    def unload(self):
        if self._release is not None:
            self._release()
            self._release = None


class _FactoryLoader:
    resource_type = 'runtime-factory'

    def load(self, source, metadata=None):
        factory = (metadata or {}).get('factory')
        if not callable(factory):
            raise TypeError('Runtime resource definition requires a factory')
        value = factory()
        return value if isinstance(value, _ManagedValue) else _ManagedValue(value)


def _managed_program(api, vertex_source, fragment_source):
    program = compile_program(api, vertex_source, fragment_source)
    return _ManagedValue(program, lambda: api['delete_program'](program))


def create_resource_manager(api, width, height):
    manager = ResourceManager(AssetResolver(scene_landscape.PROJECT_ROOT))
    manager.loaders.register(_FactoryLoader())

    def define(name, factory, dependencies=()):
        asset_id = AssetId('demo', name)
        manager.register(ResourceDefinition(
            asset_id, f'runtime/{name}', 'runtime-factory',
            metadata={'factory': factory}, dependencies=tuple(dependencies)))
        return asset_id

    quad_id = define('fullscreen-quad', lambda: FullscreenQuad(api))
    landscape_id = define('shader-landscape', lambda: _managed_program(api, VERTEX_SHADER_300, LANDSCAPE_FRAGMENT))
    planet_id = define('shader-planet', lambda: _managed_program(api, VERTEX_SHADER_300, SCENE_FRAGMENT))
    post_id = define('shader-post', lambda: _managed_program(api, VERTEX_SHADER_300, POST_FRAGMENT))
    glow_id = define('shader-crt-glow', lambda: _managed_program(api, VERTEX_SHADER_300, crt.GLOW))
    crt_screen_id = define('shader-crt-screen', lambda: _managed_program(api, VERTEX_SHADER_300, crt.SCREEN))
    lut_id = define('shader-grade-lut', lambda: _managed_program(api, VERTEX_SHADER_300, LUT_FRAGMENT))
    downscale_id = define('shader-background-downscale', lambda: _managed_program(api, VERTEX_SHADER_300, DOWNSCALE_FRAGMENT))
    target_id = define('scene-target', lambda: RenderTarget(api, width, height))
    background_id = define('landscape-background', lambda: Background(api, manager.get(quad_id).value, width, height, manager.get(downscale_id).value), (quad_id, downscale_id))
    grade_id = define('grade-lut', lambda: bake_grade_lut(api, manager.get(quad_id).value, manager.get(lut_id).value), (quad_id, lut_id))
    crt_id = define('crt-pipeline', lambda: CrtPass(api, width, height, glow_program=manager.get(glow_id).value, screen_program=manager.get(crt_screen_id).value), (glow_id, crt_screen_id))

    handles = {}
    try:
        for asset_id in (quad_id, landscape_id, planet_id, post_id, glow_id, crt_screen_id, lut_id, downscale_id,
                         target_id, background_id, grade_id, crt_id):
            handles[asset_id] = manager.load(asset_id)
    except BaseException:
        manager.close()
        raise
    return manager, handles, {
        'quad': quad_id, 'landscape': landscape_id, 'planet': planet_id,
        'post': post_id, 'target': target_id, 'background': background_id,
        'grade': grade_id, 'crt': crt_id,
    }


def draw_scene(api, quad, scene, programs, uniforms, background, t):
    """Рисует выбранную сцену (0 — фото-фон, 1 — планета) в текущий FBO."""
    uniforms['uTime'] = t
    if scene == 0:
        api['active_texture'](GL_TEXTURE0)
        api['bind_texture'](GL_TEXTURE_2D, background.texture)
        uniforms['uBackground'] = 0
        uniforms['uPan'] = scene_landscape.pan_offset(t, background.slack)
    set_uniforms(api, programs[scene], uniforms)
    quad.draw(programs[scene])


def main():
    host = PygameApplicationHost(
        HostConfig(
            title='TrueViolet Core | Pixel-perfect mobile',
            width=960,
            height=640,
            design_width=960,
            design_height=640,
            fullscreen=True,
            gl_major=3,
            gl_minor=0,
            gl_profile='es',
        ),
        gl_loader=init_gles,
    )
    bundle = {}
    scene_factory = SceneFactory()
    scene_factory.register("landscape", lambda payload: Scene(0, name="landscape"))
    scene_factory.register("planet", lambda payload: Scene(1, name="planet"))
    scene_manager = SceneManager(scene_factory)
    scene_manager.set_initial(Scene(0, name="landscape"))

    def create_resources(active_host):
        api = active_host.gl()
        w, h = active_host.display().physical_size
        api['disable'](GL_DEPTH_TEST)
        api['pixel_store'](GL_UNPACK_ALIGNMENT, 1)
        manager, handles, ids = create_resource_manager(api, w, h)
        bundle.update(handles=handles, ids=ids)
        return manager

    def create_runtime(active_host, resources):
        api = active_host.gl()
        version = gl_text(api, GL_VERSION)
        diagnostics = FrameDiagnostics(
            active_host.profile, api,
            gl_info={
                'vendor': gl_text(api, GL_VENDOR),
                'renderer': gl_text(api, GL_RENDERER),
                'version': version,
            },
        )
        bundle['gl_version'] = version
        return EngineRuntime(scene_manager=scene_manager, diagnostics=diagnostics)

    class DemoGraphicsLifecycle:
        def __init__(self):
            self.application = None

        def on_graphics_context_lost(self, context):
            bundle.pop('graphics', None)

        def on_graphics_context_restored(self, context):
            handles, ids = bundle['handles'], bundle['ids']
            get = lambda key: handles[ids[key]].value.value
            bundle['graphics'] = {
                'programs': (get('landscape'), get('planet')),
                'post_program': get('post'), 'quad': get('quad'),
                'target': get('target'), 'background': get('background'),
                'grade': get('grade'), 'tube': get('crt'),
            }
            graphics = bundle['graphics']
            graphics['crt_glow_program'] = graphics['tube'].glow_program
            graphics['crt_screen_program'] = graphics['tube'].screen_program
            if 'scene_uniforms' in bundle:
                size = context.display.physical_size
                bundle['scene_uniforms']['uResolution'] = tuple(map(float, size))
                bundle['post_uniforms']['uResolution'] = tuple(map(float, size))

        def on_display_changed(self, context):
            graphics, handles, ids = bundle['graphics'], bundle['handles'], bundle['ids']
            manager, api = self.application.resources, context.api
            width, height = context.display.physical_size
            for key in ('crt', 'background', 'target'):
                handles[ids[key]].release()
            factories = {
                'target': lambda: RenderTarget(api, width, height),
                'background': lambda: Background(api, graphics['quad'], width, height),
                'crt': lambda: CrtPass(api, width, height, glow_program=graphics['crt_glow_program'], screen_program=graphics['crt_screen_program']),
            }
            for key, factory in factories.items():
                asset_id = ids[key]
                definition = manager.registry.get(asset_id)
                manager.register(ResourceDefinition(asset_id, definition.source, definition.resource_type, metadata={'factory': factory}, dependencies=definition.dependencies), replace=True)
                handles[asset_id] = manager.load(asset_id)
            graphics['target'] = handles[ids['target']].value.value
            graphics['background'] = handles[ids['background']].value.value
            graphics['tube'] = handles[ids['crt']].value.value
            bundle['scene_uniforms']['uResolution'] = (float(width), float(height))
            bundle['post_uniforms']['uResolution'] = (float(width), float(height))

    graphics_lifecycle = DemoGraphicsLifecycle()
    application = EngineApplication(
        host,
        resource_manager_factory=create_resources,
        runtime_factory=create_runtime,
    )
    graphics_lifecycle.application = application
    application.register_graphics_participant(graphics_lifecycle)
    try:
        application.start()
        runtime = application.runtime
        resource_manager = application.resources
        resource_handles = bundle['handles']
        resource_ids = bundle['ids']
        w, h = host.display().physical_size
        api = host.gl()
        version = bundle['gl_version']
        print(f'Screen: {w}×{h} (native, 100% area)')
        print('GL_VERSION:', version)
        print('GL_RENDERER:', gl_text(api, GL_RENDERER))
        print('GL_VENDOR:', gl_text(api, GL_VENDOR))
        if 'OpenGL ES 3' not in version:
            raise RuntimeError(f'Нужен GLES 3.0, получен контекст: {version}')

        get_resource = lambda key: resource_handles[resource_ids[key]].value.value
        programs = (get_resource('landscape'), get_resource('planet'))
        post_program = get_resource('post')
        quad = get_resource('quad')
        target = get_resource('target')
        background = get_resource('background')
        grade = get_resource('grade')
        scene_uniforms = {'uResolution': (float(w), float(h)), 'uTime': 0.0, 'uPixelSize': PIXEL_SIZE}
        post_uniforms = {
            'uResolution': (float(w), float(h)), 'uMatrixSize': float(BAYER_SIZE),
            'uLevels': float(COLOR_LEVELS), 'uPixelSize': PIXEL_SIZE,
            'uScene': 0, 'uSnes': 1.0 if SNES_GRADE else 0.0,
            'uGrade': 1, 'uUseGrade': 0.0,
        }
        use_grade = SNES_GRADE
        tube = get_resource('crt')
        crt_glow_prog = tube.glow_program
        crt_screen_prog = tube.screen_program
        use_crt = True
        print('Color grade: universal LUT, strength =', color_grade.STRENGTH)

        clock = pygame.time.Clock()
        elapsed = 0.0
        paused = False
        running = True
        last_time = runtime.clock.now()

        def stop_application(_event):
            nonlocal running
            running = False

        def advance_animation(dt):
            nonlocal elapsed
            if not paused:
                elapsed += dt

        def toggle_pause(_event):
            nonlocal paused
            paused = not paused

        def reset_animation(_event):
            nonlocal elapsed
            elapsed = 0.0

        def toggle_scene(_event):
            active = scene_manager.active_scene
            target = "planet" if active is not None and active.world == 0 else "landscape"
            scene_manager.request_transition(target)

        def toggle_grade(_event):
            nonlocal use_grade
            use_grade = not use_grade

        def toggle_crt(_event):
            nonlocal use_crt
            use_crt = not use_crt
            if use_crt:
                tube._glow_age = 999

        runtime.scheduler.schedule(advance_animation, Phase.UPDATE, name='scene-time')
        runtime.subscribe('app.quit', stop_application)
        runtime.subscribe('app.pause.toggle', toggle_pause)
        runtime.subscribe('app.animation.reset', reset_animation)
        runtime.subscribe('app.scene.toggle', toggle_scene)
        runtime.subscribe('app.grade.toggle', toggle_grade)
        runtime.subscribe('app.crt.toggle', toggle_crt)

        print(f'Post FX: Bayer {BAYER_SIZE}×{BAYER_SIZE}, {COLOR_LEVELS} levels, pixel={PIXEL_SIZE:g} (1:1)')
        print('Pixel-perfect: FBO = screen, GL_NEAREST, no stretch')
        print('CRT opt: mediump, 2-tap, glow every', CrtPass.GLOW_EVERY, 'frame(s); anti-shimmer pack on')

        while running:
            clock.tick(60)
            now = runtime.clock.now()
            dt = min(max(now - last_time, 0.0), 0.05)
            last_time = now

            frame_input = application.poll()
            if frame_input.graphics_suspend and resource_manager is not None:
                application.suspend_resources()
                resource_manager = None
                resource_handles.clear()

            if frame_input.suspended:
                continue

            if frame_input.graphics_restore:
                api = host.gl()
                api['disable'](GL_DEPTH_TEST)
                api['pixel_store'](GL_UNPACK_ALIGNMENT, 1)
                w, h = frame_input.display.physical_size
                resource_manager = application.recreate_resources()
                resource_handles = bundle['handles']
                resource_ids = bundle['ids']
                programs = (resource_handles[resource_ids['landscape']].value.value,
                            resource_handles[resource_ids['planet']].value.value)
                post_program = resource_handles[resource_ids['post']].value.value
                crt_glow_prog = resource_handles[resource_ids['crt']].value.value.glow_program
                crt_screen_prog = resource_handles[resource_ids['crt']].value.value.screen_program
                quad = resource_handles[resource_ids['quad']].value.value
                target = resource_handles[resource_ids['target']].value.value
                background = resource_handles[resource_ids['background']].value.value
                grade = resource_handles[resource_ids['grade']].value.value
                tube = resource_handles[resource_ids['crt']].value.value
                scene_uniforms['uResolution'] = (float(w), float(h))
                post_uniforms['uResolution'] = (float(w), float(h))

            if frame_input.quit_requested:
                runtime.post('app.quit')
            actions = {
                'escape': 'app.quit',
                'space': 'app.pause.toggle',
                'r': 'app.animation.reset',
                'v': 'app.crt.toggle',
                'c': 'app.grade.toggle',
                'tab': 'app.scene.toggle',
            }
            for key in frame_input.key_pulses:
                action = actions.get(key)
                if action:
                    runtime.post(action)

            for pointer in frame_input.pointers:
                if pointer.phase != 'down':
                    continue
                logical_height = frame_input.display.logical_height
                if pointer.y < logical_height * 0.15:
                    runtime.post('app.grade.toggle')
                elif pointer.y > logical_height * 0.85:
                    runtime.post('app.crt.toggle')
                else:
                    runtime.post('app.scene.toggle')

            if frame_input.resized and not frame_input.graphics_restore:
                w, h = frame_input.display.physical_size
                if w > 0 and h > 0:
                    for key in ('crt', 'background', 'target'):
                        resource_handles[resource_ids[key]].release()
                    for key, factory in (
                        ('target', lambda: RenderTarget(api, w, h)),
                        ('background', lambda: Background(api, quad, w, h)),
                        ('crt', lambda: CrtPass(api, w, h, glow_program=crt_glow_prog, screen_program=crt_screen_prog)),
                    ):
                        asset_id = resource_ids[key]
                        definition = resource_manager.registry.get(asset_id)
                        resource_manager.register(ResourceDefinition(
                            asset_id, definition.source, definition.resource_type,
                            metadata={'factory': factory}, dependencies=definition.dependencies), replace=True)
                        resource_handles[asset_id] = resource_manager.load(asset_id)
                    target = get_resource('target')
                    background = get_resource('background')
                    tube = get_resource('crt')
                    scene_uniforms['uResolution'] = (float(w), float(h))
                    post_uniforms['uResolution'] = (float(w), float(h))
                    print(f'Resized → {w}×{h}')

            application.advance(dt)
            if not running:
                break
            application.render(dt)

            target.bind()
            api['clear_color'](0.025, 0.035, 0.055, 1.0)
            api['clear'](GL_COLOR_BUFFER_BIT)
            scene = scene_manager.active_scene.world
            draw_scene(api, quad, scene, programs, scene_uniforms, background, elapsed)

            if use_crt:
                tube.frame.bind()
            else:
                api['bind_fbo'](GL_FRAMEBUFFER, 0)
                api['viewport'](0, 0, w, h)
            api['clear_color'](0.0, 0.0, 0.0, 1.0)
            api['clear'](GL_COLOR_BUFFER_BIT)
            api['active_texture'](GL_TEXTURE1)
            api['bind_texture'](GL_TEXTURE_2D, grade.texture)
            api['active_texture'](GL_TEXTURE0)
            api['bind_texture'](GL_TEXTURE_2D, target.texture)
            post_uniforms['uUseGrade'] = 1.0 if use_grade else 0.0
            set_uniforms(api, post_program, post_uniforms)
            quad.draw(post_program)
            api['bind_fbo'](GL_FRAMEBUFFER, target.framebuffer)
            invalidate_fbo(api, target.framebuffer)

            if use_crt:
                tube.present(quad)

            application.present()
            application.late(dt)

    finally:
        try:
            application.close()
        except BaseException as cleanup_error:
            print(f'Application cleanup error: {cleanup_error!r}', file=sys.stderr)

if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'Application error: {exc}', file=sys.stderr)
        raise

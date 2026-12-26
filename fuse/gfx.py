"""Рендер: инстансированные квады + экранные эффекты. Один GLSL для ES 3.0 и 4.6."""
import array
import ctypes
from collections import OrderedDict

import pygame
from OpenGL import GL

VERT = """
layout(location=0) in vec2 a_corner;
layout(location=1) in vec4 a_rect;
layout(location=2) in vec4 a_color;
layout(location=3) in vec4 a_uv;
layout(location=4) in vec2 a_misc;
uniform vec2 u_world; uniform vec2 u_origin;
out vec4 v_color; out vec2 v_uv; out vec2 v_local; flat out float v_mode;
void main() {
    float s = sin(a_misc.y), c = cos(a_misc.y);
    vec2 p = a_corner * a_rect.zw;
    p = vec2(p.x*c - p.y*s, p.x*s + p.y*c) + a_rect.xy - u_origin;
    v_color = a_color; v_mode = a_misc.x; v_local = a_corner;
    v_uv = a_uv.xy + (a_corner + 0.5) * a_uv.zw;
    gl_Position = vec4(p.x/u_world.x*2.0 - 1.0, 1.0 - p.y/u_world.y*2.0, 0.0, 1.0);
}
"""
FRAG = """
in vec4 v_color; in vec2 v_uv; in vec2 v_local; flat in float v_mode;
uniform sampler2D u_tex;
out vec4 o_color;
void main() {
    vec4 c = v_color;
    if (v_mode > 1.5) c *= texture(u_tex, v_uv);
    else if (v_mode > 0.5) {
        float d = length(v_local) * 2.0;
        c.a *= 1.0 - smoothstep(1.0 - fwidth(d), 1.0, d);
    }
    o_color = c;
}
"""
FX_VERT = """
out vec2 v_uv;
void main() {
    vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
    v_uv = p;
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
"""
FX_HEAD = """
in vec2 v_uv; uniform sampler2D u_tex; uniform float u_strength; uniform float u_time;
out vec4 o_color;
"""
# Эффект = одна функция на GLSL; список в редакторе строится из ключей этого словаря
EFFECTS = {
    "none": "vec3 fx(vec2 uv){ return texture(u_tex, uv).rgb; }",
    "grayscale": "vec3 fx(vec2 uv){ vec3 c = texture(u_tex, uv).rgb;"
                 " return mix(c, vec3(dot(c, vec3(0.299,0.587,0.114))), u_strength); }",
    "crt": "vec3 fx(vec2 uv){ vec3 c = texture(u_tex, uv).rgb;"
           " float line = 0.5 + 0.5*sin(uv.y*900.0 + u_time*8.0);"
           " float v = 1.0 - dot(uv-0.5, uv-0.5);"
           " return c * mix(1.0, (0.75 + 0.25*line) * v, u_strength); }",
}


def _text_value(value):
    """Renderer accepts arbitrary UI values without leaking them into pygame.font."""
    if value is None:
        return ""
    return value if isinstance(value, (str, bytes)) else str(value)


def shader_header(profile):
    kind, major, minor = profile
    if kind == "es":
        return "#version 300 es\nprecision highp float;\n"
    return f"#version {major}{minor}0 core\n"


def _program(header, vert, frag):
    program = GL.glCreateProgram()
    for stage, src in ((GL.GL_VERTEX_SHADER, vert), (GL.GL_FRAGMENT_SHADER, frag)):
        shader = GL.glCreateShader(stage)
        GL.glShaderSource(shader, header + src)
        GL.glCompileShader(shader)
        if not GL.glGetShaderiv(shader, GL.GL_COMPILE_STATUS):
            raise RuntimeError(GL.glGetShaderInfoLog(shader))
        GL.glAttachShader(program, shader)
        GL.glDeleteShader(shader)
    GL.glLinkProgram(program)
    if not GL.glGetProgramiv(program, GL.GL_LINK_STATUS):
        raise RuntimeError(GL.glGetProgramInfoLog(program))
    return program


def _texture(w, h, data):
    tex = GL.glGenTextures(1)
    GL.glBindTexture(GL.GL_TEXTURE_2D, tex)
    for name, value in ((GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR),
                        (GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR),
                        (GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE),
                        (GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)):
        GL.glTexParameteri(GL.GL_TEXTURE_2D, name, value)
    GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA8, w, h, 0,
                    GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, data)
    return tex


def _rgba(surface):
    to_bytes = getattr(pygame.image, "tobytes", None) or pygame.image.tostring
    return to_bytes(surface, "RGBA")


class Renderer:
    TEXT_CACHE = 512

    def __init__(self, profile):
        self.header = shader_header(profile)
        self.program = _program(self.header, VERT, FRAG)
        self.u_world = GL.glGetUniformLocation(self.program, "u_world")
        self.u_origin = GL.glGetUniformLocation(self.program, "u_origin")
        self.effects = {}
        self.vao = GL.glGenVertexArrays(1)
        self.empty_vao = GL.glGenVertexArrays(1)
        GL.glBindVertexArray(self.vao)
        corners = array.array("f", [-.5, -.5, .5, -.5, -.5, .5, .5, .5]).tobytes()
        quad = GL.glGenBuffers(1)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, quad)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, len(corners), corners, GL.GL_STATIC_DRAW)
        GL.glVertexAttribPointer(0, 2, GL.GL_FLOAT, False, 8, ctypes.c_void_p(0))
        GL.glEnableVertexAttribArray(0)
        self.vbo = GL.glGenBuffers(1)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.vbo)
        offset = 0
        for location, size in ((1, 4), (2, 4), (3, 4), (4, 2)):
            GL.glVertexAttribPointer(location, size, GL.GL_FLOAT, False, 56, ctypes.c_void_p(offset))
            GL.glVertexAttribDivisor(location, 1)
            GL.glEnableVertexAttribArray(location)
            offset += size * 4
        self.batch, self.texture = array.array("f"), None
        self.texts, self.images, self.fonts = OrderedDict(), {}, {}
        self.target = None
        self.pixel = 1.0  # пикселей на логическую единицу текущего вида
        self.view_rect = (0, 0, 1, 1)
        self.frame_size = (1, 1)
        self.draw_calls = 0
        self._vector_seen = set()
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)

    def begin(self, width, height):
        self.frame_size, self.draw_calls = (width, height), 0
        self._vector_seen.clear()
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, 0)
        GL.glDisable(GL.GL_SCISSOR_TEST)
        GL.glViewport(0, 0, width, height)
        GL.glClearColor(0, 0, 0, 1)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)

    def view(self, rect, world, origin=(0, 0)):
        """origin задаёт координату мира в левом верхнем углу видимой области."""
        self.flush()
        x, y, w, h = rect
        bottom = self._height() - y - h
        GL.glViewport(x, bottom, w, h)
        GL.glEnable(GL.GL_SCISSOR_TEST)
        GL.glScissor(x, bottom, w, h)
        GL.glUseProgram(self.program)
        GL.glUniform2f(self.u_world, float(world[0]), float(world[1]))
        GL.glUniform2f(self.u_origin, float(origin[0]), float(origin[1]))
        self.view_rect = (x, y, w, h)
        self.pixel = w / world[0] if world[0] else 1.0

    def clip(self, rect=None):
        """Обрезка в пикселях окна; None возвращает границы текущего вида."""
        self.flush()
        x, y, w, h = rect or self.view_rect
        GL.glScissor(x, self._height() - y - h, max(w, 0), max(h, 0))

    def _height(self):
        return self.target[3] if self.target else self.frame_size[1]

    def quad(self, cx, cy, w, h, color, mode=0.0, angle=0.0, texture=None, uv=(0, 0, 1, 1)):
        if texture is not None and texture != self.texture:
            self.flush()
            self.texture = texture
        r, g, b = color[0] / 255, color[1] / 255, color[2] / 255
        a = color[3] / 255 if len(color) > 3 else 1.0
        self.batch.extend((cx, cy, w, h, r, g, b, a, *uv, mode, angle))

    def box(self, x, y, w, h, color):
        self.quad(x + w / 2, y + h / 2, w, h, color)

    def flush(self):
        if not self.batch:
            return
        GL.glUseProgram(self.program)
        GL.glBindVertexArray(self.vao)
        if self.texture is not None:
            GL.glBindTexture(GL.GL_TEXTURE_2D, self.texture)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.vbo)
        data = self.batch.tobytes()
        GL.glBufferData(GL.GL_ARRAY_BUFFER, len(data), data, GL.GL_STREAM_DRAW)
        GL.glDrawArraysInstanced(GL.GL_TRIANGLE_STRIP, 0, 4, len(self.batch) // 14)
        self.draw_calls += 1
        self.batch = array.array("f")

    def end_frame(self):
        """Flush the frame and retire vector assets no longer referenced by it."""
        self.flush()
        renderer = getattr(self, "_vector_batch_renderer", None)
        if renderer is not None:
            renderer.retain_assets(self._vector_seen)
        self._vector_seen.clear()

    def _text_entry(self, text, size):
        text = _text_value(text)
        # Растр в настоящих пикселях: растянутый мелкий шрифт на телефоне не читается
        size = min(max(round(size * self.pixel), 1), 256)
        key = (text, size)
        entry = self.texts.get(key)
        if entry:
            self.texts.move_to_end(key)
            return entry
        font = self.fonts.get(size) or self.fonts.setdefault(size, pygame.font.Font(None, size))
        surface = font.render(text, True, (255, 255, 255))
        w, h = surface.get_size()
        self.flush()
        entry = self.texts[key] = (_texture(w, h, _rgba(surface)), w, h)
        self.texture = None
        if len(self.texts) > self.TEXT_CACHE:
            GL.glDeleteTextures([self.texts.popitem(last=False)[1][0]])
        return entry

    def text_width(self, text, size=18):
        text = _text_value(text)
        return self._text_entry(text, size)[1] / self.pixel if text else 0

    def text(self, text, x, y, size=18, color=(230, 232, 238)):
        text = _text_value(text)
        if text:
            tex, w, h = self._text_entry(text, size)
            w, h = w / self.pixel, h / self.pixel
            self.quad(x + w / 2, y + h / 2, w, h, color, mode=2.0, texture=tex)

    def image(self, path):
        if path not in self.images:
            try:
                surface = pygame.image.load(path)
                self.flush()
                self.images[path] = _texture(*surface.get_size(), _rgba(surface))
                self.texture = None
            except (pygame.error, FileNotFoundError):
                self.images[path] = None
        return self.images[path]

    def begin_offscreen(self, w, h):
        self.flush()
        if not hasattr(self, "fbo") or self.fbo_size != (w, h):
            if hasattr(self, "fbo"):
                GL.glDeleteTextures([self.fbo_tex])
                GL.glDeleteFramebuffers(1, [self.fbo])
            self.fbo_tex, self.fbo_size = _texture(w, h, None), (w, h)
            self.fbo = GL.glGenFramebuffers(1)
            GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self.fbo)
            GL.glFramebufferTexture2D(GL.GL_FRAMEBUFFER, GL.GL_COLOR_ATTACHMENT0,
                                      GL.GL_TEXTURE_2D, self.fbo_tex, 0)
            self.texture = None
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self.fbo)
        self.target = (0, 0, w, h)

    def end_offscreen(self, rect, effect, strength, time):
        self.flush()
        self.target = None
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, 0)
        if effect not in self.effects:
            body = FX_HEAD + EFFECTS[effect] + "\nvoid main(){ o_color = vec4(fx(v_uv), 1.0); }"
            self.effects[effect] = _program(self.header, FX_VERT, body)
        program = self.effects[effect]
        x, y, w, h = rect
        bottom = self.frame_size[1] - y - h
        GL.glViewport(x, bottom, w, h)
        GL.glScissor(x, bottom, w, h)
        GL.glUseProgram(program)
        GL.glUniform1f(GL.glGetUniformLocation(program, "u_strength"), float(strength))
        GL.glUniform1f(GL.glGetUniformLocation(program, "u_time"), float(time))
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.fbo_tex)
        GL.glBindVertexArray(self.empty_vao)
        GL.glDisable(GL.GL_BLEND)
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, 3)
        GL.glEnable(GL.GL_BLEND)
        self.texture = None

    def read_pixel(self, x, y):
        self.flush()
        data = GL.glReadPixels(x, self.frame_size[1] - 1 - y, 1, 1, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE)
        return tuple(bytes(data))[:3]

    def screenshot(self):
        self.flush()
        w, h = self.frame_size
        data = bytes(GL.glReadPixels(0, 0, w, h, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE))
        surface = pygame.image.frombuffer(data, (w, h), "RGBA")
        return pygame.transform.flip(surface, False, True)

    def draw_vector_batch(self, assets, batch, pan=(0.0, 0.0), zoom=None):
        """Render TrueVV curve-preserving vector instances into the active frame."""
        self.flush()
        if not hasattr(self, "_vector_batch_renderer"):
            from .vector_core.batch_renderer import VectorBatchRenderer
            from .vector_core.opengl_driver import PyOpenGLVectorDriver

            profile = "es300" if self.header.startswith("#version 300 es") else "desktop330"
            self._vector_driver = PyOpenGLVectorDriver(GL, profile)
            self._vector_batch_renderer = VectorBatchRenderer(self._vector_driver)
        for asset in assets:
            self._vector_batch_renderer.register_asset(asset)
            self._vector_seen.add(asset.asset_id)
        x, y, width, height = self.view_rect
        bottom = self._height() - y - height
        target = self.fbo if self.target is not None else 0
        zoom = self.pixel if zoom is None else zoom
        self._vector_driver.set_render_state(
            target, (width, height), pan, zoom, viewport_origin=(x, bottom)
        )
        stats = self._vector_batch_renderer.render(batch)
        self.texture = None
        return stats

    def vector_context_lost(self):
        """Invalidate vector handles after an unexpected EGL/GL context loss."""
        renderer = getattr(self, "_vector_batch_renderer", None)
        if renderer is not None:
            renderer.context_lost()
        self.texture = None

    def vector_context_restored(self):
        """Recreate vector GPU resources from retained immutable CPU assets."""
        renderer = getattr(self, "_vector_batch_renderer", None)
        if renderer is not None:
            renderer.context_restored()
        self.texture = None

    def close_vector_renderer(self, context_current=True):
        """Release vector GPU resources before the owning GL context is destroyed."""
        renderer = getattr(self, "_vector_batch_renderer", None)
        if renderer is not None:
            renderer.close(context_current=context_current)
            del self._vector_batch_renderer
            del self._vector_driver

    def draw_ui(self, document, ui_renderer):
        """Build and draw a retained vector UI as a full-frame overlay."""
        width, height = self.frame_size
        document.layout(width, height)
        batch = ui_renderer.build(document)
        self.view((0, 0, width, height), (width, height))
        return self.draw_vector_batch(ui_renderer.assets.values(), batch)

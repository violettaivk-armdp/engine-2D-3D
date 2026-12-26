"""Окно, ввод, звук и события окна (роль SDL2) поверх pygame."""
import array
import math
import os
import sys

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame


def gl_profile():
    """(вид, major, minor). FUSE_GL="core:4.5" нужен для CI: Mesa llvmpipe не даёт 4.6."""
    forced = os.environ.get("FUSE_GL")
    if forced:
        kind, ver = forced.split(":")
        major, minor = ver.split(".")
        return kind, int(major), int(minor)
    return ("core", 4, 6) if sys.platform == "win32" else ("es", 3, 0)


def is_touch_device():
    """FUSE_TOUCH=1/0 принудительно включает или выключает сенсорный интерфейс."""
    forced = os.environ.get("FUSE_TOUCH")
    if forced is not None:
        return forced == "1"
    return is_android()


def is_android():
    return hasattr(sys, "getandroidapilevel") or "ANDROID_ARGUMENT" in os.environ or "ANDROID_ROOT" in os.environ


class Input:
    """Игра видит действия ("jump"), а не клавиши: тот же проект работает с тачем."""

    def __init__(self):
        self.held, self.pressed, self.fingers = set(), set(), {}
        self.bindings, self.zones = {}, {}

    def bind(self, bindings, zones):
        self.bindings, self.zones = bindings, zones

    def _zone_hit(self, action, pos):
        zone = self.zones.get(action)
        if not zone:
            return False
        x, y, w, h = zone
        return x <= pos[0] < x + w and y <= pos[1] < y + h

    def down(self, action):
        return (any(k in self.held for k in self.bindings.get(action, ()))
                or any(self._zone_hit(action, p) for p in self.fingers.values()))

    def was_pressed(self, action):
        return (action in self.pressed
                or any(k in self.pressed for k in self.bindings.get(action, ())))

    def handle(self, e):
        if e.type == pygame.KEYDOWN:
            name = pygame.key.name(e.key)
            self.held.add(name)
            self.pressed.add(name)
        elif e.type == pygame.KEYUP:
            self.held.discard(pygame.key.name(e.key))
        elif e.type in (pygame.FINGERDOWN, pygame.FINGERMOTION):
            self.fingers[e.finger_id] = (e.x, e.y)
            if e.type == pygame.FINGERDOWN:
                self.pressed.update(a for a in self.zones if self._zone_hit(a, (e.x, e.y)))
        elif e.type == pygame.FINGERUP:
            self.fingers.pop(e.finger_id, None)
        elif e.type == pygame.WINDOWFOCUSLOST:
            # KEYUP при потере фокуса не приходит — без сброса клавиша «залипает»
            self.held.clear()
            self.fingers.clear()

    def end_step(self):
        # Сбрасывается после шага симуляции, а не кадра: на 120 Гц нажатие не теряется
        self.pressed.clear()


class Audio:
    """Отсутствие аудиоустройства не должно ронять игру, поэтому всё мягко отключается."""

    def __init__(self):
        self.cache = {}
        try:
            pygame.mixer.init(22050, -16, 1, 512)
            self.format = pygame.mixer.get_init()
        except pygame.error:
            self.format = None

    def tone(self, freq, ms):
        if not self.format:
            return
        key = (int(freq), int(min(max(ms, 1), 2000)))
        if key not in self.cache:
            rate, _, channels = self.format
            n = rate * key[1] // 1000
            data = array.array("h")
            for i in range(n):
                v = int(6000 * (1 - i / n) * math.sin(2 * math.pi * key[0] * i / rate))
                data.extend([v] * channels)
            self.cache[key] = pygame.mixer.Sound(buffer=data.tobytes())
        self.cache[key].play()


class Window:
    def __init__(self, title, width, height, hidden=False):
        kind, major, minor = gl_profile()
        if kind == "es" and sys.platform != "win32":
            # Должно быть выставлено до первого import OpenGL и создания окна
            os.environ.setdefault("PYOPENGL_PLATFORM", "egl")
            os.environ.setdefault("SDL_VIDEO_X11_FORCE_EGL", "1")
            os.environ.setdefault("SDL_OPENGL_ES_DRIVER", "1")
        # Без перехвата Android закроет приложение раньше, чем «Назад» дойдёт до оболочки
        os.environ.setdefault("SDL_ANDROID_TRAP_BACK_BUTTON", "1")
        # Касания обрабатываются сами по себе: эмуляция мыши давала бы второе срабатывание
        os.environ.setdefault("SDL_TOUCH_MOUSE_EVENTS", "0")
        os.environ.setdefault("SDL_MOUSE_TOUCH_EVENTS", "0")
        pygame.init()
        self.touch = is_touch_device()
        attr = pygame.display.gl_set_attribute
        mask = pygame.GL_CONTEXT_PROFILE_ES if kind == "es" else pygame.GL_CONTEXT_PROFILE_CORE
        attr(pygame.GL_CONTEXT_PROFILE_MASK, mask)
        attr(pygame.GL_CONTEXT_MAJOR_VERSION, major)
        attr(pygame.GL_CONTEXT_MINOR_VERSION, minor)
        flags = pygame.OPENGL | pygame.DOUBLEBUF | pygame.RESIZABLE
        if is_android() and not hidden:
            # (0, 0) — весь экран устройства, а не окно 1280x720
            width, height, flags = 0, 0, pygame.OPENGL | pygame.DOUBLEBUF | pygame.FULLSCREEN
        if hidden:
            flags |= pygame.HIDDEN
        try:
            pygame.display.set_mode((width, height), flags, vsync=0 if hidden else 1)
        except pygame.error as err:
            raise RuntimeError(f"Не создан контекст GL {kind} {major}.{minor}: {err}") from err
        pygame.display.set_caption(title)
        self.profile = (kind, major, minor)
        self.input, self.audio = Input(), Audio()
        self.clock = pygame.time.Clock()
        self.running, self.paused = True, False
        if self.touch:
            # Экранная клавиатура нужна только во время ввода
            pygame.key.stop_text_input()

    @property
    def size(self):
        # Размер поверхности на Android может отставать от настоящего окна: тогда промахиваются касания
        get = getattr(pygame.display, "get_window_size", None)
        return get() if get else pygame.display.get_surface().get_size()

    def poll(self):
        events = pygame.event.get()
        for e in events:
            if e.type == pygame.QUIT:
                self.running = False
            elif e.type == getattr(pygame, "APP_WILLENTERBACKGROUND", -1):
                self.paused = True
            elif e.type == getattr(pygame, "APP_DIDENTERFOREGROUND", -1):
                self.paused = False
            elif e.type == pygame.FINGERDOWN:
                self.touch = True
            self.input.handle(e)
        return events

    def close(self):
        pygame.quit()


def letterbox(outer_w, outer_h, inner_w, inner_h):
    k = min(outer_w / inner_w, outer_h / inner_h)
    w, h = round(inner_w * k), round(inner_h * k)
    return (outer_w - w) // 2, (outer_h - h) // 2, w, h

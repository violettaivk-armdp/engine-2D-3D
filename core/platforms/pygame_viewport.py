"""SDL drawable metrics shared by OpenGL applications, independent of game rules.

Pump the event queue BEFORE refresh, then lay out UI BEFORE dispatching pointers.
Never call display.set_mode on resize: that can invalidate context-owned assets.
Window points, drawable pixels and UI logical pixels are three distinct spaces.
"""

from __future__ import annotations

import ctypes
import math
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class DrawableMetrics:
    window: tuple[int, int]
    framebuffer: tuple[int, int]

    @property
    def orientation(self):
        w, h = self.framebuffer
        return "landscape" if w > h else "portrait" if h > w else "square"

    def mouse(self, x, y):
        return (x * self.framebuffer[0] / self.window[0], y * self.framebuffer[1] / self.window[1])

    def finger(self, x, y):
        return x * self.framebuffer[0], y * self.framebuffer[1]


class PygameViewport:
    """Measure the CURRENT SDL GL drawable, not a potentially stale Surface.

    SDL is optional at import time. A host without exposed SDL symbols falls
    back to current window size (1:1 pixels), never to a stale Surface size.
    ``revision`` changes only when actual metrics change.
    """

    def __init__(self, pygame, *, fallback_size=(1, 1)):
        self.pg = pygame
        self.fallback_size = fallback_size
        self.metrics = None
        self.revision = 0
        self.source = "window-fallback"
        self._sdl = self._load_sdl()
        self.refresh()

    def _load_sdl(self):
        candidates = [getattr(getattr(self.pg, "base", None), "__file__", "")]
        package = Path(getattr(self.pg, "__file__", __file__)).parent
        candidates += [
            str(p)
            for pattern in ("SDL2.dll", "libSDL2*.so*", "libSDL2*.dylib")
            for folder in (package, package.parent / "pygame.libs", package / ".dylibs")
            for p in folder.glob(pattern)
        ]
        for name in candidates:
            if not name:
                continue
            try:
                lib = ctypes.CDLL(name)
                lib.SDL_GL_GetCurrentWindow.restype = ctypes.c_void_p
                lib.SDL_GL_GetCurrentWindow.argtypes = []
                lib.SDL_GL_GetDrawableSize.argtypes = [
                    ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_int),
                    ctypes.POINTER(ctypes.c_int),
                ]
                return lib
            except (OSError, AttributeError):
                continue
        return None

    def refresh(self):
        query = getattr(self.pg.display, "get_window_size", None)
        size = query() if query is not None else self.fallback_size
        window = tuple(max(1, int(v)) for v in size)
        framebuffer = window
        if self._sdl is not None:
            handle = self._sdl.SDL_GL_GetCurrentWindow()
            if handle:
                w, h = ctypes.c_int(), ctypes.c_int()
                self._sdl.SDL_GL_GetDrawableSize(handle, ctypes.byref(w), ctypes.byref(h))
                if w.value > 0 and h.value > 0:
                    framebuffer = w.value, h.value
                    self.source = "SDL_GL_GetDrawableSize"
        new = DrawableMetrics(window, framebuffer)
        changed = new != self.metrics
        if changed:
            self.metrics = new
            self.revision += 1
        return changed

    def resize(self, width, height):
        """Request an OS resize without replacing the OpenGL context (tools/tests)."""
        if not all(math.isfinite(v) and v >= 1 for v in (width, height)):
            raise ValueError("positive finite window dimensions required")
        from pygame._sdl2.video import Window

        Window.from_display_module().size = int(width), int(height)
        self.pg.event.pump()
        self.refresh()

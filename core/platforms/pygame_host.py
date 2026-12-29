"""Pygame/SDL ApplicationHost backend for Windows (OpenGL 3.3) and Android (ES 3.0).

This module owns SDL window/input integration and optionally loads PyOpenGL.
Game projects must not import Pygame for windowing or input when they use
``create_application_host()``.
"""

from __future__ import annotations

import importlib
import os
import warnings
from typing import Any

from core.platforms import (
    PlatformProfile,
    configure_graphics_environment,
    detect_platform,
)
from core.platforms.host_api import (
    DisplayState,
    FrameInput,
    HostConfig,
    PointerSample,
    compute_cover_display,
)
from core.input import InputSnapshot


def _load_gl_api(profile: PlatformProfile):
    """Load the API matching the active context without changing the SDL path."""
    if profile.graphics_api == "opengles":
        try:
            return importlib.import_module("OpenGL.GLES3")
        except ModuleNotFoundError as error:
            if error.name != "OpenGL.GLES3":
                raise
            warnings.warn(
                "PyOpenGL GLES3 bindings are unavailable; falling back to the "
                "previous OpenGL.GL binding for compatibility.",
                RuntimeWarning,
                stacklevel=2,
            )
    return importlib.import_module("OpenGL.GL")


class PygameApplicationHost:
    """Concrete ``ApplicationHost`` driven by a ``PlatformProfile``.

    Windows: resizable desktop window, OpenGL 3.3 Core, keyboard/mouse.
    Android: native surface size, OpenGL ES 3.0, touch + optional keyboard.
    Shared poll/present/shutdown path — profile only changes window and GL attrs.
    """

    def __init__(
        self,
        config: HostConfig | None = None,
        profile: PlatformProfile | None = None,
        gl_loader=None,
    ) -> None:
        self._profile = profile or detect_platform()
        self._config = config or HostConfig()
        self._gl_loader = gl_loader
        self._touch_display = None
        self._pg: Any = None
        self._gl: Any = None
        self._screen: Any = None
        self._viewport: Any = None
        self._started = False
        self._closed = False
        self._quit = False
        self._suspended = False
        # Set whenever the surface size really changes, cleared when poll() reports it.
        # Sticky on purpose: display() may re-read the size between two polls and
        # would otherwise swallow the change before the game sees ``resized``.
        self._resize_pending = False
        self._keys: set[str] = set()
        self._mouse_buttons: set[int] = set()
        self._mouse_x = float(self._config.design_width) * 0.5
        self._mouse_y = float(self._config.design_height) * 0.5
        self._fingers: dict[int, tuple[float, float]] = {}
        self._display = compute_cover_display(
            self._config.width,
            self._config.height,
            self._config.design_width,
            self._config.design_height,
        )

    # --- ApplicationHost API -------------------------------------------------

    @property
    def profile(self) -> PlatformProfile:
        return self._profile

    @property
    def config(self) -> HostConfig:
        return self._config

    @property
    def running(self) -> bool:
        return self._started and not self._closed and not self._quit

    def start(self) -> None:
        if self._started:
            return
        if self._closed:
            self._reset_runtime_state()
        configure_graphics_environment(self._profile)
        import pygame

        self._pg = pygame
        self._gl = None
        if self._gl_loader is None:
            import OpenGL
            if os.environ.get("TRUEVIOLET_GL_CHECK") != "1":
                OpenGL.ERROR_CHECKING = False
            self._gl = _load_gl_api(self._profile)
        try:
            self._open_window()
            if self._gl_loader is not None:
                self._gl = self._gl_loader()
        except BaseException:
            pygame.quit()
            self._pg = None
            self._gl = None
            self._screen = None
            self._viewport = None
            raise
        self._started = True
        self._refresh_display()
        # The first measurement is the baseline, not a resize the game should react to.
        self._resize_pending = False

    def poll(self) -> FrameInput:
        self._ensure_started()
        pg = self._pg
        focus_lost = False
        resized = False
        graphics_suspend = False
        graphics_restore = False
        key_pulses: set[str] = set()
        button_pulses: set[int] = set()
        fingers_pressed: set[int] = set()
        fingers_released: set[int] = set()
        pointers: list[PointerSample] = []

        events = pg.event.get()
        # Event pumping applies SDL resizes. Update coordinates BEFORE decoding input.
        self._sync_size_from_surface()
        for event in events:
            et = event.type
            if et == pg.QUIT:
                self._quit = True
            elif et == pg.VIDEORESIZE:
                self._apply_resize(int(event.w), int(event.h))
            elif et == pg.KEYDOWN:
                name = pg.key.name(event.key)
                self._keys.add(name)
                key_pulses.add(name)
            elif et == pg.KEYUP:
                self._keys.discard(pg.key.name(event.key))
            elif et == pg.MOUSEMOTION and not getattr(event, "touch", False):
                self._mouse_x, self._mouse_y = self._window_to_logical(*event.pos)
                pointers.append(
                    PointerSample(
                        -1,
                        self._mouse_x,
                        self._mouse_y,
                        "mouse",
                        down=bool(self._mouse_buttons),
                        phase="move",
                    )
                )
            elif et == pg.MOUSEBUTTONDOWN and not getattr(event, "touch", False):
                self._mouse_x, self._mouse_y = self._window_to_logical(*event.pos)
                self._mouse_buttons.add(event.button)
                button_pulses.add(event.button)
                pointers.append(
                    PointerSample(
                        -1,
                        self._mouse_x,
                        self._mouse_y,
                        "mouse",
                        down=True,
                        phase="down",
                        button=event.button,
                    )
                )
            elif et == pg.MOUSEBUTTONUP and not getattr(event, "touch", False):
                if getattr(event, "pos", None) is not None:
                    self._mouse_x, self._mouse_y = self._window_to_logical(*event.pos)
                self._mouse_buttons.discard(event.button)
                pointers.append(
                    PointerSample(
                        -1,
                        self._mouse_x,
                        self._mouse_y,
                        "mouse",
                        down=False,
                        phase="up",
                        button=event.button,
                    )
                )
            elif et == pg.FINGERDOWN:
                fid = int(event.finger_id)
                lx, ly = self._normalized_to_logical(event.x, event.y)
                self._fingers[fid] = (lx, ly)
                fingers_pressed.add(fid)
                pointers.append(PointerSample(fid, lx, ly, "touch", down=True, phase="down"))
            elif et == pg.FINGERMOTION:
                fid = int(event.finger_id)
                if fid in self._fingers:
                    lx, ly = self._normalized_to_logical(event.x, event.y)
                    self._fingers[fid] = (lx, ly)
                    pointers.append(PointerSample(fid, lx, ly, "touch", down=True, phase="move"))
            elif et == pg.FINGERUP:
                fid = int(event.finger_id)
                prev = self._fingers.pop(fid, None)
                if prev is not None:
                    fingers_released.add(fid)
                    pointers.append(
                        PointerSample(fid, prev[0], prev[1], "touch", down=False, phase="up")
                    )
            elif et in (
                getattr(pg, "WINDOWFOCUSLOST", -1),
                getattr(pg, "APP_WILLENTERBACKGROUND", -2),
            ):
                for fid, (lx, ly) in self._fingers.items():
                    pointers.append(
                        PointerSample(fid, lx, ly, "touch", down=False, phase="cancel")
                    )
                    fingers_released.add(fid)
                for button in sorted(self._mouse_buttons):
                    pointers.append(
                        PointerSample(
                            -1, self._mouse_x, self._mouse_y, "mouse",
                            down=False, phase="cancel", button=button,
                        )
                    )
                self._keys.clear()
                self._mouse_buttons.clear()
                key_pulses.clear()
                button_pulses.clear()
                self._fingers.clear()
                focus_lost = True
                if et == getattr(pg, "APP_WILLENTERBACKGROUND", -2) and not self._suspended:
                    self._suspended = True
                    graphics_suspend = True
            elif et == getattr(pg, "APP_DIDENTERFOREGROUND", -3) and self._suspended:
                # SDL may destroy the EGL/OpenGL context while Android is backgrounded.
                # A lifecycle notification alone does not recreate it: set_mode must
                # establish a live context before renderers rebuild their GPU resources.
                self._open_window()
                if self._gl_loader is not None:
                    self._gl = self._gl_loader()
                self._refresh_display()
                self._suspended = False
                graphics_restore = True
                resized = True  # surface size may have changed during suspend

        # Some Android runtimes report orientation via window size without VIDEORESIZE.
        self._sync_size_from_surface()
        resized = resized or self._resize_pending
        self._resize_pending = False

        display = self._display
        snapshot = InputSnapshot(
            frozenset(self._keys | key_pulses),
            frozenset(self._mouse_buttons | button_pulses),
            None,
        )
        return FrameInput(
            snapshot=snapshot,
            display=display,
            key_pulses=frozenset(key_pulses),
            mouse_x=self._mouse_x,
            mouse_y=self._mouse_y,
            pointers=tuple(pointers),
            fingers=dict(self._fingers),
            fingers_pressed=frozenset(fingers_pressed),
            fingers_released=frozenset(fingers_released),
            quit_requested=self._quit,
            focus_lost=focus_lost,
            suspended=self._suspended,
            resized=resized,
            graphics_suspend=graphics_suspend,
            graphics_restore=graphics_restore,
        )

    def display(self) -> DisplayState:
        self._ensure_started()
        self._sync_size_from_surface()
        return self._display

    def gl(self) -> Any:
        self._ensure_started()
        return self._gl

    def present(self) -> None:
        self._ensure_started()
        if not self._suspended:
            self._pg.display.flip()

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._quit = True
        self._started = False
        if self._pg is not None:
            try:
                self._pg.quit()
            except Exception:
                pass
        self._pg = None
        self._gl = None
        self._screen = None
        self._viewport = None

    def _reset_runtime_state(self) -> None:
        self._closed = False
        self._quit = False
        self._started = False
        self._suspended = False
        self._resize_pending = False
        self._keys.clear()
        self._mouse_buttons.clear()
        self._fingers.clear()
        self._mouse_x = float(self._config.design_width) * 0.5
        self._mouse_y = float(self._config.design_height) * 0.5
        self._display = compute_cover_display(
            self._config.width,
            self._config.height,
            self._config.design_width,
            self._config.design_height,
        )
        self._pg = None
        self._gl = None
        self._screen = None
        self._viewport = None
        self._touch_display = None

    def physical_to_logical(self, x: float, y: float) -> tuple[float, float]:
        scale = self._display.scale
        if scale <= 0:
            return self._config.design_width * 0.5, self._config.design_height * 0.5
        return float(x) / scale, float(y) / scale

    def logical_to_physical(self, x: float, y: float) -> tuple[float, float]:
        scale = self._display.scale
        return float(x) * scale, float(y) * scale

    # --- internals -----------------------------------------------------------

    def _ensure_started(self) -> None:
        if not self._started or self._pg is None:
            raise RuntimeError("ApplicationHost.start() must be called before use")

    def _open_window(self) -> None:
        pg = self._pg
        profile = self._profile
        android = profile.name == "android"
        pg.display.init()

        gl_profile = self._config.gl_profile or profile.gl_profile or ("es" if android else "core")
        major = self._config.gl_major if self._config.gl_major is not None else (profile.gl_major or 3)
        default_minor = profile.gl_minor if profile.gl_minor is not None else (0 if gl_profile == "es" else 3)
        minor = self._config.gl_minor if self._config.gl_minor is not None else default_minor
        minimum = (3, 0) if gl_profile == "es" else (3, 3)
        if gl_profile not in {"core", "es"} or (major, minor) < minimum:
            raise ValueError("renderer requires OpenGL 3.3 Core or OpenGL ES 3.0")

        pg.display.gl_set_attribute(pg.GL_CONTEXT_MAJOR_VERSION, int(major))
        pg.display.gl_set_attribute(pg.GL_CONTEXT_MINOR_VERSION, int(minor))
        pg.display.gl_set_attribute(
            pg.GL_CONTEXT_PROFILE_MASK,
            pg.GL_CONTEXT_PROFILE_ES if gl_profile == "es" else pg.GL_CONTEXT_PROFILE_CORE,
        )
        pg.display.gl_set_attribute(pg.GL_DOUBLEBUFFER, 1)
        if self._config.vsync:
            try:
                pg.display.gl_set_attribute(pg.GL_SWAP_CONTROL, 1)
            except Exception:
                pass

        flags = pg.OPENGL | pg.DOUBLEBUF
        if self._config.fullscreen:
            flags |= pg.FULLSCREEN
        resizable = self._config.resizable
        if resizable is None:
            resizable = not android
        if resizable:
            flags |= pg.RESIZABLE

        if android:
            try:
                self._screen = pg.display.set_mode((0, 0), flags)
            except Exception:
                info = pg.display.Info()
                size = (max(1, info.current_w), max(1, info.current_h))
                self._screen = pg.display.set_mode(size, flags)
        else:
            self._screen = pg.display.set_mode(
                (max(1, self._config.width), max(1, self._config.height)), flags
            )
        # SDL may return a different context than requested. Verify it before
        # constructing renderer resources; start() cleans up on failure.
        actual = (
            pg.display.gl_get_attribute(pg.GL_CONTEXT_MAJOR_VERSION),
            pg.display.gl_get_attribute(pg.GL_CONTEXT_MINOR_VERSION),
        )
        actual_profile = pg.display.gl_get_attribute(pg.GL_CONTEXT_PROFILE_MASK)
        expected_profile = pg.GL_CONTEXT_PROFILE_ES if gl_profile == "es" else pg.GL_CONTEXT_PROFILE_CORE
        if actual < (major, minor) or actual_profile != expected_profile:
            raise RuntimeError(f"incompatible OpenGL context: requested {gl_profile} {major}.{minor}, got {actual}, profile={actual_profile}")
        pg.display.set_caption(self._config.title)
        from core.platforms.pygame_viewport import PygameViewport
        self._viewport = PygameViewport(pg, fallback_size=self._screen.get_size())
        if android:
            from core.platforms.touch_display import android_touch_display
            self._touch_display = android_touch_display()
        else:
            self._touch_display = None

    def _dpi(self) -> float:
        pg = self._pg
        if self._touch_display is not None and self._touch_display.density:
            return float(self._touch_display.density) * 160.0
        try:
            info = pg.display.Info()
            # pygame does not always expose DPI; approximate from desktop metrics.
            w = max(1, getattr(info, "current_w", 1) or 1)
            desktop_w = getattr(info, "current_w", w) or w
            # Fallback 96; when available, pygame 2 has display.get_dpi().
            if hasattr(pg.display, "get_dpi"):
                dpi = pg.display.get_dpi()
                if isinstance(dpi, (tuple, list)) and dpi:
                    return float(dpi[0]) or 96.0
                if isinstance(dpi, (int, float)) and dpi > 0:
                    return float(dpi)
            _ = desktop_w
        except Exception:
            pass
        return 96.0

    def _surface_size(self, hint: tuple[int, int] | None = None) -> tuple[int, int]:
        """Current drawable size in pixels.

        ``get_window_size()`` is queried first because for an OPENGL window the
        display Surface returned by ``set_mode`` is not guaranteed to follow
        OS-driven resizes; trusting its ``get_size()`` would keep reporting the
        old size once we stop calling ``set_mode`` on resize.
        """
        pg = self._pg
        if self._viewport is not None:
            self._viewport.refresh()
            return self._viewport.metrics.framebuffer
        try:
            w, h = pg.display.get_window_size()
            if w > 0 and h > 0:
                return int(w), int(h)
        except Exception:
            pass
        if hint is not None and hint[0] > 0 and hint[1] > 0:
            return hint
        w, h = self._screen.get_size()
        return int(w), int(h)

    def _refresh_display(self, hint: tuple[int, int] | None = None) -> bool:
        if self._screen is None:
            return False
        pw, ph = self._surface_size(hint)
        pw, ph = max(1, pw), max(1, ph)
        previous = self._display
        self._display = compute_cover_display(
            pw,
            ph,
            self._config.design_width,
            self._config.design_height,
            dpi=self._dpi(),
            safe_area=(self._touch_display.safe_area if self._touch_display is not None else (0, 0, 0, 0)),
        )
        changed = (
            previous.physical_width != self._display.physical_width
            or previous.physical_height != self._display.physical_height
            or previous.orientation != self._display.orientation
        )
        if changed:
            self._resize_pending = True
        return changed

    def _sync_size_from_surface(self) -> bool:
        if self._screen is None:
            return False
        return self._refresh_display()

    def _apply_resize(self, w: int, h: int) -> bool:
        # SDL2 has already resized the window and its GL drawable by the time
        # VIDEORESIZE arrives; the event is a notification, not a request. Calling
        # set_mode here re-creates window state on every event of a drag-resize
        # (dozens per second) and can drop the GL context, which would invalidate
        # every program/VAO/FBO the renderer owns. Only re-measure.
        return self._refresh_display(hint=(w, h))

    def _window_to_logical(self, x, y):
        if self._viewport is not None:
            x, y = self._viewport.metrics.mouse(x, y)
        return self.physical_to_logical(x, y)

    def _normalized_to_logical(self, nx: float, ny: float) -> tuple[float, float]:
        pw, ph = self._display.physical_width, self._display.physical_height
        return self.physical_to_logical(float(nx) * pw, float(ny) * ph)


__all__ = ["PygameApplicationHost"]

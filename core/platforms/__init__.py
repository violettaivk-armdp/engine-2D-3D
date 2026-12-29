"""Explicit platform capabilities for TrueViolet's supported targets.

This module contains no Pygame/OpenGL imports, so it can be used during
startup, testing, and project configuration before a graphics context exists.
"""

from __future__ import annotations

import os
import sys
import warnings
from dataclasses import dataclass
from typing import Literal

PlatformName = Literal["windows", "android", "other"]
GraphicsAPI = Literal["opengl", "opengles", "unknown"]


@dataclass(frozen=True, slots=True)
class PlatformProfile:
    """Immutable capabilities and graphics requirements for the current target."""

    name: PlatformName
    supported: bool
    graphics_api: GraphicsAPI
    gl_major: int | None
    gl_minor: int | None
    gl_profile: Literal["core", "es"] | None
    glsl_version: str | None
    fullscreen_by_default: bool
    input_mode: Literal["keyboard_mouse", "touch", "mixed"]
    # Value for PYOPENGL_PLATFORM, or None to keep PyOpenGL's own default.
    pyopengl_platform: str | None = None


WINDOWS_PROFILE = PlatformProfile(
    name="windows",
    supported=True,
    graphics_api="opengl",
    gl_major=3,
    gl_minor=3,
    gl_profile="core",
    glsl_version="#version 330 core",
    fullscreen_by_default=False,
    input_mode="keyboard_mouse",
)

ANDROID_PROFILE = PlatformProfile(
    name="android",
    supported=True,
    graphics_api="opengles",
    gl_major=3,
    gl_minor=0,
    gl_profile="es",
    glsl_version="#version 300 es",
    fullscreen_by_default=True,
    input_mode="touch",
    pyopengl_platform="egl",
)

OTHER_PROFILE = PlatformProfile(
    name="other",
    supported=False,
    graphics_api="unknown",
    gl_major=None,
    gl_minor=None,
    gl_profile=None,
    glsl_version=None,
    fullscreen_by_default=False,
    input_mode="mixed",
)


def is_android_runtime() -> bool:
    """Detect Android/Pydroid without importing Android-specific packages."""
    return sys.platform == "android" or any(
        os.environ.get(key) for key in ("ANDROID_ARGUMENT", "ANDROID_ROOT", "ANDROID_DATA")
    )


def detect_platform() -> PlatformProfile:
    """Detect the real host platform; an explicit test override is optional.

    ``TRUEVIOLET_PLATFORM`` accepts ``windows``, ``android`` or ``other`` and
    exists for deterministic tests and controlled development. It should not
    be used to pretend an incompatible host has the target's graphics driver.
    """
    override = os.environ.get("TRUEVIOLET_PLATFORM", "").strip().lower()
    if override == "windows":
        return WINDOWS_PROFILE
    if override == "android":
        return ANDROID_PROFILE
    if override == "other":
        return OTHER_PROFILE

    if is_android_runtime():
        return ANDROID_PROFILE
    if sys.platform == "win32":
        return WINDOWS_PROFILE
    return OTHER_PROFILE


def configure_graphics_environment(profile: PlatformProfile | None = None) -> None:
    """Select the PyOpenGL backend required by the target platform.

    PyOpenGL chooses its backend when ``OpenGL`` is first imported, so this
    must run before any ``import OpenGL``. An explicit user-set
    ``PYOPENGL_PLATFORM`` is never overridden. On Android the default (GLX)
    backend does not exist; EGL/GLES must be selected.
    """
    profile = profile or detect_platform()
    backend = profile.pyopengl_platform
    if not backend:
        return

    if "OpenGL" in sys.modules:
        configured = os.environ.get("PYOPENGL_PLATFORM")
        if configured != backend:
            warnings.warn(
                "PyOpenGL was imported before the platform backend was configured; "
                f"the active backend cannot be changed to {backend!r}. Import "
                "core.platforms before any OpenGL package.",
                RuntimeWarning,
                stacklevel=2,
            )
        return

    if not os.environ.get("PYOPENGL_PLATFORM"):
        os.environ["PYOPENGL_PLATFORM"] = backend


# PyOpenGL selects its platform plugin on first import, so configure the detected
# target as soon as the platform package is imported (before host startup).
configure_graphics_environment()


def __getattr__(name: str):
    """Lazy export of Application Host API (avoids importing Pygame at package import)."""
    if name in {
        "ApplicationHost",
        "DisplayState",
        "FrameInput",
        "HostConfig",
        "PointerSample",
        "compute_cover_display",
        "create_application_host",
        "register_application_host_adapter",
        "unregister_application_host_adapter",
    }:
        from core.platforms import host_api as _host_api

        return getattr(_host_api, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ANDROID_PROFILE",
    "OTHER_PROFILE",
    "WINDOWS_PROFILE",
    "PlatformProfile",
    "configure_graphics_environment",
    "detect_platform",
    "is_android_runtime",
    "ApplicationHost",
    "DisplayState",
    "FrameInput",
    "HostConfig",
    "PointerSample",
    "compute_cover_display",
    "create_application_host",
    "register_application_host_adapter",
    "unregister_application_host_adapter",
]

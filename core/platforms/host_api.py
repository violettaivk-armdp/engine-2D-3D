"""Application Host public API — platform-neutral lifecycle and input.

Game code depends only on these types and the ``ApplicationHost`` protocol.
Concrete backends (Pygame/SDL on Windows and Android) live in separate modules
and are selected by ``create_application_host()``.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Protocol, runtime_checkable

from core.platforms import PlatformProfile, detect_platform
from core.input import InputSnapshot

Orientation = Literal["landscape", "portrait", "square"]
PointerKind = Literal["mouse", "touch"]


@dataclass(frozen=True, slots=True)
class HostConfig:
    """Declarative window / display request shared by all backends."""

    title: str = "TrueViolet"
    # Initial window size on desktop; ignored when the profile forces native size.
    width: int = 960
    height: int = 640
    # Design resolution for cover mapping (logical space for UI / camera FOV base).
    design_width: int = 960
    design_height: int = 640
    # None → derive from PlatformProfile (desktop resizable, Android native).
    resizable: bool | None = None
    vsync: bool = True
    gl_major: int | None = None
    gl_minor: int | None = None
    gl_profile: Literal["core", "es"] | None = None
    fullscreen: bool = False


@dataclass(frozen=True, slots=True)
class DisplayState:
    """Current surface metrics after cover mapping.

    ``logical_*`` is the coordinate space games should use for camera FOV and UI.
    ``scale`` converts logical → physical pixels uniformly (no axis distortion).
    """

    physical_width: int
    physical_height: int
    logical_width: int
    logical_height: int
    scale: float
    dpi: float
    orientation: Orientation
    safe_area: tuple[float, float, float, float] = (0, 0, 0, 0)

    @property
    def physical_size(self) -> tuple[int, int]:
        return self.physical_width, self.physical_height

    @property
    def logical_size(self) -> tuple[int, int]:
        return self.logical_width, self.logical_height


@dataclass(frozen=True, slots=True)
class PointerSample:
    """One pointer sample in logical coordinates."""

    pointer_id: int  # -1 for primary mouse; >= 0 for touch finger ids
    x: float
    y: float
    kind: PointerKind
    down: bool = True
    # Optional ordered edge metadata. None preserves older/custom host adapters.
    # It prevents press+release or multiple clicks inside one poll being collapsed.
    phase: Literal["down", "move", "up", "cancel"] | None = None
    button: int = 0  # physical mouse button for down/up; zero for touch/motion


@dataclass(frozen=True, slots=True)
class FrameInput:
    """One frame of platform input and lifecycle signals.

    ``snapshot`` is the existing world-runtime contract (keys, mouse buttons, axes).
    Pointer / finger maps are raw platform state — game UI (virtual pads) consumes them.
    """

    snapshot: InputSnapshot
    display: DisplayState
    mouse_x: float = 0.0
    mouse_y: float = 0.0
    pointers: tuple[PointerSample, ...] = ()
    fingers: Mapping[int, tuple[float, float]] = field(default_factory=dict)
    fingers_pressed: frozenset[int] = frozenset()
    fingers_released: frozenset[int] = frozenset()
    quit_requested: bool = False
    focus_lost: bool = False
    suspended: bool = False
    resized: bool = False
    # True on the frame the app entered background (graphics context still current).
    graphics_suspend: bool = False
    # True on the frame the app returned to foreground (context restored / recreated).
    graphics_restore: bool = False
    key_pulses: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        # Keep each frame independent from the host's mutable pointer state.
        object.__setattr__(self, "fingers", MappingProxyType(dict(self.fingers)))


@runtime_checkable
class ApplicationHost(Protocol):
    """Unified application lifecycle for Windows and Android targets.

    Criterion: a game loop written against this protocol does not change when the
    underlying backend switches between desktop OpenGL and Android OpenGL ES.
    """

    @property
    def profile(self) -> PlatformProfile: ...

    @property
    def config(self) -> HostConfig: ...

    @property
    def running(self) -> bool:
        """False after quit was requested or ``shutdown`` completed."""
        ...

    def start(self) -> None:
        """Create window, GL context and begin accepting events."""
        ...

    def poll(self) -> FrameInput:
        """Pump OS events and return the frame input snapshot."""
        ...

    def display(self) -> DisplayState:
        """Current display metrics (same values embedded in the latest ``FrameInput``)."""
        ...

    def gl(self) -> Any:
        """Backend graphics API handle matching the active context."""
        ...

    def present(self) -> None:
        """Swap buffers / present the back buffer."""
        ...

    def shutdown(self) -> None:
        """Release window and platform resources. Safe to call multiple times."""
        ...

    def physical_to_logical(self, x: float, y: float) -> tuple[float, float]:
        """Map physical pixel coordinates into logical design space."""
        ...

    def logical_to_physical(self, x: float, y: float) -> tuple[float, float]:
        """Map logical design coordinates into physical pixels."""
        ...


def compute_cover_display(
    physical_w: int,
    physical_h: int,
    design_w: int,
    design_h: int,
    dpi: float = 96.0,
    safe_area: tuple[float, float, float, float] = (0, 0, 0, 0),
) -> DisplayState:
    """Full-surface cover mapping: expand FOV on the long axis, uniform scale."""
    pw, ph = max(1, int(physical_w)), max(1, int(physical_h))
    dw, dh = max(1, int(design_w)), max(1, int(design_h))
    design_aspect = dw / dh
    phys_aspect = pw / ph
    if phys_aspect >= design_aspect:
        logical_h = dh
        logical_w = max(1, int(round(dh * phys_aspect)))
    else:
        logical_w = dw
        logical_h = max(1, int(round(dw / phys_aspect)))
    scale = pw / logical_w
    if pw > ph:
        orientation: Orientation = "landscape"
    elif ph > pw:
        orientation = "portrait"
    else:
        orientation = "square"
    return DisplayState(
        physical_width=pw,
        physical_height=ph,
        logical_width=logical_w,
        logical_height=logical_h,
        scale=float(scale),
        dpi=float(dpi) if dpi > 0 else 96.0,
        orientation=orientation,
        safe_area=tuple(float(value) for value in safe_area),
    )


ApplicationHostFactory = Callable[..., ApplicationHost]
_application_host_adapters: dict[str, ApplicationHostFactory] = {}


def register_application_host_adapter(
    profile: PlatformProfile,
    factory: ApplicationHostFactory,
) -> None:
    """Register an explicit backend factory for an otherwise unsupported profile."""
    if profile.supported:
        raise ValueError("adapters may only be registered for unsupported profiles")
    if not callable(factory):
        raise TypeError("application host adapter factory must be callable")
    _application_host_adapters[profile.name] = factory


def unregister_application_host_adapter(profile: PlatformProfile) -> bool:
    """Remove a previously registered adapter; return whether one existed."""
    return _application_host_adapters.pop(profile.name, None) is not None


def create_application_host(
    config: HostConfig | None = None,
    profile: PlatformProfile | None = None,
    *,
    gl_loader=None,
) -> ApplicationHost:
    """Construct a host only when the selected profile has an explicit backend.

    Supported profiles use the built-in Pygame backend. Unsupported profiles
    require an adapter registered for that exact profile name.
    """
    profile = profile or detect_platform()
    if not profile.supported:
        factory = _application_host_adapters.get(profile.name)
        if factory is None:
            raise RuntimeError(
                f"platform {profile.name!r} is not supported and has no registered application host adapter"
            )
        return factory(config=config, profile=profile)

    from core.platforms.pygame_host import PygameApplicationHost

    return PygameApplicationHost(config=config, profile=profile, gl_loader=gl_loader)


__all__ = [
    "ApplicationHost",
    "DisplayState",
    "FrameInput",
    "HostConfig",
    "Orientation",
    "PointerKind",
    "PointerSample",
    "compute_cover_display",
    "create_application_host",
    "register_application_host_adapter",
    "unregister_application_host_adapter",
]

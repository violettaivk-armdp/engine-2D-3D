"""Explicit capability routing for future curve-accurate vector backends.

This module does not rasterize curves. It prevents a caller from accidentally
selecting a polygonal fallback when only curve-preserving routes are allowed.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from math import isfinite

from .assets import VectorAsset
from .path import CubicTo, QuadraticTo


class CurveRenderBackend(str, Enum):
    ANALYTIC_SDF = "analytic_sdf"
    CURVE_AWARE_MSDF = "curve_aware_msdf"
    NATIVE_VECTOR = "native_vector"


@dataclass(frozen=True, slots=True)
class CurveRenderCapabilities:
    """Capabilities advertised by a backend; no capability is inferred."""
    backend: CurveRenderBackend
    supports_quadratic: bool
    supports_cubic: bool
    supports_holes: bool
    supports_self_intersections: bool
    preserves_source_curves: bool = True
    uses_polyline_fallback: bool = False


@dataclass(frozen=True, slots=True)
class CurveRenderRequest:
    require_holes: bool = False
    require_self_intersections: bool = False
    allowed_backends: tuple[CurveRenderBackend, ...] = (
        CurveRenderBackend.ANALYTIC_SDF,
        CurveRenderBackend.CURVE_AWARE_MSDF,
        CurveRenderBackend.NATIVE_VECTOR,
    )


@dataclass(frozen=True, slots=True)
class CurveRenderDecision:
    supported: bool
    backend: CurveRenderBackend | None
    reason: str


def select_curve_backend(
    asset: VectorAsset,
    request: CurveRenderRequest,
    capabilities: tuple[CurveRenderCapabilities, ...],
) -> CurveRenderDecision:
    """Select only an explicitly capable, curve-preserving backend.

    This is a policy gate, not a rasterizer. Until a real backend registers its
    tested capabilities, the correct result is an explicit unsupported decision.
    """
    has_quadratic = any(isinstance(command, QuadraticTo) for command in asset.path.commands)
    has_cubic = any(isinstance(command, CubicTo) for command in asset.path.commands)
    for backend in request.allowed_backends:
        capability = next((item for item in capabilities if item.backend is backend), None)
        if capability is None:
            continue
        if not capability.preserves_source_curves or capability.uses_polyline_fallback:
            continue
        if has_quadratic and not capability.supports_quadratic:
            continue
        if has_cubic and not capability.supports_cubic:
            continue
        if request.require_holes and not capability.supports_holes:
            continue
        if request.require_self_intersections and not capability.supports_self_intersections:
            continue
        return CurveRenderDecision(True, backend, "backend explicitly satisfies requested curve-preserving capabilities")
    return CurveRenderDecision(False, None,
        "no registered backend satisfies the curve-preservation requirements; polygonal fallback is prohibited")


# Capability descriptor for the instanced OpenGL vector driver: original line /
# quadratic / cubic segments are uploaded and evaluated in the fragment shader.
# This is not a polyline tessellation path. Registration is explicit so callers
# must opt in after validating quality on their target GPU.
OPENGL_VECTOR_DRIVER_CAPABILITIES = CurveRenderCapabilities(
    backend=CurveRenderBackend.ANALYTIC_SDF,
    supports_quadratic=True,
    supports_cubic=True,
    supports_holes=True,
    supports_self_intersections=False,
    preserves_source_curves=True,
    uses_polyline_fallback=False,
)



class VectorRenderRoute(str, Enum):
    ANALYTIC_AA = "analytic_aa"
    MSDF = "msdf"
    MSDFA = "msdfa"
    CLASSIC = "classic"


@dataclass(frozen=True, slots=True)
class VectorRenderRouteCapability:
    route: VectorRenderRoute
    supports_instancing: bool = False
    supports_soft_shadow: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.route, VectorRenderRoute):
            raise ValueError("render capability requires a VectorRenderRoute")
        if (
            type(self.supports_instancing) is not bool
            or type(self.supports_soft_shadow) is not bool
        ):
            raise ValueError("render capability flags must be boolean")


@dataclass(frozen=True, slots=True)
class VectorRenderRouteRequest:
    projected_size_px: float
    instance_count: int = 1
    simple_primitive: bool = False
    soft_shadow: bool = False
    msdf_max_size_px: float = 48.0

    def __post_init__(self) -> None:
        if (
            type(self.projected_size_px) not in (int, float)
            or not isfinite(self.projected_size_px)
            or self.projected_size_px <= 0
        ):
            raise ValueError("projected size must be finite and positive")
        if type(self.instance_count) is not int or self.instance_count < 1:
            raise ValueError("instance count must be a positive integer")
        if type(self.simple_primitive) is not bool or type(self.soft_shadow) is not bool:
            raise ValueError("render route flags must be boolean")
        if (
            type(self.msdf_max_size_px) not in (int, float)
            or not isfinite(self.msdf_max_size_px)
            or self.msdf_max_size_px <= 0
        ):
            raise ValueError("MSDF size threshold must be finite and positive")


@dataclass(frozen=True, slots=True)
class VectorRenderRouteDecision:
    supported: bool
    route: VectorRenderRoute | None
    fallback: bool
    reason: str


OPENGL_ANALYTIC_AA_ROUTE = VectorRenderRouteCapability(
    VectorRenderRoute.ANALYTIC_AA,
    supports_instancing=True,
)


def select_vector_render_route(
    request: VectorRenderRouteRequest,
    capabilities: tuple[VectorRenderRouteCapability, ...],
) -> VectorRenderRouteDecision:
    """Select by projected scale and workload without assuming unavailable backends."""
    routes = {item.route: item for item in capabilities}
    if len(routes) != len(capabilities):
        raise ValueError("duplicate vector render route capability")
    if request.soft_shadow:
        msdfa = routes.get(VectorRenderRoute.MSDFA)
        if msdfa is None or not msdfa.supports_soft_shadow:
            return VectorRenderRouteDecision(
                False, None, False, "soft shadows require an MSDFA-capable backend"
            )
        return VectorRenderRouteDecision(
            True,
            VectorRenderRoute.MSDFA,
            False,
            "MSDFA alpha SDF supplies the shadow distance",
        )
    if request.simple_primitive and VectorRenderRoute.CLASSIC in routes:
        return VectorRenderRouteDecision(
            True, VectorRenderRoute.CLASSIC, False, "simple primitive uses the classic path"
        )
    if request.instance_count > 1 and request.projected_size_px <= request.msdf_max_size_px:
        msdf = routes.get(VectorRenderRoute.MSDF)
        if msdf is not None and msdf.supports_instancing:
            return VectorRenderRouteDecision(
                True,
                VectorRenderRoute.MSDF,
                request.simple_primitive,
                "small repeated assets use the MSDF atlas",
            )
    analytic = routes.get(VectorRenderRoute.ANALYTIC_AA)
    if analytic is not None:
        small_instances = (
            request.instance_count > 1
            and request.projected_size_px <= request.msdf_max_size_px
        )
        if request.simple_primitive:
            reason = "classic primitive backend unavailable; analytic path selected"
        elif small_instances:
            reason = "MSDF backend unavailable; analytic antialiasing fallback"
        else:
            reason = "large or non-instanced form uses analytic antialiasing"
        fallback = request.simple_primitive or small_instances
        return VectorRenderRouteDecision(
            True, VectorRenderRoute.ANALYTIC_AA, fallback, reason
        )
    return VectorRenderRouteDecision(
        False, None, False, "no backend advertises a compatible vector render route"
    )


__all__ = [
    "CurveRenderBackend",
    "CurveRenderCapabilities",
    "CurveRenderDecision",
    "CurveRenderRequest",
    "OPENGL_VECTOR_DRIVER_CAPABILITIES",
    "select_curve_backend",
    "VectorRenderRoute",
    "VectorRenderRouteCapability",
    "VectorRenderRouteRequest",
    "VectorRenderRouteDecision",
    "OPENGL_ANALYTIC_AA_ROUTE",
    "select_vector_render_route",
]

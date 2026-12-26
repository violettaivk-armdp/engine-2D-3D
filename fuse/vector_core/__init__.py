"""Curve-preserving vector geometry and asset model ported from TrueVV.

The CPU geometry and serialization APIs are usable without an OpenGL context.
GPU drivers are imported lazily so Android/headless tooling can use the same model.
"""
from .primitives import Circle, Vector2
from .path import (
    Bounds2D, ClosePath, CubicTo, LineTo, MoveTo, PathCommand,
    QuadraticTo, VectorPath, evaluate_cubic, evaluate_quadratic,
)
from .transform import Affine2D, TransformKeyframe, TransformTrack
from .assets import RGBA, VectorAsset, VectorFill, VectorGradient, VectorStroke
from .asset_io import (
    FORMAT as VECTOR_ASSET_FORMAT,
    FORMAT_VERSION as VECTOR_ASSET_FORMAT_VERSION,
    asset_from_dict, asset_to_dict, dumps_asset, loads_asset,
)
from .animation import Keyframe, ParameterAnimation, ScalarTrack
from .asset_store import VectorAssetStore, LIBRARY_FORMAT, LIBRARY_VERSION
from .cache import VectorAssetCache
from .deformation import CurveDeformation, DeformationMode, deform_path
from .procedural import (
    organic_blob_asset, star_asset, crystal_asset, plant_asset, rock_asset,
    item_asset, environment_asset,
)
from .procedural_system import ProceduralAssetSystem, VectorInstance, VectorRenderBatch
from .distance import CurveDistanceResult, distance_to_path, evaluate_path_segments
from .sdf import (
    ColoredEdge, DistanceField, SignedDistanceResult, color_edges, decode_msdf,
    median3, rasterize_reference, rasterize_coverage, stroke_distance_to_path,
    signed_distance_to_path, MSDF_FRAGMENT_GLSL, MSDFA_FRAGMENT_GLSL,
    MSDF_FRAGMENT_GLSL_ES300, MSDFA_FRAGMENT_GLSL_ES300,
)
from .geometry_contract import GeometrySpace, GeometryTolerance, WORLD_SPACE, SCREEN_SPACE, assert_world_space\nfrom .batch_renderer import VectorGPUDriver, VectorBatchRenderer, VectorBatchStats\n\ndef __getattr__(name):\n    if name in {\"MAX_VECTOR_SEGMENTS\", \"OpenGLVectorAsset\", \"PyOpenGLVectorDriver\"}:\n        from . import opengl_driver\n        value = getattr(opengl_driver, name)\n        globals()[name] = value\n        return value\n    raise AttributeError(f\"module {__name__!r} has no attribute {name!r}\")\n\nfrom .rendering import (
    CurveRenderBackend, CurveRenderCapabilities, CurveRenderDecision,
    CurveRenderRequest, VectorRenderRoute, VectorRenderRouteCapability,
    VectorRenderRouteDecision, VectorRenderRouteRequest,
    select_curve_backend, select_vector_render_route,
    OPENGL_ANALYTIC_AA_ROUTE, OPENGL_VECTOR_DRIVER_CAPABILITIES,
)

__all__ = [name for name in globals() if not name.startswith("_")]

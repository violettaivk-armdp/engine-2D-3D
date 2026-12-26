"""Convert retained UI into the engine's existing curve-preserving vector batch.

No new GPU backend. Rectangles, circles, quarter-circle Beziers and glyphs are
immutable shared assets. Rounded boxes use seven non-overlapping pieces, keeping
corner radii circular under arbitrary resize without creating new GPU assets.
Widget painter order is preserved: alpha and modal overlays stay correct.
Only disjoint glyphs inside one label are grouped by asset for instancing.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from time import perf_counter_ns

from fuse.vector_core.assets import VectorAsset, VectorFill
from fuse.vector_core.path import (
    ClosePath,
    CubicTo,
    LineTo,
    MoveTo,
    VectorPath,
)
from fuse.vector_core.primitives import Vector2
from fuse.vector_core.procedural_system import (
    VectorInstance,
    VectorRenderBatch,
)
from fuse.vector_core.transform import Affine2D

from .document import UIDocument
from .font import GLYPHS, fit_text, measure_text
from .geometry import Rect
from .widgets import Button, Label, ProgressBar, VirtualStick

DEFAULT_PALETTE = {
    "panel": (0.035, 0.055, 0.08, 0.94),
    "wall": (0.18, 0.24, 0.28, 1),
    "hero": (0.26, 0.78, 0.95, 1),
    "white": (0.89, 0.96, 0.94, 1),
    "muted": (0.53, 0.67, 0.73, 1),
    "green": (0.27, 0.84, 0.53, 1),
    "mana": (0.34, 0.54, 1, 1),
    "gold": (1, 0.73, 0.24, 1),
    "red": (0.90, 0.26, 0.29, 1),
    "shadow": (0.015, 0.025, 0.035, 0.65),
}


def _rectangle(x: float, y: float, w: float, h: float) -> tuple:
    return (
        MoveTo(Vector2(x, y)),
        LineTo(Vector2(x + w, y)),
        LineTo(Vector2(x + w, y + h)),
        LineTo(Vector2(x, y + h)),
        ClosePath(),
    )


class VectorUIRenderer:
    def __init__(
        self,
        palette: Mapping[str, tuple] | None = None,
        *,
        glyphs: Mapping[str, str] | None = None,
        text_colors: tuple[str, ...] = ("white", "muted"),
    ) -> None:
        self.palette = dict(DEFAULT_PALETTE if palette is None else palette)
        self.glyphs = dict(GLYPHS if glyphs is None else glyphs)
        self.assets: dict[str, VectorAsset] = {}
        # Pre-allocated instance buffer; cleared in-place every build.
        self.instances: list[VectorInstance] = []
        self._cached_batch: VectorRenderBatch | None = None
        self._cache_key: tuple | None = None
        # Per-widget retained geometry; dynamic changes rebuild only affected nodes.
        self._widget_geometry: dict[str, tuple[tuple, tuple[VectorInstance, ...]]] = {}
        # Optional CPU diagnostics. Disabled by default so normal rendering
        # does not pay for timer calls.
        self.profiling_enabled = False
        self._profile = {
            "build_calls": 0,
            "cache_hits": 0,
            "cache_misses": 0,
            "cache_key_ns": 0,
            "batch_build_ns": 0,
            "instances_built": 0,
            "widget_cache_hits": 0,
            "widget_cache_misses": 0,
            "instances_reused": 0,
        }
        k = 0.5522847498
        circle = VectorPath(
            (
                MoveTo(Vector2(1, 0)),
                CubicTo(Vector2(1, k), Vector2(k, 1), Vector2(0, 1)),
                CubicTo(Vector2(-k, 1), Vector2(-1, k), Vector2(-1, 0)),
                CubicTo(Vector2(-1, -k), Vector2(-k, -1), Vector2(0, -1)),
                CubicTo(Vector2(k, -1), Vector2(1, -k), Vector2(1, 0)),
                ClosePath(),
            )
        )
        corner = VectorPath(
            (
                MoveTo(Vector2(1, 0)),
                CubicTo(Vector2(1 - k, 0), Vector2(0, 1 - k), Vector2(0, 1)),
                LineTo(Vector2(1, 1)),
                ClosePath(),
            )
        )
        for color in self.palette:
            for name, path in (
                ("rect", VectorPath(_rectangle(0, 0, 1, 1))),
                ("disc", circle),
                ("corner", corner),
            ):
                self._asset(f"ui.{name}.{color}", path, color)
        for color in text_colors:
            for character, pattern in self.glyphs.items():
                commands = []
                rows = pattern.split("/")
                if len(rows) != 5 or any(len(row) != 3 or set(row) - {"0", "1"} for row in rows):
                    raise ValueError("glyph patterns must be 3x5 binary cells")
                for y, row in enumerate(rows):
                    x = 0
                    while x < 3:
                        if row[x] == "0":
                            x += 1
                            continue
                        start = x
                        while x < 3 and row[x] == "1":
                            x += 1
                        commands.extend(_rectangle(start, y, x - start, 1))
                if commands:
                    self._asset(f"ui.glyph.{color}.{character}", VectorPath(tuple(commands)), color)

    def _asset(self, name: str, path: VectorPath, color: str) -> None:
        self.assets[name] = VectorAsset(name, path, VectorFill(self.palette[color]))

    def register(self, renderer) -> None:
        """Register immutable CPU recipes with a VectorBatchRenderer once."""
        for asset in self.assets.values():
            renderer.register_asset(asset)

    def _add(self, name: str, x: float, y: float, sx: float, sy: float, opacity: float) -> None:
        if sx == 0 or sy == 0 or opacity <= 0:
            return
        if name not in self.assets:
            raise KeyError(
                f"unknown UI asset {name}; configure palette/text_colors before registration"
            )
        self.instances.append(
            VectorInstance(
                name, Affine2D(sx, 0, 0, sy, x, y), max(0, min(1, opacity)), len(self.instances)
            )
        )

    def _rect(self, color: str, rect: Rect, opacity: float) -> None:
        if rect.width <= 0 or rect.height <= 0 or opacity <= 0:
            return
        self._add(f"ui.rect.{color}", rect.x, rect.y, rect.width, rect.height, opacity)

    def _disc(self, color: str, cx: float, cy: float, r: float, opacity: float) -> None:
        if r <= 0 or opacity <= 0:
            return
        self._add(f"ui.disc.{color}", cx, cy, r, r, opacity)

    def _box(
        self, color: str | None, r: Rect, radius: float, opacity: float, circular: bool = False
    ) -> None:
        if color is None or r.width <= 0 or r.height <= 0 or opacity <= 0:
            return
        if circular:
            self._disc(color, *r.center, min(r.width, r.height) / 2, opacity)
            return
        cr = min(radius, r.width / 2, r.height / 2)
        if cr <= 0:
            self._rect(color, r, opacity)
            return
        # Seven non-overlapping pieces keep corner radii circular under scale.
        self._rect(color, Rect(r.x + cr, r.y, r.width - 2 * cr, r.height), opacity)
        self._rect(color, Rect(r.x, r.y + cr, cr, r.height - 2 * cr), opacity)
        self._rect(color, Rect(r.right - cr, r.y + cr, cr, r.height - 2 * cr), opacity)
        for x, y, sx, sy in (
            (r.x, r.y, cr, cr),
            (r.right, r.y, -cr, cr),
            (r.right, r.bottom, -cr, -cr),
            (r.x, r.bottom, cr, -cr),
        ):
            self._add(f"ui.corner.{color}", x, y, sx, sy, opacity)

    def _text(self, text: str, rect: Rect, style, opacity: float) -> None:
        size = style.font_size
        if size <= 0 or opacity <= 0 or rect.width <= 0 or rect.height <= 0:
            return
        start = len(self.instances)
        content = rect.inset(style.padding)
        if content.width <= 0 or content.height <= 0:
            return
        lines = text.upper().split("\n")
        max_lines = max(0, int((content.height / size + 2) // 7))
        lines = lines[:max_lines]
        height = max(0, len(lines) * 7 - 2) * size
        y = content.y + max(0, (content.height - height) / 2)
        for line in lines:
            line = fit_text(line, size, content.width)
            width, _ = measure_text(line, size)
            offset = {
                "left": 0,
                "center": (content.width - width) / 2,
                "right": content.width - width,
            }[style.align]
            for index, char in enumerate(line):
                if char == " ":
                    continue
                if char not in self.glyphs:
                    char = "?"
                name = f"ui.glyph.{style.foreground}.{char}"
                if name in self.assets:
                    self._add(name, content.x + offset + index * size * 4, y, size, size, opacity)
                elif char not in self.glyphs:
                    continue
                else:
                    raise KeyError(f"text color {style.foreground} not registered")
            y += size * 7
        # Glyph cells do not overlap (3 units body, 4 units advance). Group only
        # within this label, never across panels, siblings or modal boundaries.
        glyph_instances = sorted(self.instances[start:], key=lambda item: item.asset_id)
        self.instances[start:] = [
            VectorInstance(item.asset_id, item.transform, item.opacity, start)
            for item in glyph_instances
        ]

    def _make_cache_key(self, document: UIDocument) -> tuple:
        """Fingerprint of everything that affects the emitted batch."""
        held = frozenset(document.held)
        sticks = tuple(
            sorted(
                (wid, document.stick_vector(wid))
                for wid, node in document.nodes.items()
                if isinstance(node, VirtualStick)
            )
        )
        dynamics = []
        for node in document.root.walk():
            if not node.visible:
                dynamics.append((node.id, False))
                continue
            dynamics.append((node.id, True, node.enabled, type(node).__name__, node.rect, node.style, node.circular))
            if isinstance(node, ProgressBar):
                dynamics.append((node.id, "pb", node.fraction, node.color))
            elif isinstance(node, Button):
                dynamics.append((node.id, "btn", node.text, node.cooldown))
            elif isinstance(node, Label):
                dynamics.append((node.id, "lbl", node.text))
        return (
            document.hovered,
            document.focused,
            document.modal,
            held,
            sticks,
            tuple(dynamics),
            (document.viewport.width, document.viewport.height),
        )

    def reset_profile(self) -> None:
        """Reset optional build/cache counters without changing renderer state."""
        for name in self._profile:
            self._profile[name] = 0

    def profile_snapshot(self) -> dict[str, int | float]:
        """Return a copy of optional CPU-side renderer diagnostics."""
        result = dict(self._profile)
        calls = result["build_calls"]
        result["cache_hit_ratio"] = result["cache_hits"] / calls if calls else 0.0
        result["cache_key_ms"] = result["cache_key_ns"] / 1_000_000
        result["batch_build_ms"] = result["batch_build_ns"] / 1_000_000
        return result

    def build(self, document: UIDocument) -> VectorRenderBatch:
        profiling = self.profiling_enabled
        if profiling:
            key_start = perf_counter_ns()
        key = self._make_cache_key(document)
        if profiling:
            self._profile["build_calls"] += 1
            self._profile["cache_key_ns"] += perf_counter_ns() - key_start
        if key == self._cache_key and self._cached_batch is not None:
            if profiling:
                self._profile["cache_hits"] += 1
            document._dirty = False
            return self._cached_batch
        if profiling:
            self._profile["cache_misses"] += 1
            build_start = perf_counter_ns()

        # Keep the output list reusable, while retaining each widget's own
        # immutable instance geometry across frames.
        self.instances.clear()
        live_ids: set[str] = set()

        def visit(node, inherited_opacity: float, inherited_enabled: bool) -> None:
            if not node.visible:
                return
            style = node.style
            opacity = inherited_opacity * style.opacity
            # Disabled state is inherited, but attenuation is applied only once.
            if inherited_enabled and not node.enabled:
                opacity *= style.disabled_opacity
            enabled = inherited_enabled and node.enabled
            if opacity <= 0:
                return

            live_ids.add(node.id)
            held = node.id in document.held
            hovered = document.hovered == node.id
            focused = node.focusable and document.focused == node.id
            stick_vector = document.stick_vector(node.id) if isinstance(node, VirtualStick) else None
            dynamic_state = ()
            if isinstance(node, ProgressBar):
                dynamic_state = ("progress", node.fraction, node.color)
            elif isinstance(node, Button):
                dynamic_state = ("button", node.text, node.cooldown, held, hovered, focused)
            elif isinstance(node, Label):
                dynamic_state = ("label", node.text, focused)
            elif isinstance(node, VirtualStick):
                dynamic_state = ("stick", stick_vector)
            geometry_key = (
                type(node), node.rect, style, node.visible, node.enabled, node.circular,
                opacity, enabled, held, hovered, focused, dynamic_state,
            )
            cached = self._widget_geometry.get(node.id)
            if cached is not None and cached[0] == geometry_key:
                own_instances = cached[1]
                if profiling:
                    self._profile["widget_cache_hits"] += 1
                    self._profile["instances_reused"] += len(own_instances)
            else:
                if profiling:
                    self._profile["widget_cache_misses"] += 1
                start_index = len(self.instances)
                r = node.rect
                color = style.background
                if isinstance(node, Button) and enabled:
                    if held:
                        color = style.pressed
                    elif hovered:
                        color = style.hover
                border = style.border
                if focused:
                    border = "hero"
                if border is not None and style.border_width > 0:
                    self._box(border, r, style.radius, opacity, node.circular)
                    inner = r.inset(style.border_width)
                    self._box(
                        color, inner, max(0, style.radius - style.border_width), opacity,
                        node.circular,
                    )
                else:
                    self._box(color, r, style.radius, opacity, node.circular)
                if isinstance(node, ProgressBar):
                    inner = r.inset(style.border_width if border else 0)
                    fill_w = inner.width * node.fraction
                    if fill_w > 0:
                        self._box(node.color, Rect(inner.x, inner.y, fill_w, inner.height),
                                  style.radius, opacity)
                if isinstance(node, VirtualStick):
                    cx, cy = r.center
                    radius = min(r.width, r.height) / 2
                    self._disc("muted", cx, cy, max(0, radius - 8), opacity * 0.22)
                    dx, dy = stick_vector
                    knob = max(0, min(radius, max(18, radius * 0.28)))
                    reach = max(0, radius - knob - 4)
                    self._disc("hero", cx + dx * reach, cy + dy * reach, knob, opacity * 0.8)
                if isinstance(node, Button) and node.cooldown > 0:
                    inner = r.inset(5)
                    self._box("shadow", inner, style.radius, opacity * 0.7, node.circular)
                    if node.circular:
                        cx, cy = r.center
                        radius = min(r.width, r.height)/2-5
                        fraction = max(0, min(1, node.cooldown))
                        for segment in range(16):
                            angle = -math.pi/2 + segment*math.tau/16
                            self._disc("gold" if segment/16 < fraction else "wall",
                                       cx+math.cos(angle)*radius, cy+math.sin(angle)*radius,
                                       2, opacity)
                    else:
                        self._rect(
                            "mana",
                            Rect(r.x, r.bottom - 4, r.width * max(0, min(1, node.cooldown)), 4),
                            opacity,
                        )
                if isinstance(node, Label):
                    self._text(node.text, r, style, opacity)
                own_instances = tuple(self.instances[start_index:])
                self.instances[start_index:] = []
                self._widget_geometry[node.id] = (geometry_key, own_instances)
                if profiling:
                    self._profile["instances_built"] += len(own_instances)

            # Reassign global painter layers while assembling the current frame.
            # Cached local layers must never reorder overlapping/transparent widgets.
            base_layer = len(self.instances)
            self.instances.extend(
                VectorInstance(item.asset_id, item.transform, item.opacity, base_layer + index,
                               item.deformation)
                for index, item in enumerate(own_instances)
            )
            for child in node.children:
                visit(child, opacity, enabled)

        visit(document.root, 1.0, True)
        # Removed/reparented widgets must not leave stale retained geometry behind.
        for widget_id in tuple(self._widget_geometry):
            if widget_id not in document.nodes or widget_id not in live_ids:
                self._widget_geometry.pop(widget_id, None)

        batch = VectorRenderBatch(tuple(self.instances))
        self._cached_batch = batch
        self._cache_key = key
        document._dirty = False
        if profiling:
            self._profile["batch_build_ns"] += perf_counter_ns() - build_start
        return batch

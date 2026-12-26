"""Retained UI nodes. The tree owns layout; the document owns interaction."""

from __future__ import annotations

from dataclasses import dataclass
from math import hypot

from .geometry import Layout, Rect


@dataclass(frozen=True, slots=True)
class Style:
    background: str | None = None
    foreground: str = "white"
    border: str | None = None
    radius: float = 10
    border_width: float = 2
    opacity: float = 1
    font_size: float = 2
    padding: float = 10
    align: str = "left"
    hover: str = "wall"
    pressed: str = "hero"
    disabled_opacity: float = 0.4

    def __post_init__(self) -> None:
        from math import isfinite

        for name in ("radius", "border_width", "font_size", "padding"):
            value = getattr(self, name)
            if not isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")
        if not 0 <= self.opacity <= 1 or not 0 <= self.disabled_opacity <= 1:
            raise ValueError("opacity must be in [0, 1]")
        if self.align not in {"left", "center", "right"}:
            raise ValueError("text alignment must be left, center or right")


class Widget:
    interactive = False
    focusable = False
    circular = False
    activate_on_press = False
    exclusive = False
    hit_scale = 1.0

    def __init__(
        self,
        widget_id: str,
        layout: Layout | None = None,
        style: Style | None = None,
        *,
        visible: bool = True,
        enabled: bool = True,
    ) -> None:
        if not widget_id:
            raise ValueError("widget id must not be empty")
        self.id = widget_id
        self.layout = layout or Layout.stretch()
        self.style = style or Style()
        self.visible = visible
        self.enabled = enabled
        self.parent: Widget | None = None
        self.children: list[Widget] = []
        self.rect = Rect()

    def add(self, *children: Widget) -> Widget:
        for child in children:
            if child.parent is not None:
                raise ValueError("widget already belongs to a parent")
            ancestor: Widget | None = self
            while ancestor is not None:
                if ancestor is child:
                    raise ValueError("UI trees cannot contain cycles")
                ancestor = ancestor.parent
            child.parent = self
            self.children.append(child)
        return self

    def remove(self, child: Widget) -> None:
        self.children.remove(child)
        child.parent = None

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()

    def contains(self, x: float, y: float) -> bool:
        if self.circular:
            cx, cy = self.rect.center
            return (
                hypot(x - cx, y - cy) <= min(self.rect.width, self.rect.height) / 2 * self.hit_scale
            )
        return self.rect.contains(x, y)


class Panel(Widget):
    pass


class Label(Widget):
    def __init__(self, widget_id: str, text: str = "", **kwargs) -> None:
        super().__init__(widget_id, **kwargs)
        self.text = text


class ProgressBar(Widget):
    def __init__(
        self, widget_id: str, value: float = 0, maximum: float = 1, color: str = "green", **kwargs
    ) -> None:
        super().__init__(widget_id, **kwargs)
        self.value = value
        self.maximum = maximum
        self.color = color

    @property
    def fraction(self) -> float:
        from math import isfinite

        if not isfinite(self.value) or not isfinite(self.maximum) or self.maximum <= 0:
            return 0
        return max(0, min(1, self.value / self.maximum))


class Button(Label):
    interactive = True
    focusable = True

    def __init__(
        self,
        widget_id: str,
        text: str = "",
        *,
        circular: bool = False,
        activate_on_press: bool = False,
        hit_scale: float = 1,
        **kwargs,
    ) -> None:
        super().__init__(widget_id, text, **kwargs)
        self.circular = circular
        self.activate_on_press = activate_on_press
        self.hit_scale = hit_scale
        self.cooldown = 0.0  # normalized [0, 1], presentation only


class VirtualStick(Widget):
    interactive = True
    exclusive = True
    circular = True

    def __init__(
        self, widget_id: str, *, dead_zone: float = 0.08, hit_scale: float = 1.55, **kwargs
    ) -> None:
        super().__init__(widget_id, **kwargs)
        if not 0 <= dead_zone < 1:
            raise ValueError("stick dead zone must be in [0, 1)")
        self.dead_zone = dead_zone
        self.hit_scale = hit_scale

    def vector(self, x: float, y: float) -> tuple[float, float]:
        cx, cy = self.rect.center
        radius = min(self.rect.width, self.rect.height) / 2
        if radius <= 0:
            return 0, 0
        dx, dy = (x - cx) / radius, (y - cy) / radius
        length = hypot(dx, dy)
        if length <= self.dead_zone:
            return 0, 0
        return dx / max(1, length), dy / max(1, length)

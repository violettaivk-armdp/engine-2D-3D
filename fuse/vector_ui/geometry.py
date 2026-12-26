"""Logical-pixel UI geometry; no platform or GPU dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True, slots=True)
class Rect:
    x: float = 0
    y: float = 0
    width: float = 0
    height: float = 0

    def __post_init__(self) -> None:
        if not all(isfinite(v) for v in (self.x, self.y, self.width, self.height)):
            raise ValueError("rectangle components must be finite")
        if self.width < 0 or self.height < 0:
            raise ValueError("rectangle size must be non-negative")

    @property
    def center(self) -> tuple[float, float]:
        return self.x + self.width / 2, self.y + self.height / 2

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    def contains(self, x: float, y: float) -> bool:
        return (
            self.width > 0
            and self.height > 0
            and self.x <= x < self.right
            and self.y <= y < self.bottom
        )

    def inset(self, amount: float) -> Rect:
        return Rect(
            self.x + amount,
            self.y + amount,
            max(0, self.width - 2 * amount),
            max(0, self.height - 2 * amount),
        )


@dataclass(frozen=True, slots=True)
class Layout:
    """Anchors in parent fractions plus logical-pixel edge offsets.

    ``Layout.box`` is absolute within the parent; ``anchored`` aligns a fixed
    box to a point in the parent; ``stretch`` fills the parent with margins.
    Negative calculated sizes collapse to zero rather than creating inverted UI.
    """

    anchors: tuple[float, float, float, float] = (0, 0, 0, 0)
    offsets: tuple[float, float, float, float] = (0, 0, 0, 0)

    def __post_init__(self) -> None:
        if len(self.anchors) != 4 or len(self.offsets) != 4:
            raise ValueError("layout requires four anchors and four offsets")
        if not all(isfinite(v) for v in (*self.anchors, *self.offsets)):
            raise ValueError("layout components must be finite")
        left, top, right, bottom = self.anchors
        if not (0 <= left <= right <= 1 and 0 <= top <= bottom <= 1):
            raise ValueError("anchors must be ordered fractions in [0, 1]")

    @classmethod
    def box(cls, x: float, y: float, width: float, height: float) -> Layout:
        if width < 0 or height < 0:
            raise ValueError("layout size must be non-negative")
        return cls(offsets=(x, y, x + width, y + height))

    @classmethod
    def anchored(
        cls,
        ax: float,
        ay: float,
        width: float,
        height: float,
        dx: float = 0,
        dy: float = 0,
        pivot: tuple[float, float] = (0.5, 0.5),
    ) -> Layout:
        if width < 0 or height < 0:
            raise ValueError("layout size must be non-negative")
        if len(pivot) != 2 or not all(isfinite(v) and 0 <= v <= 1 for v in pivot):
            raise ValueError("pivot must contain two fractions in [0, 1]")
        return cls(
            (ax, ay, ax, ay),
            (
                dx - width * pivot[0],
                dy - height * pivot[1],
                dx + width * (1 - pivot[0]),
                dy + height * (1 - pivot[1]),
            ),
        )

    @classmethod
    def stretch(
        cls, left: float = 0, top: float = 0, right: float = 0, bottom: float = 0
    ) -> Layout:
        return cls((0, 0, 1, 1), (left, top, -right, -bottom))

    def resolve(self, parent: Rect) -> Rect:
        left_anchor, top_anchor, right_anchor, bottom_anchor = self.anchors
        x0, y0, x1, y1 = self.offsets
        x = parent.x + left_anchor * parent.width + x0
        y = parent.y + top_anchor * parent.height + y0
        right = parent.x + right_anchor * parent.width + x1
        bottom = parent.y + bottom_anchor * parent.height + y1
        return Rect(x, y, max(0, right - x), max(0, bottom - y))

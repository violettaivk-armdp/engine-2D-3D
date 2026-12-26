"""Retained-mode vector UI backed by the shared TrueVV vector core."""

from .document import Capture, UIDocument, UIEvent
from .font import GLYPHS, fit_text, measure_text
from .geometry import Layout, Rect
from .input import UIInputRouter
from .rendering import DEFAULT_PALETTE, VectorUIRenderer
from .widgets import Button, Label, Panel, ProgressBar, Style, VirtualStick, Widget

__all__ = [
    "Button", "Capture", "DEFAULT_PALETTE", "GLYPHS", "Label", "Layout",
    "Panel", "ProgressBar", "Rect", "Style", "UIDocument", "UIEvent",
    "UIInputRouter", "VectorUIRenderer", "VirtualStick", "Widget",
    "fit_text", "measure_text",
]

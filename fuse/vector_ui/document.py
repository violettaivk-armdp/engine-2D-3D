"""Backend-neutral UI layout, modal routing, focus and pointer capture."""

from __future__ import annotations

from dataclasses import dataclass

from .geometry import Rect
from .widgets import VirtualStick, Widget


@dataclass(frozen=True, slots=True)
class UIEvent:
    kind: str
    target: str
    pointer_id: int | None = None
    x: float = 0
    y: float = 0


@dataclass(frozen=True, slots=True)
class Capture:
    target: str
    x: float
    y: float


class UIDocument:
    """One tree and input scope, in logical pixels.

    Use begin_frame once before dispatch. Down events capture until release,
    even when the pointer leaves its target. Regular buttons click on release
    inside, action buttons opt into press activation. A modal scope blocks all
    background targets. Changing modal scope or viewport cancels captures.

    Structural or content changes set ``_dirty`` so the vector renderer can
    invalidate its batch cache. Interaction state (hover/press/focus/stick)
    is sampled every build and does not require an explicit mark.
    """

    def __init__(self, root: Widget) -> None:
        self.root = root
        self.nodes: dict[str, Widget] = {}
        self.captures: dict[int, Capture] = {}
        self.events: list[UIEvent] = []
        self.pressed: set[str] = set()
        self.clicked: set[str] = set()
        self.hovered: str | None = None
        self.focused: str | None = None
        self._modal: str | None = None
        self.viewport = Rect()
        self._dirty = True
        self.reindex()

    def mark_dirty(self) -> None:
        """Invalidate the retained vector batch cache (layout/content/style)."""
        self._dirty = True

    def reindex(self) -> None:
        nodes = {}
        for node in self.root.walk():
            if node.id in nodes:
                raise ValueError(f"duplicate UI id: {node.id}")
            nodes[node.id] = node
        self.nodes = nodes
        self._dirty = True
        if self._modal is not None and self._modal not in nodes:
            self.set_modal(None)
        self._prune()

    def __getitem__(self, widget_id: str) -> Widget:
        return self.nodes[widget_id]

    @property
    def modal(self) -> str | None:
        return self._modal

    def set_modal(self, widget_id: str | None) -> None:
        if widget_id is not None and widget_id not in self.nodes:
            raise KeyError(widget_id)
        if widget_id != self._modal:
            self.cancel_all()
            self.focused = None
            self._modal = widget_id
            self._dirty = True

    def layout(self, width: float, height: float) -> None:
        viewport = Rect(0, 0, max(0, width), max(0, height))
        if self.viewport != viewport:
            self.cancel_all()
            self._dirty = True
        self.viewport = viewport
        self.root.rect = self.root.layout.resolve(viewport)

        def arrange(node: Widget) -> None:
            for child in node.children:
                child.rect = child.layout.resolve(node.rect)
                arrange(child)

        arrange(self.root)
        self._prune()
        self._dirty = True

    def active(self, node: Widget, *, require_enabled: bool = True) -> bool:
        current: Widget | None = node
        in_scope = self._modal is None
        while current is not None:
            if not current.visible or (require_enabled and not current.enabled):
                return False
            if current.id == self._modal:
                in_scope = True
            current = current.parent
        return in_scope

    def visible_nodes(self):
        def visit(node: Widget):
            if node.visible:
                yield node
                for child in node.children:
                    yield from visit(child)

        return visit(self.root)

    def hit_test(self, x: float, y: float) -> Widget | None:
        if not self.viewport.contains(x, y):
            return None
        for node in reversed(tuple(self.visible_nodes())):
            blocks = node.interactive or node.style.background is not None
            if blocks and self.active(node, require_enabled=False) and node.contains(x, y):
                return node
        return None

    def begin_frame(self) -> None:
        self.events.clear()
        self.pressed.clear()
        self.clicked.clear()
        self._prune()

    @property
    def held(self) -> set[str]:
        return {c.target for c in self.captures.values()}

    def pointer_down(self, pointer_id: int, x: float, y: float) -> bool:
        self._prune()
        if pointer_id in self.captures:
            return True
        node = self.hit_test(x, y)
        if node is None:
            return self._modal is not None
        if not node.interactive or not self.active(node):
            return True
        if node.exclusive and node.id in self.held:
            return True
        self.captures[pointer_id] = Capture(node.id, x, y)
        self.pressed.add(node.id)
        if node.focusable:
            self.focused = node.id
        self.events.append(UIEvent("press", node.id, pointer_id, x, y))
        if node.activate_on_press:
            self.clicked.add(node.id)
            self.events.append(UIEvent("click", node.id, pointer_id, x, y))
        return True

    def pointer_move(self, pointer_id: int, x: float, y: float) -> bool:
        self._prune()
        capture = self.captures.get(pointer_id)
        if capture is not None:
            self.captures[pointer_id] = Capture(capture.target, x, y)
            self.events.append(UIEvent("drag", capture.target, pointer_id, x, y))
            return True
        node = self.hit_test(x, y)
        self.hovered = node.id if node else None
        return node is not None or self._modal is not None

    def pointer_up(self, pointer_id: int, x: float | None = None, y: float | None = None) -> bool:
        self._prune()
        capture = self.captures.pop(pointer_id, None)
        if capture is None:
            return self._modal is not None
        px = capture.x if x is None else x
        py = capture.y if y is None else y
        node = self.nodes[capture.target]
        self.events.append(UIEvent("release", node.id, pointer_id, px, py))
        if not node.activate_on_press and node.contains(px, py):
            self.clicked.add(node.id)
            self.events.append(UIEvent("click", node.id, pointer_id, px, py))
        return True

    def cancel_all(self) -> None:
        for pid, capture in self.captures.items():
            self.events.append(UIEvent("cancel", capture.target, pid))
        self.captures.clear()
        self.pressed.clear()
        self.clicked.clear()
        self.hovered = None

    def _prune(self) -> None:
        for pid, capture in tuple(self.captures.items()):
            node = self.nodes.get(capture.target)
            if node is None or not self.active(node):
                del self.captures[pid]
                self.events.append(UIEvent("cancel", capture.target, pid))
        if self.focused is not None:
            node = self.nodes.get(self.focused)
            if node is None or not self.active(node):
                self.focused = None

    def focus_next(self, reverse: bool = False) -> str | None:
        candidates = [n.id for n in self.visible_nodes() if n.focusable and self.active(n)]
        if not candidates:
            self.focused = None
        elif self.focused not in candidates:
            self.focused = candidates[-1 if reverse else 0]
        else:
            index = candidates.index(self.focused) + (-1 if reverse else 1)
            self.focused = candidates[index % len(candidates)]
        return self.focused

    def key_down(self, key: str, *, shift: bool = False) -> bool:
        self._prune()
        if key == "tab":
            self.focus_next(shift)
            return True
        if key in {"enter", "return", "space"} and self.focused is not None:
            self.clicked.add(self.focused)
            self.events.append(UIEvent("click", self.focused))
            return True
        return False

    def stick_vector(self, widget_id: str) -> tuple[float, float]:
        node = self.nodes[widget_id]
        if not isinstance(node, VirtualStick):
            raise TypeError("stick_vector requires a VirtualStick")
        self._prune()
        for capture in self.captures.values():
            if capture.target == widget_id:
                return node.vector(capture.x, capture.y)
        return 0, 0

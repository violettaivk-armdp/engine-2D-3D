"""Pygame event adapter for the backend-neutral retained UI document."""

from __future__ import annotations


class UIInputRouter:
    """Route mouse, touch and keyboard events into one UIDocument.

    Coordinates are logical pixels. The host owns scaling and calls this once per
    event batch; no Pygame import is required until events are actually dispatched.
    """

    def __init__(self, document):
        self.document = document

    def handle_events(self, events, width: float, height: float):
        import pygame

        document = self.document
        document.layout(width, height)
        document.begin_frame()
        for event in events:
            kind = event.type
            if kind == pygame.WINDOWFOCUSLOST:
                document.cancel_all()
            elif kind == pygame.MOUSEMOTION:
                if not getattr(event, "touch", False):
                    document.pointer_move(-1, *event.pos)
            elif kind == pygame.MOUSEBUTTONDOWN:
                if event.button == 1 and not getattr(event, "touch", False):
                    document.pointer_down(-1, *event.pos)
            elif kind == pygame.MOUSEBUTTONUP:
                if event.button == 1 and not getattr(event, "touch", False):
                    document.pointer_up(-1, *event.pos)
            elif kind == pygame.FINGERDOWN:
                document.pointer_down(event.finger_id, event.x * width, event.y * height)
            elif kind == pygame.FINGERMOTION:
                document.pointer_move(event.finger_id, event.x * width, event.y * height)
            elif kind == pygame.FINGERUP:
                document.pointer_up(event.finger_id, event.x * width, event.y * height)
            elif kind == pygame.KEYDOWN:
                key = pygame.key.name(event.key)
                if key in {"tab", "return", "enter", "space"}:
                    document.key_down(
                        key,
                        shift=bool(pygame.key.get_mods() & pygame.KMOD_SHIFT),
                    )
        return tuple(document.events)

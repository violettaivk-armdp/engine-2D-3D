"""Pygame-backed image file loader."""

from pathlib import Path
from typing import Any


class ImageLoader:
    resource_type = "image"

    def load(self, source: Path, metadata: dict[str, Any] | None = None):
        import pygame

        return pygame.image.load(str(source))

"""Pygame mixer audio file loader."""

from pathlib import Path
from typing import Any


class AudioLoader:
    resource_type = "audio"

    def load(self, source: Path, metadata: dict[str, Any] | None = None):
        import pygame

        if not pygame.mixer.get_init():
            raise RuntimeError("Pygame mixer must be initialized before loading audio")
        return pygame.mixer.Sound(str(source))

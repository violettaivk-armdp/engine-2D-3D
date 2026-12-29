"""Pygame font file loader."""

from pathlib import Path
from typing import Any


class FontLoader:
    resource_type = "font"

    def load(self, source: Path, metadata: dict[str, Any] | None = None):
        import pygame

        metadata = metadata or {}
        size = metadata.get("size", 16)
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise ValueError("Font size must be a positive integer")

        if not pygame.font.get_init():
            pygame.font.init()

        font = pygame.font.Font(str(source), size)
        for option, setter_name in (
            ("bold", "set_bold"),
            ("italic", "set_italic"),
            ("underline", "set_underline"),
        ):
            value = metadata.get(option, False)
            if not isinstance(value, bool):
                raise ValueError(f"Font option {option!r} must be a boolean")
            if value:
                getattr(font, setter_name)(True)
        return font

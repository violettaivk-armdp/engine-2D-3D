"""Pygame-backed image decoder; projects consume the neutral ImageData value."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class ImageData:
    width: int
    height: int
    pixels: bytes
    pixel_format: str = "RGB"

    def __post_init__(self):
        if self.width <= 0 or self.height <= 0:
            raise ValueError("Image dimensions must be positive")
        if self.pixel_format != "RGB":
            raise ValueError("ImageData currently requires RGB pixels")
        if len(self.pixels) != self.width * self.height * 3:
            raise ValueError("RGB byte count does not match image dimensions")


class ImageLoader:
    resource_type = "image"

    def load(self, source: Path, metadata: dict[str, Any] | None = None) -> ImageData:
        import pygame

        surface = pygame.image.load(str(source)).convert(24)
        width, height = surface.get_size()
        return ImageData(width, height, pygame.image.tostring(surface, "RGB"))

from dataclasses import dataclass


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


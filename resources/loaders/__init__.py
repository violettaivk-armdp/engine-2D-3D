"""Built-in format loaders and their registry factory."""

from resources.core import LoaderRegistry

from .audio_loader import AudioLoader
from .binary_loader import BinaryLoader
from .font_loader import FontLoader
from .image_loader import ImageLoader
from .json_loader import JsonLoader


def register_default_loaders(registry: LoaderRegistry | None = None) -> LoaderRegistry:
    registry = registry or LoaderRegistry()
    for loader in (
        ImageLoader(),
        AudioLoader(),
        JsonLoader(),
        BinaryLoader(),
        FontLoader(),
    ):
        registry.register(loader)
    return registry


__all__ = [
    "LoaderRegistry",
    "AudioLoader",
    "BinaryLoader",
    "FontLoader",
    "ImageLoader",
    "JsonLoader",
    "register_default_loaders",
]

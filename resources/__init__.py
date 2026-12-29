"""Project resource systems."""

from .core import (
    AssetEntry, AssetManifest, AssetResolver, AssetValidator,
    Resource, ResourceDefinition, ResourceHandle, AssetId,
    ResourceLoader, ResourceManager, ResourceRegistry, ResourceState,
    LoaderRegistry, ValidationIssue, ValidationReport,
)
from .loaders import (
    AudioLoader, BinaryLoader, FontLoader, ImageLoader, JsonLoader,
    register_default_loaders,
)

__all__ = [
    "AssetEntry", "AssetManifest", "AssetResolver", "AssetValidator",
    "Resource", "ResourceDefinition", "ResourceHandle", "AssetId",
    "ResourceLoader", "ResourceManager", "ResourceRegistry", "ResourceState",
    "LoaderRegistry", "ValidationIssue", "ValidationReport",
    "AudioLoader", "BinaryLoader", "FontLoader", "ImageLoader", "JsonLoader",
    "register_default_loaders",
]

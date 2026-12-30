"""Public contracts for the engine Content Pipeline."""

from .asset_manifest import AssetEntry, AssetManifest
from .asset_resolver import AssetResolver
from .asset_validation import AssetValidator, ValidationIssue, ValidationReport
from .resource import Resource, ResourceRecord, ResourceState
from .resource_handle import ResourceHandle
from .asset_id import AssetId
from .resource_loader import LoaderRegistry, ResourceLoader
from .resource_manager import ResourceManager
from .resource_registry import ResourceDefinition, ResourceRegistry
from .image_data import ImageData

__all__ = [
    "AssetEntry", "AssetManifest", "AssetResolver", "AssetValidator",
    "ValidationIssue", "ValidationReport", "Resource", "ResourceRecord",
    "ResourceState", "ResourceHandle", "AssetId", "LoaderRegistry",
    "ResourceLoader", "ResourceManager", "ResourceDefinition", "ResourceRegistry",
]

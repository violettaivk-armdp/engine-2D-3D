"""End-to-end tests for the Content Pipeline contracts."""

import tempfile
import unittest
from pathlib import Path

from resources.core import (
    AssetEntry, AssetManifest, AssetResolver, AssetValidator,
    LoaderRegistry, ResourceDefinition, AssetId, ResourceManager,
    ResourceState,
)


class TextLoader:
    resource_type = "text"

    def load(self, source, metadata=None):
        return source.read_text(encoding="utf-8")


class ResourcePipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "base.txt").write_text("base", encoding="utf-8")
        (self.root / "derived.txt").write_text("derived", encoding="utf-8")
        self.resolver = AssetResolver(self.root)
        self.loaders = LoaderRegistry()
        self.loaders.register(TextLoader())
        self.manager = ResourceManager(self.resolver, loaders=self.loaders)

    def tearDown(self):
        self.manager.close()
        self.temp.cleanup()

    def test_asset_id_round_trip_and_manifest_serialization(self):
        asset_id = AssetId("scene", "background")
        entry = AssetEntry(asset_id, "base.txt", "text")
        manifest = AssetManifest(assets=[entry])
        restored = AssetManifest.from_dict(manifest.to_dict())
        self.assertEqual(restored.get(asset_id), entry)
        self.assertEqual(str(AssetId.parse(str(asset_id))), "scene:background")

    def test_load_handle_release_and_stale_generation(self):
        resource_id = AssetId("asset", "base")
        self.manager.register(ResourceDefinition(resource_id, "base.txt", "text"))
        first = self.manager.load(resource_id)
        second = self.manager.load(resource_id)
        self.assertEqual(first.value, "base")
        self.assertFalse(first.release())
        self.assertTrue(second.is_valid)
        self.assertTrue(second.release())
        self.assertFalse(second.is_valid)
        with self.assertRaises(RuntimeError):
            _ = second.value

    def test_stale_handle_cannot_release_reloaded_generation(self):
        asset_id = AssetId("asset", "generation")
        self.manager.register(ResourceDefinition(asset_id, "base.txt", "text"))

        old_handle = self.manager.load(asset_id)
        old_object_id = old_handle.object_id
        self.assertTrue(self.manager.unload(asset_id, force=True))

        new_handle = self.manager.load(asset_id)
        new_object_id = new_handle.object_id
        self.assertNotEqual(old_object_id, new_object_id)

        self.assertFalse(old_handle.release())
        self.assertTrue(new_handle.is_valid)
        self.assertEqual(new_handle.value, "base")
        self.assertEqual(new_handle.object_id, new_object_id)

        self.assertTrue(new_handle.release())
        self.assertEqual(self.manager.state_of(asset_id), ResourceState.UNLOADED)

    def test_handle_release_is_idempotent(self):
        asset_id = AssetId("asset", "release-once")
        self.manager.register(ResourceDefinition(asset_id, "base.txt", "text"))
        handle = self.manager.load(asset_id)

        self.assertTrue(handle.release())
        self.assertFalse(handle.release())
        self.assertEqual(self.manager.state_of(asset_id), ResourceState.UNLOADED)

    def test_dependencies_load_before_owner_and_release_with_owner(self):
        base_id = AssetId("asset", "base")
        derived_id = AssetId("asset", "derived")
        manifest = AssetManifest(assets=[
            AssetEntry(base_id, "base.txt", "text"),
            AssetEntry(derived_id, "derived.txt", "text", (base_id,)),
        ])
        self.manager.register_manifest(manifest)
        handle = self.manager.load(derived_id)
        self.assertEqual(handle.value, "derived")
        self.assertEqual(self.manager.get(base_id), "base")
        handle.release()
        self.assertEqual(self.manager.state_of(base_id), ResourceState.UNLOADED)

    def test_manifest_validator_detects_missing_files_and_dependencies(self):
        entry = AssetEntry(
            AssetId("asset", "broken"), "absent.txt", "unsupported",
            (AssetId("asset", "missing"),),
        )
        report = AssetValidator().validate(
            AssetManifest(assets=[entry]), self.resolver,
            supported_types={"text"},
        )
        codes = {issue.code for issue in report.issues}
        self.assertTrue({"missing_source", "missing_dependency", "unsupported_type"} <= codes)

    def test_resolver_rejects_paths_outside_project_root(self):
        with self.assertRaises(ValueError):
            self.resolver.resolve("../outside.txt")

    def test_dependency_cycle_is_rejected_at_load(self):
        first = AssetId("asset", "first")
        second = AssetId("asset", "second")
        self.manager.register(ResourceDefinition(first, "base.txt", "text", dependencies=(second,)))
        self.manager.register(ResourceDefinition(second, "derived.txt", "text", dependencies=(first,)))
        with self.assertRaisesRegex(RuntimeError, "Cyclic resource dependency"):
            self.manager.load(first)


if __name__ == "__main__":
    unittest.main()

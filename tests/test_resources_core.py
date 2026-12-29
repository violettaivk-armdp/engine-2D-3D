"""End-to-end tests for the Content Pipeline contracts."""

import tempfile
import unittest
from pathlib import Path

from resources.core import (
    AssetEntry, AssetManifest, AssetResolver, AssetValidator,
    LoaderRegistry, ResourceDefinition, AssetId, ResourceManager,
    ResourceState, ResourceRegistry,
)


class TextLoader:
    resource_type = "text"

    def load(self, source, metadata=None):
        return source.read_text(encoding="utf-8")


class ControlledResource:
    def __init__(self, *, fail_unload_once=False):
        self.fail_unload_once = fail_unload_once

    def unload(self):
        if self.fail_unload_once:
            self.fail_unload_once = False
            raise RuntimeError("backend unload failed")


class ControlledLoader:
    resource_type = "controlled"

    def load(self, source, metadata=None):
        metadata = metadata or {}
        if metadata.get("fail_load"):
            raise RuntimeError("loader failed")
        return ControlledResource(
            fail_unload_once=metadata.get("fail_unload_once", False))


class ResourcePipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "base.txt").write_text("base", encoding="utf-8")
        (self.root / "derived.txt").write_text("derived", encoding="utf-8")
        self.resolver = AssetResolver(self.root)
        self.loaders = LoaderRegistry()
        self.loaders.register(TextLoader())
        self.loaders.register(ControlledLoader())
        self.manager = ResourceManager(self.resolver, loaders=self.loaders)

    def tearDown(self):
        self.manager.close()
        self.temp.cleanup()

    def test_manager_preserves_injected_empty_registries(self):
        registry = ResourceRegistry()
        loaders = LoaderRegistry()
        manager = ResourceManager(self.resolver, registry=registry, loaders=loaders)
        try:
            self.assertIs(manager.registry, registry)
            self.assertIs(manager.loaders, loaders)
        finally:
            manager.close()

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

    def test_dependencies_have_internal_leases_and_shared_owners(self):
        base_id = AssetId("asset", "base")
        first_id = AssetId("asset", "first")
        second_id = AssetId("asset", "second")
        self.manager.register_manifest(AssetManifest(assets=[
            AssetEntry(base_id, "base.txt", "text"),
            AssetEntry(first_id, "derived.txt", "text", (base_id,)),
            AssetEntry(second_id, "derived.txt", "text", (base_id,)),
        ]))
        first = self.manager.load(first_id)
        second = self.manager.load(second_id)
        self.assertEqual(self.manager.ownership_of(base_id), (0, 2))
        self.assertEqual(set(self.manager.dependents_of(base_id)), {first_id, second_id})
        self.assertFalse(self.manager.unload(base_id, force=True))
        first.release()
        self.assertEqual(self.manager.state_of(base_id), ResourceState.LOADED)
        second.release()
        self.assertEqual(self.manager.state_of(base_id), ResourceState.UNLOADED)

    def test_external_dependency_lease_survives_parent_unload(self):
        base_id = AssetId("asset", "base")
        derived_id = AssetId("asset", "derived")
        self.manager.register_manifest(AssetManifest(assets=[
            AssetEntry(base_id, "base.txt", "text"),
            AssetEntry(derived_id, "derived.txt", "text", (base_id,)),
        ]))
        base_handle = self.manager.load(base_id)
        derived_handle = self.manager.load(derived_id)
        derived_handle.release()
        self.assertTrue(base_handle.is_valid)
        self.assertEqual(self.manager.ownership_of(base_id), (1, 0))
        base_handle.release()
        self.assertEqual(self.manager.state_of(base_id), ResourceState.UNLOADED)

    def test_replace_rejects_resource_used_by_loaded_parent(self):
        base_id = AssetId("asset", "base")
        derived_id = AssetId("asset", "derived")
        self.manager.register_manifest(AssetManifest(assets=[
            AssetEntry(base_id, "base.txt", "text"),
            AssetEntry(derived_id, "derived.txt", "text", (base_id,)),
        ]))
        parent = self.manager.load(derived_id)
        with self.assertRaisesRegex(RuntimeError, "loaded dependents"):
            self.manager.register(
                ResourceDefinition(base_id, "derived.txt", "text"), replace=True)
        self.assertEqual(self.manager.get(base_id), "base")
        parent.release()

    def test_manifest_registration_is_atomic_on_validation_error(self):
        existing = AssetId("asset", "existing")
        new_id = AssetId("asset", "new")
        missing = AssetId("asset", "missing")
        self.manager.register(ResourceDefinition(existing, "base.txt", "text"))
        manifest = AssetManifest(assets=[
            AssetEntry(new_id, "derived.txt", "text"),
            AssetEntry(AssetId("asset", "broken"), "base.txt", "text", (missing,)),
        ])
        with self.assertRaisesRegex(KeyError, "Unknown dependency"):
            self.manager.register_manifest(manifest)
        self.assertFalse(self.manager.registry.contains(new_id))
        self.assertTrue(self.manager.registry.contains(existing))

    def test_manifest_registration_is_atomic_on_duplicate_or_replace_conflict(self):
        existing = AssetId("asset", "existing")
        added = AssetId("asset", "added")
        self.manager.register(ResourceDefinition(existing, "base.txt", "text"))
        manifest = AssetManifest(assets=[
            AssetEntry(added, "derived.txt", "text"),
            AssetEntry(existing, "base.txt", "text"),
        ])
        with self.assertRaises(ValueError):
            self.manager.register_manifest(manifest)
        self.assertFalse(self.manager.registry.contains(added))


    def test_failed_parent_unload_keeps_parent_and_dependencies_retryable(self):
        dependency_id = AssetId("asset", "dependency")
        parent_id = AssetId("asset", "parent")
        self.manager.register_manifest(AssetManifest(assets=[
            AssetEntry(dependency_id, "base.txt", "controlled"),
            AssetEntry(parent_id, "derived.txt", "controlled", (dependency_id,),
                       {"fail_unload_once": True}),
        ]))
        parent = self.manager.load(parent_id)
        with self.assertRaisesRegex(RuntimeError, "backend unload failed"):
            parent.release()
        self.assertTrue(parent.is_valid)
        self.assertEqual(self.manager.state_of(parent_id), ResourceState.LOADED)
        self.assertEqual(self.manager.ownership_of(parent_id), (1, 0))
        self.assertEqual(self.manager.ownership_of(dependency_id), (0, 1))
        self.assertEqual(self.manager.dependents_of(dependency_id), (parent_id,))
        self.assertTrue(parent.release())
        self.assertEqual(self.manager.state_of(parent_id), ResourceState.UNLOADED)
        self.assertEqual(self.manager.state_of(dependency_id), ResourceState.UNLOADED)

    def test_failed_load_rolls_back_dependencies_and_preserves_cleanup_failure(self):
        dependency_id = AssetId("asset", "rollback-dependency")
        parent_id = AssetId("asset", "rollback-parent")
        self.manager.register_manifest(AssetManifest(assets=[
            AssetEntry(dependency_id, "base.txt", "controlled",
                       metadata={"fail_unload_once": True}),
            AssetEntry(parent_id, "derived.txt", "controlled", (dependency_id,),
                       {"fail_load": True}),
        ]))
        with self.assertRaises(ExceptionGroup) as caught:
            self.manager.load(parent_id)
        self.assertEqual(len(caught.exception.exceptions), 2)
        self.assertEqual(self.manager.state_of(parent_id), ResourceState.FAILED)
        self.assertEqual(self.manager.state_of(dependency_id), ResourceState.LOADED)
        self.assertEqual(self.manager.ownership_of(dependency_id), (0, 0))
        self.assertEqual(self.manager.dependents_of(dependency_id), ())
        self.assertTrue(self.manager.unload(dependency_id, force=True))
        self.assertEqual(self.manager.state_of(dependency_id), ResourceState.UNLOADED)

    def test_unload_all_continues_after_backend_failure_and_can_retry(self):
        failing_id = AssetId("asset", "unload-fails-once")
        normal_id = AssetId("asset", "unload-normal")
        self.manager.register(ResourceDefinition(
            failing_id, "base.txt", "controlled",
            metadata={"fail_unload_once": True}))
        self.manager.register(ResourceDefinition(normal_id, "derived.txt", "controlled"))
        failing = self.manager.load(failing_id)
        normal = self.manager.load(normal_id)
        with self.assertRaises(ExceptionGroup):
            self.manager.unload_all()
        self.assertEqual(self.manager.state_of(failing_id), ResourceState.LOADED)
        self.assertEqual(self.manager.state_of(normal_id), ResourceState.UNLOADED)
        self.assertFalse(normal.is_valid)
        self.assertTrue(failing.is_valid)
        self.assertTrue(self.manager.unload(failing_id, force=True))
        self.assertEqual(self.manager.state_of(failing_id), ResourceState.UNLOADED)

    def test_parent_unload_reports_dependency_failure_without_restoring_dead_lease(self):
        dependency_id = AssetId("asset", "dependency-cleanup-fails")
        parent_id = AssetId("asset", "parent-cleanup")
        self.manager.register_manifest(AssetManifest(assets=[
            AssetEntry(dependency_id, "base.txt", "controlled",
                       metadata={"fail_unload_once": True}),
            AssetEntry(parent_id, "derived.txt", "controlled", (dependency_id,)),
        ]))
        parent = self.manager.load(parent_id)
        with self.assertRaises(ExceptionGroup):
            parent.release()
        self.assertFalse(parent.is_valid)
        self.assertEqual(self.manager.state_of(parent_id), ResourceState.UNLOADED)
        self.assertEqual(self.manager.state_of(dependency_id), ResourceState.LOADED)
        self.assertEqual(self.manager.ownership_of(dependency_id), (0, 0))
        self.assertTrue(self.manager.unload(dependency_id, force=True))


    def test_close_can_be_retried_after_backend_unload_failure(self):
        asset_id = AssetId("asset", "close-retry")
        self.manager.register(ResourceDefinition(
            asset_id, "base.txt", "controlled",
            metadata={"fail_unload_once": True}))
        handle = self.manager.load(asset_id)
        with self.assertRaises(ExceptionGroup):
            self.manager.close()
        self.assertTrue(handle.is_valid)
        self.assertTrue(self.manager.unload(asset_id, force=True))
        self.assertEqual(self.manager.state_of(asset_id), ResourceState.UNLOADED)
        self.manager.close()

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

    def test_single_registration_rejects_unknown_dependency_atomically(self):
        asset_id = AssetId("asset", "orphan")
        missing_id = AssetId("asset", "missing")
        definition = ResourceDefinition(
            asset_id, "base.txt", "text", dependencies=(missing_id,))

        with self.assertRaisesRegex(KeyError, "Unknown dependency"):
            self.manager.register(definition)

        self.assertFalse(self.manager.registry.contains(asset_id))

    def test_single_registration_rejects_dependency_cycle_atomically(self):
        first = AssetId("asset", "first")
        second = AssetId("asset", "second")
        self.manager.register(ResourceDefinition(second, "derived.txt", "text"))
        self.manager.register(ResourceDefinition(
            first, "base.txt", "text", dependencies=(second,)))

        with self.assertRaisesRegex(ValueError, "Resource dependency cycle"):
            self.manager.register(ResourceDefinition(
                second, "derived.txt", "text", dependencies=(first,)),
                replace=True)

        self.assertEqual(self.manager.registry.get(second).dependencies, ())
        self.assertEqual(self.manager.registry.get(first).dependencies, (second,))

    def test_manifest_registration_rejects_dependency_cycle_atomically(self):
        first = AssetId("asset", "manifest-first")
        second = AssetId("asset", "manifest-second")
        manifest = AssetManifest(assets=[
            AssetEntry(first, "base.txt", "text", (second,)),
            AssetEntry(second, "derived.txt", "text", (first,)),
        ])

        with self.assertRaisesRegex(ValueError, "Resource dependency cycle"):
            self.manager.register_manifest(manifest)

        self.assertFalse(self.manager.registry.contains(first))
        self.assertFalse(self.manager.registry.contains(second))

    def test_single_registration_accepts_existing_dependencies(self):
        dependency_id = AssetId("asset", "dependency")
        parent_id = AssetId("asset", "parent")
        self.manager.register(ResourceDefinition(
            dependency_id, "base.txt", "text"))
        self.manager.register(ResourceDefinition(
            parent_id, "derived.txt", "text", dependencies=(dependency_id,)))

        handle = self.manager.load(parent_id)
        self.assertEqual(handle.value, "derived")
        self.assertEqual(self.manager.dependencies_of(parent_id), (dependency_id,))
        handle.release()


if __name__ == "__main__":
    unittest.main()

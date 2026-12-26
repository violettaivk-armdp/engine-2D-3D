import unittest

from fuse.vector_core import (
    Affine2D, ClosePath, CubicTo, LineTo, MoveTo, Vector2, VectorAsset,
    VectorBatchRenderer, VectorFill, VectorInstance, VectorPath, VectorRenderBatch,
    dumps_asset, loads_asset, organic_blob_asset, star_asset,
)


class _RecordingDriver:
    def __init__(self):
        self.drawn = []
        self.destroyed = []
        self.created = []

    def create_vector_asset(self, asset, packed_segments):
        handle = (asset.asset_id, len(packed_segments))
        self.created.append(handle)
        return handle

    def destroy_vector_asset(self, resource):
        self.destroyed.append(resource)

    def draw_vector_group(self, resource, instances):
        self.drawn.append((resource[0], tuple(item.asset_id for item in instances)))


class VectorGeometryTests(unittest.TestCase):
    def test_cubic_bounds_are_analytic_and_keep_authored_curve(self):
        path = VectorPath((
            MoveTo(Vector2(0, 0)),
            CubicTo(Vector2(0, 10), Vector2(10, 10), Vector2(10, 0)),
        ))
        self.assertAlmostEqual(path.bounds.max_y, 7.5)
        transformed = Affine2D.translation(3, -2).transform_path(path)
        self.assertIsInstance(transformed.commands[1], CubicTo)
        self.assertEqual(transformed.commands[1].control1, Vector2(3, 8))

    def test_vector_asset_json_roundtrip_preserves_curve_commands(self):
        asset = VectorAsset(
            "test.curve",
            VectorPath((
                MoveTo(Vector2(0, 0)),
                CubicTo(Vector2(1, 3), Vector2(4, 3), Vector2(5, 0)),
                ClosePath(),
            )),
            VectorFill((0.2, 0.4, 0.8, 1.0)),
        )
        restored = loads_asset(dumps_asset(asset))
        self.assertEqual(restored, asset)
        self.assertIsInstance(restored.path.commands[1], CubicTo)

    def test_procedural_generators_are_deterministic_and_isolated(self):
        first = organic_blob_asset(seed=17)
        second = organic_blob_asset(seed=17)
        third = organic_blob_asset(seed=18)
        self.assertEqual(first.path, second.path)
        self.assertNotEqual(first.path, third.path)
        self.assertEqual(star_asset(points=7).path.commands[-1], ClosePath())

    def test_batch_renderer_preserves_layer_and_painter_order(self):
        driver = _RecordingDriver()
        renderer = VectorBatchRenderer(driver)
        a = star_asset(asset_id="a")
        b = star_asset(asset_id="b", points=6)
        renderer.register_asset(a)
        renderer.register_asset(b)
        batch = VectorRenderBatch((
            VectorInstance("a", layer=2),
            VectorInstance("b", layer=1),
            VectorInstance("a", layer=3),
            VectorInstance("b", layer=4, opacity=0.0),
        ))
        stats = renderer.render(batch)
        self.assertEqual([name for name, _ in driver.drawn], ["b", "a", "a"])
        self.assertEqual(stats.instances, 4)
        self.assertEqual(stats.draw_calls, 3)
        renderer.context_lost()
        renderer.context_restored()
        self.assertEqual(len(driver.created), 4)
        renderer.close()
        self.assertEqual(len(driver.destroyed), 2)


if __name__ == "__main__":
    unittest.main()

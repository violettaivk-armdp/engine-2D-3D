from fuse.project import new_project, validate
from fuse.platform import Input
from fuse.runtime import Game
from fuse.vector_core.assets import VectorAsset, VectorFill
from fuse.vector_core.asset_store import VectorAssetStore
from fuse.vector_core.batch_renderer import VectorBatchRenderer
from fuse.vector_core.path import ClosePath, LineTo, MoveTo, VectorPath
from fuse.vector_core.primitives import Vector2
from fuse.vector_core.scene import VectorSceneBridge
from fuse.world import Instance


class RecordingRenderer:
    def __init__(self):
        self.events = []

    def view(self, *args):
        self.events.append(("view", args))

    def draw_vector_batch(self, assets, batch, **kwargs):
        self.events.append(("vector", tuple(asset.asset_id for asset in assets), batch))

    def flush(self):
        self.events.append(("flush",))

    def text(self, *args):
        self.events.append(("text", args))

    def image(self, path):
        self.events.append(("image", path))
        return None

    def quad(self, *args):
        self.events.append(("quad", args))


def _project():
    project = new_project()
    project["types"] = {
        "box": {"w": 40, "h": 20, "shape": "rect", "color": [255, 0, 0]},
        "ball": {"w": 20, "h": 20, "shape": "circle", "color": [0, 255, 0]},
        "caption": {"w": 100, "h": 20, "shape": "text", "text": "READY"},
    }
    return project


def test_world_primitives_resolve_to_cached_vector_assets():
    project = validate(_project())
    bridge = VectorSceneBridge(project.get("vector_library"))
    box = Instance("box", project["types"]["box"], 20, 30)
    ball = Instance("ball", project["types"]["ball"], 40, 50)

    first = bridge.asset_for(box)
    assert first is bridge.asset_for(box)
    assert first.asset_id.startswith("world.rect.")
    assert bridge.asset_for(ball).asset_id.startswith("world.circle.")
    assert first.fill.color == (1.0, 0.0, 0.0, 1.0)


def test_vector_instances_apply_world_transform_and_camera_offset():
    project = validate(_project())
    bridge = VectorSceneBridge()
    instance = Instance("box", project["types"]["box"], 120, 90)
    instance.angle = 0.5
    asset = bridge.asset_for(instance)

    vector_instance = bridge._instance(asset, instance, (20, 10), 7)
    assert vector_instance.layer == 7
    assert vector_instance.transform.tx == 100
    assert vector_instance.transform.ty == 80


def test_project_vector_library_resolves_type_asset_references():
    path = VectorPath((
        MoveTo(Vector2(0, 0)),
        LineTo(Vector2(8, 0)),
        LineTo(Vector2(8, 8)),
        ClosePath(),
    ))
    asset = VectorAsset("hero.shape", path, VectorFill((1, 1, 1, 1)))
    store = VectorAssetStore()
    store.add(asset)
    project = _project()
    project["vector_library"] = store.to_dict()
    project["types"]["box"]["vector_asset"] = "hero.shape"

    validated = validate(project)
    bridge = VectorSceneBridge(validated["vector_library"])
    instance = Instance("box", validated["types"]["box"], 10, 10)
    resolved = bridge.asset_for(instance)
    assert resolved.path == asset.path
    assert resolved.fill == asset.fill
    assert resolved.asset_id.startswith("hero.shape.")


def test_scene_draw_keeps_vector_and_legacy_text_painter_order():
    project = validate(_project())
    bridge = VectorSceneBridge()
    renderer = RecordingRenderer()
    objects = (
        Instance("box", project["types"]["box"], 30, 40),
        Instance("caption", project["types"]["caption"], 60, 70),
        Instance("ball", project["types"]["ball"], 90, 100),
    )

    bridge.draw(renderer, project, objects, camera=(5, 10))

    kinds = [event[0] for event in renderer.events]
    assert kinds == ["vector", "flush", "text", "vector"]
    first_scene_batch = renderer.events[0][2]
    assert len(first_scene_batch.ordered) == 2
    assert first_scene_batch.ordered[1].transform.tx == 25
    assert first_scene_batch.ordered[1].transform.ty == 30


def test_missing_custom_asset_fails_before_gpu_submission():
    project = _project()
    project["types"]["box"]["vector_asset"] = "missing.asset"
    try:
        validate(project)
    except Exception as exc:
        assert "vector_asset" in str(exc)
    else:
        raise AssertionError("unknown project vector asset was accepted")



def test_game_draw_routes_the_live_world_through_vector_core():
    project = validate(_project())
    game = Game(project, Input())
    game.spawn("box", 120, 80)
    renderer = RecordingRenderer()

    game.draw(renderer, (0, 0, 960, 540))

    assert renderer.events[0][0] == "view"
    vector_events = [event for event in renderer.events if event[0] == "vector"]
    assert len(vector_events) == 1
    batch = vector_events[0][2]
    assert len(batch.ordered) == 2
    assert batch.ordered[1].asset_id.startswith("world.rect.")



def test_editor_camera_is_applied_once_to_vector_background_and_objects():
    project = validate(_project())
    bridge = VectorSceneBridge()
    renderer = RecordingRenderer()
    box = Instance("box", project["types"]["box"], 120, 90)

    bridge.draw(
        renderer, project, (box,), camera=(20, 10), size=(960, 540),
        background_origin=(20, 10), legacy_camera=(0, 0), legacy_view_origin=(20, 10),
    )

    batch = renderer.events[0][2].ordered
    assert batch[0].transform.tx == -20
    assert batch[0].transform.ty == -10
    assert batch[1].transform.tx == 100
    assert batch[1].transform.ty == 80


def test_frame_retention_releases_gpu_resources_for_removed_assets():
    project = validate(_project())
    bridge = VectorSceneBridge()
    first = bridge.asset_for(Instance("box", project["types"]["box"], 0, 0))
    second = bridge.asset_for(Instance("ball", project["types"]["ball"], 0, 0))

    class Driver:
        def __init__(self):
            self.destroyed = []

        def create_vector_asset(self, asset, packed_segments):
            return asset.asset_id

        def destroy_vector_asset(self, resource):
            self.destroyed.append(resource)

    driver = Driver()
    renderer = VectorBatchRenderer(driver)
    renderer.register_asset(first)
    renderer.register_asset(second)
    renderer.retain_assets({first.asset_id})

    assert set(renderer._assets) == {first.asset_id}
    assert driver.destroyed == [second.asset_id]

"""Сквозные проверки встроенных поведений без графического контекста."""
import math
import unittest

from fuse.platform import Input
from fuse.project import new_project, validate
from fuse.runtime import Game
from fuse.registry import ACTIONS, BEHAVIORS
from fuse.editor_model import EditorModel
from fuse.world import Grid, Instance


def make_game(types, instances, size=(960, 540), input_=None):
    data = new_project()
    data["size"] = list(size)
    data["types"] = types
    data["instances"] = instances
    return Game(validate(data), input_ or Input())


def thing(w=20, h=20, behaviors=None):
    return {
        "w": w, "h": h, "color": [200, 200, 200], "shape": "rect",
        "behaviors": behaviors or {}, "vars": {},
    }


def step(game, count):
    for _ in range(count):
        game.step()
        game.input.end_step()
    assert not game.runtime_errors, game.runtime_errors


class BuiltinBehaviors(unittest.TestCase):
    def test_eight_direction_normalizes_diagonal_speed(self):
        keys = Input()
        game = make_game(
            {"Player": thing(20, 20, {"eightdir": {"speed": 240, "directions": 8}})},
            [{"type": "Player", "x": 100, "y": 100}],
            input_=keys,
        )
        keys.held.update(("right", "down"))
        step(game, 60)
        player = game.objects["Player"][0]
        self.assertAlmostEqual(player.x - 100, player.y - 100, delta=0.1)
        self.assertAlmostEqual(player.x - 100, 240 / 2 ** 0.5, delta=1.0)

    def test_car_accelerates_and_steers(self):
        keys = Input()
        game = make_game(
            {"Car": thing(20, 12, {"car": {"acceleration": 240, "turn_speed": 120}})},
            [{"type": "Car", "x": 100, "y": 100}],
            input_=keys,
        )
        keys.held.update(("up", "right"))
        step(game, 60)
        car = game.objects["Car"][0]
        self.assertGreater(car.x, 150)
        self.assertGreater(car.angle, 0)

    def test_bullet_bounces_from_solid(self):
        game = make_game(
            {"Shot": thing(10, 10, {"bullet": {"speed": 300, "bounce": 1}}),
             "Wall": thing(20, 120, {"solid": {}})},
            [{"type": "Shot", "x": 100, "y": 100},
             {"type": "Wall", "x": 150, "y": 100}],
        )
        step(game, 20)
        shot = game.objects["Shot"][0]
        self.assertLess(shot.x, 140)
        self.assertGreater(abs(shot.angle), 90)

    def test_bullet_stops_when_bounce_is_disabled(self):
        game = make_game(
            {"Shot": thing(10, 10, {"bullet": {"speed": 300, "bounce": 0}}),
             "Wall": thing(20, 120, {"solid": {}})},
            [{"type": "Shot", "x": 100, "y": 100},
             {"type": "Wall", "x": 150, "y": 100}],
        )
        step(game, 20)
        shot = game.objects["Shot"][0]
        position = shot.x
        step(game, 10)
        self.assertEqual(shot.x, position)

    def test_bullet_uses_configured_initial_angle(self):
        game = make_game(
            {"Shot": thing(10, 10, {"bullet": {"speed": 120, "angle": 90}})},
            [{"type": "Shot", "x": 100, "y": 100}],
        )
        step(game, 30)
        shot = game.objects["Shot"][0]
        self.assertAlmostEqual(shot.x, 100, delta=0.1)
        self.assertGreater(shot.y, 150)

    def test_platform_lands_on_jumpthru_and_can_pass_up_through_it(self):
        game = make_game(
            {"Player": thing(20, 20, {"platform": {}}),
             "Floor": thing(300, 20, {"jumpthru": {}})},
            [{"type": "Player", "x": 100, "y": 100},
             {"type": "Floor", "x": 100, "y": 200}],
        )
        player = game.objects["Player"][0]
        step(game, 40)
        self.assertTrue(player.on_floor)
        self.assertAlmostEqual(player.y, 180, delta=0.1)

        player.y = 230
        player.vy = -240
        player.on_floor = False
        step(game, 1)
        self.assertLess(player.y, 230)

    def test_sine_moves_around_initial_position(self):
        game = make_game(
            {"Platform": thing(20, 20, {"sine": {"amplitude": 24, "period": 2, "axis": 1}})},
            [{"type": "Platform", "x": 100, "y": 100}],
        )
        step(game, 30)
        self.assertAlmostEqual(game.objects["Platform"][0].y, 124, delta=0.1)

    def test_wrap_moves_fully_outside_object_to_opposite_edge(self):
        game = make_game(
            {"Ship": thing(20, 20, {"wrap": {}})},
            [{"type": "Ship", "x": -21, "y": 100}],
            size=(300, 200),
        )
        step(game, 1)
        self.assertEqual(game.objects["Ship"][0].x, 310)

    def test_spatial_grid_tracks_moving_solid(self):
        spec = thing(20, 20, {"solid": {}})
        wall = Instance("Wall", spec, 100, 100)
        grid = Grid([wall])
        probe = Instance("Probe", thing(), 100, 100)
        self.assertIn(wall, grid.near(probe))
        wall.x = 240
        grid.update(wall)
        probe.x = 240
        self.assertIn(wall, grid.near(probe))
        probe.x = 100
        self.assertNotIn(wall, grid.near(probe))

    def test_behavior_exception_is_reported_without_stopping_game(self):
        def broken(rt, inst, props, solids):
            raise RuntimeError("behavior probe")

        previous = BEHAVIORS.get("broken_probe")
        BEHAVIORS["broken_probe"] = ("Проверка ошибки", {}, broken)
        try:
            game = make_game(
                {"Actor": thing(20, 20, {"broken_probe": {}})},
                [{"type": "Actor", "x": 100, "y": 100}],
            )
            game.step()
            self.assertEqual(game.frame, 1)
            self.assertEqual(game.runtime_errors["behavior:Actor:broken_probe"],
                             "RuntimeError: behavior probe")
            game.step()
            self.assertEqual(game.frame, 2)
        finally:
            if previous is None:
                BEHAVIORS.pop("broken_probe", None)
            else:
                BEHAVIORS["broken_probe"] = previous

    def test_attached_spawn_point_follows_parent_rotation(self):
        data = new_project()
        data["types"] = {
            "Muzzle": thing(4, 4, {"spawn_point": {}, "attached": {}}),
            "Player": thing(20, 20, {"car": {}}),
        }
        data["instances"] = [
            {"type": "Muzzle", "x": 100, "y": 100, "angle": 90},
            {"type": "Player", "x": 100, "y": 100, "angle": 90},
        ]
        data["rules"] = [{
            "id": "attach_muzzle", "when": {"op": "start", "args": []},
            "if": [], "do": [{"op": "attach_to", "args": [
                "Muzzle", "Player", "20", "0", "True", "True"
            ]}], "else": [], "sub": [],
        }]
        keys = Input()
        game = Game(validate(data), keys)
        game.step()
        keys.held.update(("up", "right"))
        for _ in range(60):
            game.step()
            game.input.end_step()
        muzzle = game.objects["Muzzle"][0]
        player = game.objects["Player"][0]
        radians = math.radians(player.angle)
        self.assertAlmostEqual(muzzle.x, player.x + 20 * math.cos(radians), delta=0.1)
        self.assertAlmostEqual(muzzle.y, player.y + 20 * math.sin(radians), delta=0.1)
        self.assertAlmostEqual(muzzle.angle, player.angle, delta=0.1)
        player.w, player.h = 40, 40
        game.step()
        radians = math.radians(player.angle)
        self.assertAlmostEqual(muzzle.x, player.x + 40 * math.cos(radians), delta=0.1)
        self.assertAlmostEqual(muzzle.y, player.y + 40 * math.sin(radians), delta=0.1)
        self.assertEqual((muzzle.w, muzzle.h), (8, 8))

    def test_attached_points_resume_following_respawned_parent(self):
        game = make_game(
            {
                "Player": thing(20, 20, {"respawnable": {}}),
                "Muzzle": thing(4, 4, {"attached": {}}),
                "Checkpoint": thing(4, 4, {"respawn_point": {}}),
            },
            [
                {"type": "Player", "x": 100, "y": 100},
                {"type": "Muzzle", "x": 120, "y": 100},
                {"type": "Checkpoint", "x": 240, "y": 180, "angle": 270},
            ],
        )
        player = game.objects["Player"][0]
        muzzle = game.objects["Muzzle"][0]
        ACTIONS["attach_to"].fn(game, {}, "Muzzle", "Player", 20, 0, True, True)
        player.alive = False
        game.step()
        self.assertIn("attached", muzzle.behavior_state)
        ACTIONS["respawn_at"].fn(game, {}, "Player", "Checkpoint")
        self.assertAlmostEqual(muzzle.x, 240, delta=0.1)
        self.assertAlmostEqual(muzzle.y, 160, delta=0.1)
        ACTIONS["set_transform"].fn(game, player, 300, 200, 40, 40, 90)
        self.assertAlmostEqual(muzzle.x, 300, delta=0.1)
        self.assertAlmostEqual(muzzle.y, 240, delta=0.1)
        self.assertAlmostEqual(muzzle.angle, 90, delta=0.1)
        self.assertEqual((muzzle.w, muzzle.h), (8, 8))
        game.step()
        self.assertAlmostEqual(muzzle.x, 300, delta=0.1)
        self.assertAlmostEqual(muzzle.y, 240, delta=0.1)

    def test_spawn_at_uses_attached_point_transform(self):
        data = new_project()
        data["types"] = {
            "Muzzle": thing(4, 4, {"spawn_point": {}}),
            "Shot": thing(8, 8, {"bullet": {"speed": 100}}),
        }
        data["instances"] = [
            {"type": "Muzzle", "x": 180, "y": 90, "angle": 35},
        ]
        data["rules"] = [{
            "id": "fire", "when": {"op": "start", "args": []},
            "if": [], "do": [{"op": "spawn_at", "args": ["Shot", "Muzzle"]}],
            "else": [], "sub": [],
        }]
        game = Game(validate(data), Input())
        point = game.objects["Muzzle"][0]
        point.w, point.h = 8, 8
        game.step()
        shot = game.objects["Shot"][0]
        self.assertAlmostEqual(shot.x, 180)
        self.assertAlmostEqual(shot.y, 90)
        self.assertAlmostEqual(shot.angle, 35)
        self.assertEqual((shot.w, shot.h), (16, 16))
        game.step()
        self.assertGreater(shot.x, 180)
        self.assertGreater(shot.y, 90)

    def test_respawn_restores_dead_instance_at_respawn_point(self):
        game = make_game(
            {"Player": thing(20, 30, {"respawnable": {}}), "Checkpoint": thing(4, 4, {"respawn_point": {}})},
            [{"type": "Player", "x": 10, "y": 10},
             {"type": "Checkpoint", "x": 240, "y": 180, "angle": 270}],
        )
        player = game.objects["Player"][0]
        player.alive = False
        player.w, player.h = 4, 5
        checkpoint = game.objects["Checkpoint"][0]
        checkpoint.w, checkpoint.h = 8, 8
        game.step()
        self.assertNotIn(player, game.objects["Player"])
        self.assertIn(player, game.dead_objects["Player"])
        ACTIONS["respawn_at"].fn(game, {}, "Player", "Checkpoint")
        self.assertTrue(player.alive)
        self.assertEqual((player.x, player.y), (240, 180))
        self.assertEqual((player.w, player.h), (40, 60))
        self.assertEqual(player.angle, 270)
        self.assertEqual((player.vx, player.vy), (0, 0))

    def test_rotated_instance_hit_test_uses_transformed_bounds(self):
        game = make_game(
            {"Actor": thing(40, 10)},
            [{"type": "Actor", "x": 100, "y": 100, "angle": 90}],
        )
        actor = game.objects["Actor"][0]
        self.assertIs(game.instance_at("Actor", 100, 118), actor)
        self.assertIsNone(game.instance_at("Actor", 118, 100))

    def test_set_transform_updates_position_size_and_rotation(self):
        game = make_game(
            {"Actor": thing()}, [{"type": "Actor", "x": 0, "y": 0}]
        )
        actor = game.objects["Actor"][0]
        ACTIONS["set_transform"].fn(game, actor, 120, 80, 64, 48, 450)
        self.assertEqual((actor.x, actor.y, actor.w, actor.h, actor.angle),
                         (120, 80, 64, 48, 90))

    def test_set_scale_uses_original_instance_dimensions(self):
        game = make_game({"Actor": thing(20, 30)}, [{"type": "Actor", "x": 0, "y": 0}])
        actor = game.objects["Actor"][0]
        ACTIONS["set_scale"].fn(game, actor, 2, 0.5)
        self.assertEqual((actor.w, actor.h), (40, 15))

    def test_editor_persists_instance_rotation(self):
        data = new_project()
        data["types"] = {"Actor": thing()}
        data["instances"] = [{"type": "Actor", "x": 10, "y": 20}]
        model = EditorModel(validate(data))
        model.set_instance(0, "angle", 450)
        self.assertEqual(model.data["instances"][0]["angle"], 90)

    def test_platform_double_jump_is_configurable(self):
        keys = Input()
        game = make_game(
            {"Player": thing(20, 20, {"platform": {"double_jump": 1}})},
            [{"type": "Player", "x": 100, "y": 100}],
            input_=keys,
        )
        player = game.objects["Player"][0]
        player.on_floor = True
        keys.pressed.add("jump")
        step(game, 1)
        first_velocity = player.vy
        keys.pressed.add("jump")
        step(game, 1)
        self.assertEqual(player.behavior_state["platform"]["jumps"], 2)


if __name__ == "__main__":
    unittest.main()

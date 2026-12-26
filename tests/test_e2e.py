"""Каждый тест = одна проверяемая гипотеза из docs/DESIGN.md."""
import copy
import os
import subprocess
import sys
import tempfile
import time
import unittest

from driver import Driver  # noqa: E402  (добавляет корень проекта в sys.path)
from build_coins import build

from fuse import project as projects
from fuse.compiler import compile_rules
from fuse.platform import Input
from fuse.registry import ACTIONS, action
from fuse.runtime import Game
import pygame

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COINS = os.path.join(ROOT, "examples", "coins.json")


def win(d):
    """Бот: идти вправо и прыгнуть перед висящей монетой."""
    d.key("right")
    jumped = False
    for _ in range(600):
        d.frame()
        game = d.editor.game
        player = game.objects["Player"][0]
        if not jumped and player.x >= 396:
            d.key("space")
            jumped = True
        if game.vars["score"] == 3:
            break
    d.key("right", False)
    d.key("space", False)
    d.frame(3)


def scripted(data, frames, seed=0):
    keys = Input()
    game = Game(data, keys, seed=seed)
    keys.held.add("right")
    for n in range(frames):
        if n == 85:
            keys.pressed.add("space")
        game.step()
    return game


class E2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.path.exists(COINS):
            os.remove(COINS)
        cls.d = Driver(COINS)
        build(cls.d)
        cls.data = copy.deepcopy(cls.d.editor.model.data)

    def setUp(self):
        self.d.app.open_editor(COINS)
        ed = self.d.editor
        if ed.game:
            ed.toggle_play()
        ed.model.data = copy.deepcopy(self.data)
        ed.model._changed()
        ed.scroll = 0
        self.d.window.input.held.clear()

    def test_entry_menu_play_edit_and_unsaved_guard(self):
        from fuse.launcher import Launcher
        with tempfile.TemporaryDirectory() as root:
            d = self.d
            app = d.app
            previous, app.root = app.root, root
            try:
                app.show_menu()
                d.click("menu.new")
                path = os.path.join(root, "projects", "project_1.json")
                self.assertTrue(os.path.exists(path))
                d.click("tool.rule")
                d.key("escape")
                d.frame()
                self.assertNotIsInstance(app.screen, Launcher, "несохранённое держит экран")
                d.post(pygame.QUIT)
                d.frame()
                self.assertFalse(app.window.running, "повторная попытка подтверждает выход")
                app.window.running = True
                d.click("tool.rule")
                d.click("tool.menu")
                self.assertNotIsInstance(app.screen, Launcher)
                d.click("tool.menu")
                self.assertIsInstance(app.screen, Launcher, "повтор кнопки подтверждает")
                d.click("edit.projects/project_1.json")
                d.click("tool.rule")
                d.click("tool.save")
                d.click("tool.menu")
                self.assertIsInstance(app.screen, Launcher)
                d.click("play.projects/project_1.json")
                d.frame(3)
                self.assertGreater(app.screen.game.frame, 0)
                d.post(pygame.KEYDOWN, key=pygame.K_AC_BACK, mod=0)
                d.frame()
                self.assertTrue(app.window.running)
                d.frame()
                self.assertIsInstance(app.screen, Launcher)
                with open(path, "w") as f:
                    f.write("{broken")
                d.click("play.projects/project_1.json")
                self.assertIn("Не открыт", app.screen.message)
                d.key("escape")
                d.frame()
                self.assertFalse(app.window.running)
            finally:
                app.root, app.window.running = previous, True

    def test_entry_executable_from_any_directory(self):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("SDL_VIDEO_X11", "SDL_OPENGL", "PYOPENGL"))}
        main = os.path.join(ROOT, "main.py")
        self.assertTrue(os.access(main, os.X_OK))
        with tempfile.TemporaryDirectory() as elsewhere:
            def run(*args):
                return subprocess.run([main, *args], cwd=elsewhere, env=env,
                                      capture_output=True, text=True, timeout=60)
            for args in (("--frames", "5"), ("play", COINS, "--frames", "5"),
                         ("edit", COINS, "--frames", "5")):
                result = run(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(run("play", "missing.json").returncode, 2)

    def test_h1_game_built_in_editor_is_winnable(self):
        self.assertEqual(self.d.editor.model.errors, [])
        self.d.shot("/tmp/editor.png")
        self.d.click("tool.play")
        win(self.d)
        game = self.d.editor.game
        self.assertEqual(game.vars["score"], 3)
        self.assertEqual(game.objects["Coin"], [])
        self.assertTrue(game.objects["Label"][0].text.startswith("Победа"))
        self.assertEqual(game.effect[0], "grayscale")
        self.d.shot("/tmp/win.png")
        r, g, b = pygame.image.load("/tmp/win.png").get_at((200, 300))[:3]
        self.assertTrue(r == g == b, "эффект экрана должен обесцветить сцену")
        self.assertEqual(projects.load(COINS), self.data)

    def test_h2_python_extension_appears_in_editor(self):
        @action("go_home", "вернуть домой", "instance", "obj:type")
        def go_home(rt, inst):
            inst.x = 7.0

        try:
            self.d.click("tool.rule")
            self.d.add("r4", "do", "go_home")
            self.d.click("tool.play")
            self.d.frame(2)
            self.assertEqual(self.d.editor.game.objects["Player"][0].x, 7.0)
        finally:
            ACTIONS.pop("go_home")

    def test_h3_picking_affects_only_touching_pair(self):
        data = copy.deepcopy(self.data)
        data["instances"][0].update(x=300, y=476)
        keys = Input()
        game = Game(data, keys)
        game.step()
        self.assertEqual(sorted(c.x for c in game.objects["Coin"]), [480, 700])
        self.assertEqual(game.vars["score"], 1)

    def test_h3_signal_carries_picked_instances(self):
        data = copy.deepcopy(self.data)
        data["instances"][0].update(x=300, y=476)
        data["rules"][0]["do"] = [{"op": "emit", "args": ["got"]}]
        data["rules"].append({"id": "r8", "when": {"op": "signal", "args": ["got"]},
                              "do": [{"op": "add_global", "args": ["score", "100 * count(Coin)"]}]})
        game = Game(data, Input())
        game.step()
        # Три монеты в мире, но в выборке сигнала только задетая
        self.assertEqual(game.vars["score"], 100)

    def test_h2_whole_vocabulary_compiles_and_runs_with_editor_defaults(self):
        from fuse.editor_model import EditorModel
        from fuse.registry import CONDITIONS, TRIGGERS
        model = EditorModel(copy.deepcopy(self.data))
        model.add_type_var("Player", "hp=3")
        model.add_function("helper(n)")
        model.set_rule_key(model.data["rules"][0]["id"], "group", "core")
        for op in TRIGGERS:
            model.set_trigger(model.add_rule(), op)
        for section, table in (("if", CONDITIONS), ("do", ACTIONS)):
            for op in table:
                model.add_item(model.add_rule(), section, op)
        self.assertEqual([str(e) for e in model.errors], [])
        game = Game(model.data, Input())
        for _ in range(90):
            game.step()
        self.assertEqual(game.runtime_errors, {})

    def test_h4_errors_are_located_and_code_injection_rejected(self):
        for bad in ("scroe + 1", '"a" + 1', "__import__('os').system('id')",
                    "().__class__", "self.__dict__", "2 ** 999999999"):
            data = copy.deepcopy(self.data)
            data["rules"][0]["do"][1]["args"][1] = bad
            _, errors = compile_rules(data)
            self.assertEqual([(e.rule_id, e.where) for e in errors], [("r1", "do.1")], bad)
        game = Game(data, Input())
        game.step()
        self.assertEqual(game.objects["Label"][0].text, "Очки: 0")
        with self.assertRaises(projects.ProjectError):
            projects.check_name("x'];import os#")

    def test_h5_hot_reload_keeps_world_state(self):
        self.d.click("tool.play")
        self.d.key("right")
        for _ in range(300):
            self.d.frame()
            if self.d.editor.game.vars["score"] == 1:
                break
        self.d.key("right", False)
        self.d.frame(2)
        game = self.d.editor.game
        x = game.objects["Player"][0].x
        self.d.enter("rule.r1.do.1.a1", "10")
        self.assertIs(self.d.editor.game, game)
        self.assertAlmostEqual(game.objects["Player"][0].x, x)
        self.assertEqual(game.vars["score"], 1)
        game.objects["Player"][0].x = 700
        self.d.frame(2)
        self.assertEqual(game.vars["score"], 11)

    def test_h6_frame_budget(self):
        from fuse.gfx import Renderer
        for count in (500, 2000, 5000):
            data = projects.new_project()
            data["types"] = {
                "Ball": {"w": 6, "h": 6, "behaviors": {"mover": {}}, "vars": {}},
                "Probe": {"w": 60, "h": 60, "behaviors": {}, "vars": {}}}
            data["instances"] = [{"type": "Ball", "x": i % 190 * 5, "y": i // 190 * 7}
                                 for i in range(count)] + [{"type": "Probe", "x": 480, "y": 90}]
            data["rules"] = [
                {"id": "r1", "if": [{"op": "where", "args": ["Ball", "self.x > 900"]}],
                 "do": [{"op": "set_velocity", "args": ["Ball", "-90", "20"]}]},
                {"id": "r2", "if": [{"op": "overlaps", "args": ["Probe", "Ball"]}],
                 "do": [{"op": "set_size", "args": ["Ball", "8", "8"]}]}]
            game = Game(data, Input())
            self.assertEqual(game.errors, [])
            renderer = Renderer(self.d.window.profile)
            sim = draw = 0.0
            for _ in range(30):
                t = time.perf_counter()
                game.step()
                sim += time.perf_counter() - t
                renderer.begin(1280, 720)
                t = time.perf_counter()
                game.draw(renderer, (0, 0, 1280, 720))
                renderer.flush()
                draw += time.perf_counter() - t
            print(f"\nH6 n={count}: логика {sim / 30 * 1000:.1f} мс, "
                  f"отправка кадра {draw / 30 * 1000:.1f} мс, draw calls {renderer.draw_calls}")
            if count == 500:
                self.assertLess((sim + draw) / 30, 1 / 60)

    def test_h7_es_and_core_render_the_same(self):
        with tempfile.TemporaryDirectory() as tmp:
            for tag, profile in (("es", "es:3.0"), ("core", "core:4.5")):
                env = {k: v for k, v in os.environ.items()
                       if not k.startswith(("SDL_VIDEO_X11", "SDL_OPENGL", "PYOPENGL"))}
                env["FUSE_GL"] = profile
                subprocess.run([sys.executable, os.path.join(ROOT, "tests", "render_probe.py"),
                                COINS, os.path.join(tmp, tag)], env=env, check=True,
                               capture_output=True, timeout=60)
            for effect in ("none", "crt"):
                a, b = (pygame.image.load(os.path.join(tmp, f"{t}_{effect}.png"))
                        for t in ("es", "core"))
                worst = max(abs(p - q) for x in range(0, 960, 3) for y in range(0, 540, 3)
                            for p, q in zip(a.get_at((x, y))[:3], b.get_at((x, y))[:3]))
                print(f"\nH7 {effect}: максимальная разница каналов {worst}/255")
                self.assertLessEqual(worst, 3)

    def test_h7_shaders_validate_for_460_and_es300(self):
        from fuse import gfx
        validator = "glslangValidator"
        bodies = [("vert", gfx.VERT), ("frag", gfx.FRAG), ("vert", gfx.FX_VERT)]
        bodies += [("frag", gfx.FX_HEAD + e + "\nvoid main(){ o_color = vec4(fx(v_uv),1.0); }")
                   for e in gfx.EFFECTS.values()]
        with tempfile.TemporaryDirectory() as tmp:
            for profile in (("core", 4, 6), ("es", 3, 0)):
                for n, (stage, body) in enumerate(bodies):
                    path = os.path.join(tmp, f"{n}.{stage}")
                    with open(path, "w") as f:
                        f.write(gfx.shader_header(profile) + body)
                    result = subprocess.run([validator, path], capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stdout)

    def test_h8_replay_is_deterministic(self):
        data = copy.deepcopy(self.data)
        data["rules"].append({"id": "r9", "when": {"op": "every", "args": [0.25]},
                              "do": [{"op": "spawn", "args": ["Coin", "random(0,900)", "60"]}]})
        runs = [scripted(data, 240, seed=5).state_hash() for _ in range(2)]
        self.assertEqual(runs[0], runs[1])
        self.assertNotEqual(runs[0], scripted(data, 240, seed=6).state_hash())


    def test_h21_palette_drag_inserts_with_live_preview(self):
        d = self.d
        d.editor.scroll = 0
        d.editor.palette_scroll = 250
        d.frame()
        self.assertIn("palette.do.add_global", d.editor.areas)
        self.assertIn("rule.r1.add_do", d.editor.areas)
        before = len(d.editor.model.find_rule("r1")[0]["do"])
        preview = d.drag("palette.do.add_global", "rule.r1.add_do")
        self.assertEqual(preview[0], ("palette", "r1", "do", "add_global"))
        self.assertEqual(preview[1][:3], ("r1", "do", before))
        items = d.editor.model.find_rule("r1")[0]["do"]
        self.assertEqual(len(items), before + 1)
        self.assertEqual(items[-1]["op"], "add_global")

    def test_h21_existing_block_drag_reorders_through_ui_events(self):
        d = self.d
        d.editor.scroll = 0
        d.frame()
        items = d.editor.model.find_rule("r1")[0]["do"]
        before = [item["op"] for item in items]
        preview = d.drag("rule.r1.do.0.op", "rule.r1.do.2.op")
        self.assertEqual(preview[0], ("block", "r1", "do", 0))
        self.assertEqual(preview[1][:3], ("r1", "do", 2))
        after = [item["op"] for item in d.editor.model.find_rule("r1")[0]["do"]]
        self.assertEqual(after, [before[1], before[0], before[2]])
        d.editor.model.undo()
        restored = [item["op"] for item in d.editor.model.find_rule("r1")[0]["do"]]
        self.assertEqual(restored, before)

    def test_h21_palette_tap_inserts_without_modal_picker(self):
        d = self.d
        d.editor.palette_scroll = 0
        d.frame()
        before = len(d.editor.model.find_rule("r1")[0]["if"])
        d.click("palette.if.once")
        items = d.editor.model.find_rule("r1")[0]["if"]
        self.assertEqual(len(items), before + 1)
        self.assertEqual(items[-1]["op"], "once")
        self.assertIsNone(d.editor.picker)


    def test_h21_touch_drag_uses_the_same_palette_drop_path(self):
        d = self.d
        d.editor.palette_scroll = 0
        d.editor.scroll = 0
        d.frame()
        before = len(d.editor.model.find_rule("r1")[0]["if"])
        preview = d.finger_drag("palette.if.once", "rule.r1.add_if")
        self.assertEqual(preview[0], ("palette", "r1", "if", "once"))
        self.assertEqual(preview[1][:3], ("r1", "if", before))
        items = d.editor.model.find_rule("r1")[0]["if"]
        self.assertEqual(len(items), before + 1)
        self.assertEqual(items[-1]["op"], "once")

    def test_h21_invalid_drop_cancels_without_mutation(self):
        d = self.d
        d.editor.palette_scroll = 250
        d.frame()
        before = copy.deepcopy(d.editor.model.find_rule("r1")[0]["do"])
        preview = d.drag("palette.do.add_global", "scene.zoom_in")
        self.assertEqual(preview[0], ("palette", "r1", "do", "add_global"))
        self.assertIsNone(preview[1])
        self.assertEqual(d.editor.model.find_rule("r1")[0]["do"], before)

    def test_h22_inspector_uses_instance_and_type_defaults_without_eager_key_errors(self):
        editor = self.d.editor
        editor.selected = 0
        editor.selected_type = editor.model.data["instances"][0]["type"]
        self.d.frame()
        self.assertIn("insp.instance.x", editor.areas)
        self.assertIn("insp.instance.w", editor.areas)

    def test_h23_resource_lifecycle_is_available_through_editor_widgets(self):
        d, editor = self.d, self.d.editor

        d.enter("tool.var", "ui_temp=7")
        self.assertEqual(editor.model.data["variables"]["ui_temp"], 7.0)
        d.click("insp.global.ui_temp.del")
        self.assertNotIn("ui_temp", editor.model.data["variables"])

        d.enter("tool.type", "UITemp")
        self.assertIn("UITemp", editor.model.data["types"])
        editor.side_scroll = 0
        d.frame()
        d.click("type.UITemp")
        d.enter("insp.newvar", "health=10")
        self.assertEqual(editor.model.data["types"]["UITemp"]["vars"]["health"], 10.0)
        d.click("insp.var.health.del")
        self.assertNotIn("health", editor.model.data["types"]["UITemp"]["vars"])

        d.place("UITemp", 120, 120)
        self.assertEqual(len(editor.model.data["instances"]), len(self.data["instances"]) + 1)
        index = len(editor.model.data["instances"]) - 1
        d.click(f"insp.instance.{index}")
        d.click("insp.instance.copy")
        self.assertEqual(len(editor.model.data["instances"]), len(self.data["instances"]) + 2)
        d.click("insp.instance.delete")
        self.assertEqual(len(editor.model.data["instances"]), len(self.data["instances"]) + 1)

        editor.side_scroll = 0
        d.frame()
        d.click("type.UITemp.del")
        self.assertNotIn("UITemp", editor.model.data["types"])
        self.assertEqual(len(editor.model.data["instances"]), len(self.data["instances"]))

        editor.model.undo()
        self.assertIn("UITemp", editor.model.data["types"])
        self.assertEqual(len(editor.model.data["instances"]), len(self.data["instances"]) + 1)

        d.enter("tool.function", "ui_func()")
        self.assertIn("ui_func", editor.model.data["functions"])
        d.click("insp.function.ui_func.del")
        self.assertNotIn("ui_func", editor.model.data["functions"])

        d.enter("tool.newscene", "ui_scene")
        self.assertIn("ui_scene", editor.model.scenes())
        editor.side_scroll = 0
        d.frame()
        d.place("Coin", 120, 120)
        self.assertTrue(any(item.get("scene") == "ui_scene" for item in editor.model.data["instances"]))
        d.click("insp.scene.delete")
        self.assertNotIn("ui_scene", editor.model.scenes())
        self.assertFalse(any(item.get("scene") == "ui_scene" for item in editor.model.data["instances"]))

    def test_instance_transform_handles_resize_and_rotate_via_mouse_events(self):
        d, editor = self.d, self.d.editor
        data = projects.new_project()
        data["types"] = {
            "Actor": {"w": 40, "h": 40, "color": [90, 170, 255],
                      "shape": "rect", "behaviors": {}, "vars": {}}
        }
        data["instances"] = [{"type": "Actor", "x": 100, "y": 100}]
        editor.model.data = projects.validate(data)
        editor.model._changed()
        editor.model.undo_stack.clear()
        editor.model.redo_stack.clear()
        editor.scene, editor.selected, editor.selected_type = "main", 0, "Actor"
        d.frame()

        def screen(x, y):
            sx, sy, sw, sh = editor.scene_rect()
            vw, vh = editor.view_size()
            return int(sx + (x - editor.camera[0]) * sw / vw), int(
                sy + (y - editor.camera[1]) * sh / vh
            )

        start, finish = screen(120, 120), screen(132, 128)
        d.post(pygame.MOUSEBUTTONDOWN, pos=start, button=1)
        d.frame()
        d.post(pygame.MOUSEMOTION, pos=finish,
               rel=(finish[0] - start[0], finish[1] - start[1]), buttons=(1, 0, 0))
        d.frame()
        d.post(pygame.MOUSEBUTTONUP, pos=finish, button=1)
        d.frame()
        item = editor.model.data["instances"][0]
        self.assertEqual((item["w"], item["h"]), (52, 48))
        self.assertEqual((item["x"], item["y"]), (106, 104))
        editor.model.undo()
        restored = editor.model.data["instances"][0]
        self.assertEqual((restored["x"], restored["y"]), (100, 100))
        self.assertNotIn("w", restored)
        editor.model.redo()
        item = editor.model.data["instances"][0]

        scale = editor.view_size()[0] / editor.scene_rect()[2]
        radius = item["h"] / 2 + 24 * scale
        start, finish = screen(item["x"], item["y"] - radius), screen(item["x"] + radius, item["y"])
        d.post(pygame.MOUSEBUTTONDOWN, pos=start, button=1)
        d.frame()
        d.post(pygame.MOUSEMOTION, pos=finish,
               rel=(finish[0] - start[0], finish[1] - start[1]), buttons=(1, 0, 0))
        d.frame()
        d.post(pygame.MOUSEBUTTONUP, pos=finish, button=1)
        d.frame()
        self.assertAlmostEqual(editor.model.data["instances"][0]["angle"], 90, delta=2)

if __name__ == "__main__":
    unittest.main(verbosity=2)

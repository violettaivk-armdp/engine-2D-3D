"""Гипотезы H9–H16: конструкции гибрида Construct Classic и Blueprint. GL не нужен."""
import copy
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from build_quest import build, op, put, rule, thing  # noqa: E402
from fuse import project as projects  # noqa: E402
from fuse.compiler import compile_rules  # noqa: E402
from fuse.editor_model import EditorModel  # noqa: E402
from fuse.platform import Input  # noqa: E402
from fuse.runtime import Game  # noqa: E402


def steps(game, count):
    for _ in range(count):
        game.step()
    assert game.runtime_errors == {}, game.runtime_errors


def small(rules, **extra):
    data = projects.new_project()
    data["types"] = {"A": thing(20, 20)}
    data["instances"] = [put("A", 100, 100), put("A", 300, 100)]
    data["variables"] = {"n": 0.0}
    data["rules"] = rules
    data.update(extra)
    return projects.validate(data)


class Concept(unittest.TestCase):
    def test_h9_menu_level_record_full_loop(self):
        data = build()
        self.assertEqual([str(e) for e in compile_rules(data)[1]], [])
        with tempfile.TemporaryDirectory() as tmp:
            save = os.path.join(tmp, "quest.save")
            keys = Input()
            game = Game(data, keys, save_path=save)
            steps(game, 2)
            game.tap(480, 300)
            steps(game, 2)
            self.assertEqual(game.scene, "level")
            keys.held.add("right")
            for _ in range(900):
                player = game.objects["Player"][0]
                if any(0 < c.x - player.x < 70 and c.y < 450 for c in game.objects["Coin"]):
                    keys.pressed.add("jump")
                steps(game, 1)
                if game.fired.get("r8"):
                    break
            self.assertEqual(game.vars["score"], 50)
            self.assertGreater(game.camera[0], 0, "камера ушла за игроком")
            keys.held.clear()
            steps(game, 100)
            self.assertEqual(game.scene, "level", "ожидание 2 с ещё не прошло")
            steps(game, 30)
            self.assertEqual(game.scene, "main")
            again = Game(data, Input(), save_path=save)
            steps(again, 1)
            self.assertEqual(again.objects["Record"][0].text, "Рекорд: 50")

    def test_h10_function_receives_selection_and_parameters(self):
        data = small([
            rule("r1", op("tap", "A"), do=[op("call", "push", "7", '"ок"')]),
            rule("r2", op("function", "push"), do=[op("set_position", "A", "self.x", "amount * 10"),
                                                   op("set_text", "A", "label")])],
            functions={"push": {"params": [["amount", "number"], ["label", "string"]]}})
        game = Game(data, Input())
        game.tap(300, 100)
        steps(game, 1)
        first, second = game.objects["A"]
        self.assertEqual((first.y, second.y, second.text), (100, 70, "ок"), "задет только нажатый")

    def test_h10_recursion_is_reported_not_crashing(self):
        data = small([rule("r1", op("start"), do=[op("call", "loop")]),
                      rule("r2", op("function", "loop"), do=[op("call", "loop")])],
                     functions={"loop": {"params": []}})
        game = Game(data, Input())
        game.step()
        self.assertIn("RecursionError", " ".join(game.runtime_errors.values()))

    def test_h11_wait_keeps_selection_and_delays_subrules(self):
        data = small([rule("r1", op("tap", "A"), do=[op("wait", "0.5"), op("set_size", "A", "40", "40")],
                           sub=[rule("r2", do=[op("add_global", "n", "1")])])])
        game = Game(data, Input())
        game.tap(100, 100)
        steps(game, 20)
        self.assertEqual(([a.w for a in game.objects["A"]], game.vars["n"]), ([20, 20], 0))
        steps(game, 15)
        self.assertEqual(([a.w for a in game.objects["A"]], game.vars["n"]), ([40, 20], 1))

    def test_h12_group_switches_rules_off(self):
        data = small([rule("r1", do=[op("add_global", "n", "1")], group="count"),
                      rule("r2", conds=[op("check", "n >= 3")], do=[op("group_off", "count")])])
        game = Game(data, Input())
        steps(game, 20)
        self.assertEqual(game.vars["n"], 3)

    def test_h13_hud_tap_ignores_camera_world_tap_follows_it(self):
        data = small([rule("r1", op("tap", "Btn"), do=[op("add_global", "n", "1")]),
                      rule("r2", op("tap", "A"), do=[op("add_global", "n", "10")])],
                     scenes={"main": {"world": [3000, 540]}})
        data["types"]["Btn"] = thing(50, 50, fixed=True)
        data["types"]["Eye"] = thing(10, 10, behaviors={"camera": {}})
        data["instances"] += [put("Btn", 40, 40), put("Eye", 1480, 100), put("A", 1200, 100)]
        game = Game(data, Input())
        self.assertEqual(game.camera[0], 1000)
        game.tap(40, 40)
        game.tap(200, 100)
        steps(game, 1)
        self.assertEqual(game.vars["n"], 11)

    def test_h14_editor_operations_undo_and_round_trip(self):
        model = EditorModel(build())
        start = copy.deepcopy(model.data)
        model.add_function("hit(damage, who:text)")
        model.add_scene("boss")
        model.set_world("boss", 0, 100)
        self.assertEqual(model.world("boss"), [960, 540], "мир не меньше экрана")
        model.set_behavior_prop("Player", "platform", "jump", "600")
        model.duplicate_rule("r8")
        model.move_rule("r3", -1)
        ids = []

        def walk(rules):
            for item in rules:
                ids.append(item["id"])
                walk(item.get("sub", []))
        walk(model.data["rules"])
        self.assertEqual(len(ids), len(set(ids)), "копия получает новые номера")
        self.assertEqual([str(e) for e in model.errors], [])
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "p.json")
            projects.save(path, model.data)
            self.assertEqual(projects.load(path), model.data)
        while model.undo_stack:
            model.undo()
        self.assertEqual(model.data, start)

    def test_h15_behavior_property_changes_physics(self):
        def peak(jump):
            data = build()
            data["types"]["Player"]["behaviors"]["platform"] = {"jump": jump}
            keys = Input()
            game = Game(data, keys, scene="level")
            steps(game, 10)
            keys.pressed.add("jump")
            heights = []
            for _ in range(40):
                steps(game, 1)
                heights.append(game.objects["Player"][0].y)
            return min(heights)
        self.assertLess(peak(700.0), peak(300.0))

    def test_h16_old_project_opens_unchanged(self):
        data = projects.new_project()
        data.pop("scenes", None), data.pop("functions", None)
        game = Game(projects.validate(data), Input())
        steps(game, 3)
        self.assertEqual((game.scene, game.camera), ("main", (0.0, 0.0)))


    def test_h17_parallel_tasks_wait_independently_and_join(self):
        data = small([
            rule("r1", op("start"), do=[
                op("start_task", "worker", "task_a"),
                op("start_task", "worker", "task_b"),
                op("wait_task", "task_a"),
                op("add_global", "n", "10")]),
            rule("r2", op("function", "worker"),
                 do=[op("wait", "0.1"), op("add_global", "n", "1")])],
            functions={"worker": {"params": []}})
        data["variables"].update(task_a=0.0, task_b=0.0)
        game = Game(data, Input())
        steps(game, 6)
        self.assertEqual(game.vars["n"], 0)
        steps(game, 2)
        self.assertEqual(game.vars["n"], 12)
        self.assertEqual(game.runtime_errors, {})

    def test_h17_cancel_stops_only_selected_task(self):
        data = small([
            rule("r1", op("start"), do=[
                op("start_task", "worker", "task_a"),
                op("cancel_task", "task_a")]),
            rule("r2", op("function", "worker"),
                 do=[op("wait", "1"), op("add_global", "n", "1")])],
            functions={"worker": {"params": []}})
        data["variables"]["task_a"] = 0.0
        game = Game(data, Input())
        steps(game, 90)
        self.assertEqual(game.vars["n"], 0)
        self.assertEqual(game.runtime_errors, {})


    def test_h18_join_waits_for_all_tasks(self):
        data = small([
            rule("r1", op("start"), do=[
                op("start_task", "worker", "task_a"),
                op("start_task", "worker", "task_b"),
                op("join_tasks", "task_a,task_b"),
                op("add_global", "n", "10")]),
            rule("r2", op("function", "worker"),
                 do=[op("wait", "0.1"), op("add_global", "n", "1")])],
            functions={"worker": {"params": []}})
        data["variables"].update(task_a=0.0, task_b=0.0)
        game = Game(data, Input())
        steps(game, 6)
        self.assertEqual(game.vars["n"], 0)
        steps(game, 5)
        self.assertEqual(game.vars["n"], 12)

    def test_h18_race_returns_first_task_and_cancels_loser(self):
        data = small([
            rule("r1", op("start"), do=[
                op("start_task", "slow", "task_a"),
                op("start_task", "fast", "task_b"),
                op("race_tasks", "task_a,task_b", "winner"),
                op("add_global", "n", "10")]),
            rule("r2", op("function", "slow"),
                 do=[op("wait", "1"), op("add_global", "n", "1")]),
            rule("r3", op("function", "fast"),
                 do=[op("wait", "0.05"), op("add_global", "n", "2")])],
            functions={"slow": {"params": []}, "fast": {"params": []}})
        data["variables"].update(task_a=0.0, task_b=0.0, winner=0.0)
        game = Game(data, Input())
        steps(game, 10)
        self.assertEqual(game.vars["winner"], game.vars["task_b"])
        self.assertEqual(game.tasks[int(game.vars["task_a"])]["status"], "cancelled")
        self.assertEqual(game.vars["n"], 12)

    def test_h19_background_work_does_not_block_game_tick(self):
        data = small([
            rule("r1", op("start"), do=[
                op("start_background", "job", "sum_squares", "0", "10000000"),
                op("wait_background", "job", "result")]),
            rule("r2", do=[op("add_global", "n", "1")])])
        data["variables"].update(job=0.0, result=0.0)
        game = Game(data, Input())
        game.step()
        future = game.background_jobs[int(game.vars["job"])]
        game.step()
        self.assertGreater(game.frame, 1)
        self.assertFalse(future.done(), "тяжёлая задача должна оставаться в фоне")
        for index in range(10000):
            if future.done():
                break
            game.step()
            if index % 10 == 0:
                time.sleep(0.001)
        self.assertTrue(future.done(), "фоновая задача не завершилась")
        game.step()  # дождаться, пока игровой планировщик заберёт готовый результат
        self.assertEqual(game.vars["result"], 333333283333335000000)
        self.assertGreater(game.vars["n"], 1)
        self.assertEqual(game.runtime_errors, {})


    def test_h20_editor_blocks_can_be_reordered_and_undone(self):
        model = EditorModel(small([rule("r1", do=[
            op("add_global", "n", "1"),
            op("add_global", "n", "2")])]))
        model.move_item_to("r1", "do", 0, 1)
        self.assertEqual([item["args"][1] for item in model.find_rule("r1")[0]["do"]], ["2", "1"])
        model.undo()
        self.assertEqual([item["args"][1] for item in model.find_rule("r1")[0]["do"]], ["1", "2"])
        model.duplicate_item("r1", "do", 0)
        self.assertEqual(len(model.find_rule("r1")[0]["do"]), 3)
        model.move_item_to("r1", "do", 0, 3)
        self.assertEqual(model.find_rule("r1")[0]["do"][-1]["args"][1], "1")
        model.undo()
        self.assertEqual(model.find_rule("r1")[0]["do"][-1]["args"][1], "2")
        model.insert_item("r1", "do", "add_global", 0)
        self.assertEqual(len(model.find_rule("r1")[0]["do"]), 4)
        model.undo()
        self.assertEqual(len(model.find_rule("r1")[0]["do"]), 3)


    def test_h21_renderer_normalizes_non_string_ui_labels(self):
        from fuse.gfx import _text_value
        self.assertEqual(_text_value(None), "")
        self.assertEqual(_text_value("action"), "action")
        self.assertEqual(_text_value(b"action"), b"action")
        self.assertEqual(_text_value(42), "42")
        self.assertEqual(_text_value(("action", 1)), "('action', 1)")


if __name__ == "__main__":
    unittest.main(verbosity=2)

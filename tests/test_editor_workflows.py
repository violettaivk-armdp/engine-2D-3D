import copy
import unittest

import fuse.library
from fuse.editor_model import EditorModel
from fuse.project import ProjectError, new_project, validate


def project():
    data = new_project()
    data["types"] = {
        "Player": {
            "w": 32, "h": 48, "color": [90, 170, 255], "shape": "rect",
            "behaviors": {}, "vars": {"health": 100},
        },
        "Coin": {
            "w": 16, "h": 16, "color": [255, 205, 60], "shape": "circle",
            "behaviors": {}, "vars": {},
        },
    }
    data["variables"] = {"score": 0.0, "lives": 3.0}
    data["instances"] = [
        {"type": "Player", "x": 100, "y": 100},
        {"type": "Coin", "x": 180, "y": 100},
    ]
    return validate(data)


class EditorWorkflows(unittest.TestCase):
    def test_global_variables_can_be_created_edited_deleted_and_restored(self):
        model = EditorModel(project())
        model.add_variable("timer=60")
        model.set_variable("timer", "45")
        self.assertEqual(model.data["variables"]["timer"], 45.0)
        model.delete_variable("timer")
        self.assertNotIn("timer", model.data["variables"])
        model.undo()
        self.assertEqual(model.data["variables"]["timer"], 45.0)
        model.redo()
        self.assertNotIn("timer", model.data["variables"])

    def test_variable_names_cannot_silently_overwrite_existing_data(self):
        model = EditorModel(project())
        with self.assertRaises(ProjectError):
            model.add_variable("score=999")
        with self.assertRaises(ProjectError):
            model.add_variable("Player=1")
        with self.assertRaises(ProjectError):
            model.add_type_var("Player", "health=1")

    def test_type_variables_support_edit_and_delete(self):
        model = EditorModel(project())
        model.set_type_var("Player", "health", "75")
        self.assertEqual(model.data["types"]["Player"]["vars"]["health"], 75.0)
        model.delete_type_var("Player", "health")
        self.assertNotIn("health", model.data["types"]["Player"]["vars"])
        model.undo()
        self.assertEqual(model.data["types"]["Player"]["vars"]["health"], 75.0)

    def test_type_duplication_and_deletion_handle_instances(self):
        model = EditorModel(project())
        duplicate = model.duplicate_type("Player")
        self.assertEqual(model.data["types"][duplicate], model.data["types"]["Player"])
        self.assertEqual(len(model.data["instances"]), 2)
        model.add_instance(duplicate, 220, 100, "main")
        model.delete_type(duplicate)
        self.assertNotIn(duplicate, model.data["types"])
        self.assertEqual(len(model.data["instances"]), 2)
        model.undo()
        self.assertIn(duplicate, model.data["types"])
        self.assertEqual(len(model.data["instances"]), 3)

    def test_instances_can_be_inspected_duplicated_reordered_and_deleted(self):
        model = EditorModel(project())
        model.set_instance(0, "x", "140")
        model.set_instance(0, "w", "64")
        self.assertEqual(model.data["instances"][0]["x"], 140.0)
        self.assertEqual(model.data["instances"][0]["w"], 64.0)
        duplicate = model.duplicate_instance(0)
        self.assertEqual(duplicate, 1)
        self.assertEqual(model.data["instances"][1]["x"], 156.0)
        model.move_instance_order(1, 1)
        self.assertEqual(model.data["instances"][2]["type"], "Player")
        model.delete_instance(2)
        self.assertEqual(len(model.data["instances"]), 2)
        model.undo()
        self.assertEqual(len(model.data["instances"]), 3)

    def test_layer_reordering_does_not_move_objects_between_scenes(self):
        model = EditorModel(project())
        model.add_scene("bonus")
        model.add_instance("Coin", 240, 100, "bonus")
        model.add_instance("Player", 300, 100, "main")
        before_bonus = model.data["instances"][2]
        moved_to = model.move_instance_order(0, 1)
        self.assertEqual(moved_to, 1)
        self.assertEqual(model.data["instances"][2], before_bonus)
        self.assertEqual(model.data["instances"][1]["type"], "Player")

    def test_instances_can_be_moved_between_scenes(self):
        model = EditorModel(project())
        model.add_scene("arena")
        model.set_instance_scene(0, "arena")
        self.assertEqual(model.data["instances"][0]["scene"], "arena")
        model.set_instance_scene(0, "main")
        self.assertNotIn("scene", model.data["instances"][0])
        model.undo()
        self.assertEqual(model.data["instances"][0]["scene"], "arena")

    def test_scene_deletion_protects_bound_rules_and_removes_scene_objects(self):
        model = EditorModel(project())
        model.add_scene("level_two")
        model.add_instance("Coin", 250, 120, "level_two")
        model.data["rules"].append({
            "id": "r1", "scene": "level_two", "if": [], "do": [], "else": [], "sub": [],
        })
        with self.assertRaises(ProjectError):
            model.delete_scene("level_two")
        model.data["rules"].clear()
        model.delete_scene("level_two")
        self.assertNotIn("level_two", model.scenes())
        self.assertFalse(any(item.get("scene") == "level_two" for item in model.data["instances"]))
        with self.assertRaises(ProjectError):
            model.delete_scene("main")

    def test_deleting_referenced_resources_leaves_compiler_diagnostics(self):
        data = project()
        data["rules"] = [{
            "id": "r1", "if": [], "do": [{"op": "add_global", "args": ["score", "1"]}],
            "else": [], "sub": [],
        }]
        model = EditorModel(validate(data))
        model.delete_variable("score")
        self.assertTrue(any("score" in error.message for error in model.errors))
        model.undo()
        self.assertFalse(model.errors)

        data = project()
        data["rules"] = [{
            "id": "r1", "if": [{"op": "overlaps", "args": ["Player", "Coin"]}],
            "do": [], "else": [], "sub": [],
        }]
        model = EditorModel(validate(data))
        model.delete_type("Coin")
        self.assertTrue(any("Coin" in error.message for error in model.errors))
        model.undo()
        self.assertFalse(model.errors)

    def test_function_deletion_removes_its_handler_rule(self):
        model = EditorModel(project())
        model.add_function("take_damage(amount:number)")
        self.assertIn("take_damage", model.data["functions"])
        self.assertTrue(any(
            rule.get("when", {}).get("op") == "function"
            and rule.get("when", {}).get("args", [None])[0] == "take_damage"
            for rule in model.data["rules"]
        ))
        model.delete_function("take_damage")
        self.assertNotIn("take_damage", model.data["functions"])
        self.assertFalse(any(
            rule.get("when", {}).get("op") == "function"
            and rule.get("when", {}).get("args", [None])[0] == "take_damage"
            for rule in model.data["rules"]
        ))
        model.undo()
        self.assertIn("take_damage", model.data["functions"])


if __name__ == "__main__":
    unittest.main()

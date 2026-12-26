"""Пример examples/quest.json: меню, уровень с камерой, функция, ожидание, рекорд."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fuse import project as projects  # noqa: E402
from fuse import runtime  # noqa: E402,F401  (регистрирует поведения)


def op(name, *args):
    return {"op": name, "args": list(args)}


def rule(rid, when=None, scene=None, conds=(), do=(), sub=(), **extra):
    data = {"id": rid, "if": list(conds), "do": list(do), "else": [], "sub": list(sub), **extra}
    if when:
        data["when"] = when
    if scene:
        data["scene"] = scene
    return data


def thing(w, h, color=(230, 232, 238), shape="rect", behaviors=None, **extra):
    return {"w": w, "h": h, "color": list(color), "shape": shape, "behaviors": behaviors or {},
            "vars": {}, **extra}


def put(type_name, x, y, scene="main"):
    item = {"type": type_name, "x": x, "y": y}
    if scene != "main":
        item["scene"] = scene
    return item


def build():
    data = projects.new_project("quest")
    data["variables"] = {"score": 0.0, "best": 0.0}
    data["scenes"] = {"level": {"world": [2400, 540]}}
    data["functions"] = {"collect": {"params": [["points", "number"]]}}
    data["types"] = {
        "Title": thing(420, 90, (90, 170, 255), "text", text="Сбор монет", fixed=True),
        "Play": thing(300, 70, (110, 200, 110), "text", text="[ Играть ]", fixed=True),
        "Record": thing(300, 40, shape="text", fixed=True),
        "Hud": thing(300, 40, shape="text", fixed=True),
        "Banner": thing(420, 60, (255, 205, 60), "text", fixed=True),
        "Player": thing(32, 48, (90, 170, 255),
                        behaviors={"platform": {}, "camera": {}, "bounded": {}}),
        "Ground": thing(2400, 40, (150, 150, 160), behaviors={"solid": {}}),
        "Coin": thing(24, 24, (255, 205, 60), "circle"),
        "Door": thing(44, 70, (170, 130, 240)),
    }
    data["instances"] = [put("Title", 480, 120), put("Play", 480, 300), put("Record", 480, 420),
                         put("Player", 100, 476, "level"), put("Ground", 1200, 520, "level"),
                         put("Hud", 170, 36, "level"), put("Banner", 480, 160, "level"),
                         put("Door", 2300, 465, "level")]
    data["instances"] += [put("Coin", x, y, "level")
                          for x, y in ((420, 484), (800, 420), (1200, 484), (1650, 420), (2050, 484))]
    data["rules"] = [
        rule("r1", op("start"), "main", do=[op("load_vars")],
             sub=[rule("r2", do=[op("set_text", "Record", '"Рекорд: " + str(best)')])]),
        rule("r3", op("tap", "Play"), do=[op("go_scene", "level")]),
        rule("r4", op("start"), "level", do=[op("set_global", "score", "0")]),
        rule("r5", scene="level", conds=[op("overlaps", "Player", "Coin")],
             do=[op("destroy", "Coin"), op("call", "collect", "10")]),
        rule("r6", op("function", "collect"),
             do=[op("add_global", "score", "points"), op("play_sound", "880", "80")]),
        rule("r7", scene="level", do=[op("set_text", "Hud", '"Очки: " + str(score)')], group="hud"),
        rule("r8", scene="level", conds=[op("overlaps", "Player", "Door"), op("once")],
             do=[op("group_off", "hud"), op("set_text", "Banner", '"Уровень пройден!"')],
             sub=[rule("r9", conds=[op("check", "score > best")],
                       do=[op("set_global", "best", "score"), op("save_vars")]),
                  rule("r10", do=[op("wait", "2"), op("go_scene", "main")])]),
    ]
    return projects.validate(data)


if __name__ == "__main__":
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    projects.save(os.path.join(root, "examples", "quest.json"), build())

"""Экранные кнопки игры и размещение сцены на экране."""
from .platform import letterbox
from .project import new_project

LABELS = {"left": "<", "right": ">", "up": "^", "down": "v", "jump": "A"}


def used_actions(project, objects, scene):
    """Только те действия, на которые игра реально реагирует: лишние кнопки занимают экран."""
    actions = set()
    for name, spec in project["types"].items():
        if not objects.get(name):
            continue  # на этой сцене таких объектов нет
        if "platform" in spec.get("behaviors", {}):
            actions |= {"left", "right", "jump"}
        if "topdown" in spec.get("behaviors", {}):
            actions |= {"left", "right", "up", "down"}

    def walk(rules):
        for rule in rules:
            if rule.get("scene") not in (None, "", scene):
                continue
            when = rule.get("when") or {}
            if when.get("op") == "pressed" and when.get("args"):
                actions.add(when["args"][0])
            walk(rule.get("sub", []))
    walk(project["rules"])
    return actions


def pad_layout(actions, width, height, unit):
    """{действие: (x, y, w, h)} в пикселях: крестовина слева внизу, прыжок справа внизу."""
    size, gap, edge = 76 * unit, 10 * unit, 14 * unit
    step, bottom = size + gap, height - edge - size
    pads = {}
    if actions & {"up", "down"}:
        cells = {"left": (0, 1), "right": (2, 1), "up": (1, 2), "down": (1, 0)}
        size = 60 * unit
        step, bottom = size + 4 * unit, height - edge - size
    else:
        cells = {"left": (0, 0), "right": (1, 0)}
    for name, (col, row) in cells.items():
        if name in actions:
            pads[name] = (edge + col * step, bottom - row * step, size, size)
    if "jump" in actions:
        big = 88 * unit
        pads["jump"] = (width - edge - big, height - edge - big, big, big)
    return pads


class Controls:
    rect, pads, world = (0, 0, 0, 0), (), (1, 1)

    def tap(self, game, pixel):
        """Передаёт нажатие по сцене в игру; экранные кнопки и поля не считаются."""
        x, y, w, h = self.rect
        if any(a <= pixel[0] < a + c and b <= pixel[1] < b + d for a, b, c, d in self.pads):
            return
        if w and x <= pixel[0] < x + w and y <= pixel[1] < y + h:
            game.tap((pixel[0] - x) * self.world[0] / w, (pixel[1] - y) * self.world[1] / h)

    def draw(self, screen, game):
        """Рисует игру на весь экран; в сенсорном режиме добавляет и связывает кнопки."""
        width, height = screen.window.size
        world = game.project["size"]
        actions = used_actions(game.project, game.objects, game.scene) if screen.touch else set()
        custom = game.project["touch"] != new_project()["touch"]
        area_h = height
        if actions and height > width:
            # Вертикальный экран: кнопки под сценой, а не поверх неё
            area_h = height - round((230 if actions & {"up", "down"} else 130) * screen.k)
        self.rect, self.pads, self.world = letterbox(width, area_h, *world), [], world
        game.draw(screen.r, self.rect)
        if not screen.touch:
            return
        screen.r.view((0, 0, width, height), (width, height))
        if custom and actions:
            # Зоны из файла проекта важнее автоматической раскладки
            pads = {a: (x * width, y * height, w * width, h * height)
                    for a, (x, y, w, h) in game.project["touch"].items()}
            hit = pads
        else:
            pads = pad_layout(actions, width, height, screen.k)
            slack = 2 * screen.k  # зона чуть больше рисунка, соседние не пересекаются
            hit = {a: (x - slack, y - slack, w + slack * 2, h + slack * 2) for a, (x, y, w, h) in pads.items()}
        self.pads = list(hit.values())
        game.input.zones = {a: (x / width, y / height, w / width, h / height) for a, (x, y, w, h) in hit.items()}
        size = 30 * screen.k
        for name, (x, y, w, h) in pads.items():
            down = game.input.down(name)
            d = min(w, h, 100 * screen.k)
            cx, cy = x + w / 2, y + h / 2
            screen.r.quad(cx, cy, d, d, (255, 255, 255, 120 if down else 55), 1.0)
            label = LABELS.get(name, name[:6])
            screen.r.text(label, cx - screen.r.text_width(label, size) / 2, cy - size * 0.34, size)

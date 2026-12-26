"""Управляет редактором настоящими событиями pygame — так же, как мышь и клавиатура."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fuse.app import App  # noqa: E402
from fuse.platform import Window  # noqa: E402
from fuse.ui import H, W  # noqa: E402
import pygame  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Driver:
    def __init__(self, path=None, root=ROOT):
        self.window = Window("fuse-test", W, H)
        self.app = App(root, self.window)
        if path:
            self.app.open_editor(path)
        self.frame()

    @property
    def editor(self):
        return self.app.screen

    def frame(self, count=1):
        for _ in range(count):
            self.app.tick(1)

    def post(self, kind, **data):
        pygame.event.post(pygame.event.Event(kind, **data))

    def key(self, name, down=True):
        code = pygame.key.key_code(name)
        self.post(pygame.KEYDOWN if down else pygame.KEYUP, key=code, mod=0)

    def mouse(self, pos, button=1):
        self.post(pygame.MOUSEBUTTONDOWN, pos=(int(pos[0]), int(pos[1])), button=button)
        self.post(pygame.MOUSEBUTTONUP, pos=(int(pos[0]), int(pos[1])), button=button)
        self.frame()

    def drag(self, source, target):
        self.frame()
        for widget in (source, target):
            if widget not in self.editor.areas:
                raise AssertionError(f"нет виджета для drag: {widget}")
        sx, sy, sw, sh = self.editor.areas[source][0]
        tx, ty, tw, th = self.editor.areas[target][0]
        start = (int(sx + sw / 2), int(sy + sh / 2))
        finish = (int(tx + tw / 2), int(ty + th / 2))
        self.post(pygame.MOUSEBUTTONDOWN, pos=start, button=1)
        self.frame()
        self.post(pygame.MOUSEMOTION, pos=finish,
                  rel=(finish[0] - start[0], finish[1] - start[1]), buttons=(1, 0, 0))
        self.frame()
        preview = (self.editor.block_drag, self.editor.block_drop_target)
        self.post(pygame.MOUSEBUTTONUP, pos=finish, button=1)
        self.frame()
        return preview

    def finger_drag(self, source, target, finger_id=1):
        self.frame()
        for widget in (source, target):
            if widget not in self.editor.areas:
                raise AssertionError(f"нет виджета для finger drag: {widget}")
        sx, sy, sw, sh = self.editor.areas[source][0]
        tx, ty, tw, th = self.editor.areas[target][0]
        width, height = self.window.size
        k = self.editor.k

        def normalized(point):
            return point[0] * k / width, point[1] * k / height

        start = normalized((sx + sw / 2, sy + sh / 2))
        finish = normalized((tx + tw / 2, ty + th / 2))
        self.post(pygame.FINGERDOWN, finger_id=finger_id, x=start[0], y=start[1],
                  dx=0.0, dy=0.0, pressure=1.0)
        self.frame()
        self.post(pygame.FINGERMOTION, finger_id=finger_id, x=finish[0], y=finish[1],
                  dx=finish[0] - start[0], dy=finish[1] - start[1], pressure=1.0)
        self.frame()
        preview = (self.editor.block_drag, self.editor.block_drop_target)
        self.post(pygame.FINGERUP, finger_id=finger_id, x=finish[0], y=finish[1],
                  dx=0.0, dy=0.0, pressure=0.0)
        self.frame()
        return preview

    def click(self, widget):
        self.frame()
        if widget not in self.editor.areas:
            self.editor.scroll = 0
            self.frame()
            while widget not in self.editor.areas:
                before = self.editor.scroll
                self.post(pygame.MOUSEWHEEL, x=0, y=-3, flipped=False)
                self.frame(2)
                if self.editor.scroll == before:
                    raise AssertionError(f"нет виджета {widget}")
        (x, y, w, h), _ = self.editor.areas[widget]
        self.mouse((x + min(w, 20) / 2 + 2, y + h / 2))

    def enter(self, widget, text):
        self.click(widget)
        for _ in range(80):
            self.post(pygame.KEYDOWN, key=pygame.K_BACKSPACE, mod=0)
        self.post(pygame.TEXTINPUT, text=text)
        self.key("return")
        self.frame()
        assert not self.editor.message, self.editor.message

    def cycle(self, widget, wanted, read):
        for _ in range(12):
            if read() == wanted:
                return
            self.click(widget)
        raise AssertionError(f"{widget}: нет значения {wanted}")

    def place(self, type_name, x, y):
        if self.editor.brush != type_name:
            self.click(f"type.{type_name}")
        sx, sy, sw, _ = self.editor.scene_rect()
        k = sw / self.editor.model.data["size"][0]
        self.mouse((sx + x * k + 0.5, sy + y * k + 0.5))

    def add(self, rule, section, op):
        self.click(f"rule.{rule}.add_{section}")
        self.click(f"pick.{op}")

    def set(self, rule, section, index, arg, value):
        item = self.editor.model.find_rule(rule)[0][section][index]
        widget = f"rule.{rule}.{section}.{index}.a{arg}"
        choices = self.editor.model.choices(
            {"add_global": "var"}.get(item["op"], "type") if arg == 0 else "", [])
        if choices and value in choices:
            self.cycle(widget, value,
                       lambda: self.editor.model.find_rule(rule)[0][section][index]["args"][arg])
        else:
            self.enter(widget, value)

    def shot(self, path):
        self.editor.draw()
        pygame.image.save(self.editor.r.screenshot(), path)

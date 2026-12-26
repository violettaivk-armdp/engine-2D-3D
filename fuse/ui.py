"""Общая основа экранов: полотно под размер окна, жесты мышью и пальцем, прокрутка."""
import math

import pygame

W, H = 1280, 720  # начальный размер окна на компьютере и опорный размер интерфейса
TOUCH_SHORT = 420  # единиц по короткой стороне телефона: кнопка 44 ед. — около 7 мм
SLOP = 10  # на столько палец может дрогнуть, и это всё ещё нажатие, а не прокрутка
BG, CARD, CHIP, ACCENT = (20, 22, 30), (34, 38, 52), (52, 58, 78), (64, 110, 200)
GOOD, BAD, DIM = (46, 130, 80), (190, 70, 70), (140, 146, 165)


def inside(rect, pos):
    return rect[0] <= pos[0] < rect[0] + rect[2] and rect[1] <= pos[1] < rect[1] + rect[3]


class Flow:
    """Расставляет виджеты слева направо и переносит на новую строку."""

    def __init__(self, x, y, right, step):
        self.left, self.x, self.y, self.right, self.step = x, x, y, right, step

    def place(self, width):
        if self.x > self.left and self.x + width > self.right:
            self.newline()
        pos = self.x, self.y
        self.x += width + 4
        return pos

    def newline(self):
        self.x, self.y = self.left, self.y + self.step


class Screen:
    """Оболочка знает об экране только эти методы."""
    title = "Fuse"

    def __init__(self, app):
        self.app, self.window, self.r = app, app.window, app.renderer
        self.areas, self.regions = {}, []
        self.k, self.W, self.H = 1.0, W, H
        self.message = ""
        self.pointer = None  # один активный палец или кнопка мыши
        self.last_pos = None

    # --- размеры ----------------------------------------------------------
    @property
    def touch(self):
        return self.window.touch

    @property
    def bh(self):
        return 44 if self.touch else 24

    @property
    def font(self):
        return 22 if self.touch else 18

    @property
    def row(self):
        return self.bh + (6 if self.touch else 4)

    def layout(self):
        """Полотно повторяет пропорции окна, поэтому чёрных полос в интерфейсе нет."""
        width, height = self.window.size
        if self.touch:
            self.k = min(width, height) / TOUCH_SHORT
        else:
            self.k = min(width / W, height / H)
        self.k = max(self.k, 0.1)
        self.W, self.H = width / self.k, height / self.k

    def begin_ui(self):
        self.layout()
        self.areas, self.regions = {}, []
        self.ui_view()
        self.r.box(0, 0, self.W, self.H, BG)

    def ui_view(self):
        self.r.view((0, 0, *self.window.size), (self.W, self.H))

    def to_ui(self, pos):
        return pos[0] / self.k, pos[1] / self.k

    def to_pixels(self, rect):
        return tuple(round(v * self.k) for v in rect)

    # --- жесты ------------------------------------------------------------
    def handle(self, e):
        kind = e.type
        if kind in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION):
            if getattr(e, "touch", False):
                return  # копия касания, само касание придёт отдельно
            pos = self.to_ui(e.pos)
            if kind == pygame.MOUSEMOTION:
                self.move("mouse", pos)
            elif e.button in (1, 3):
                if kind == pygame.MOUSEBUTTONDOWN:
                    self.press("mouse", pos, e.button)
                else:
                    self.release("mouse", pos)
        elif kind in (pygame.FINGERDOWN, pygame.FINGERMOTION, pygame.FINGERUP):
            width, height = self.window.size
            pos = self.to_ui((e.x * width, e.y * height))
            if kind == pygame.FINGERDOWN:
                self.press(e.finger_id, pos, 1)
            elif kind == pygame.FINGERMOTION:
                self.move(e.finger_id, pos)
            else:
                self.release(e.finger_id, pos)
        elif kind == pygame.MOUSEWHEEL:
            self.wheel(-e.y * 60)
        elif kind == pygame.WINDOWFOCUSLOST:
            self.cancel()

    def cancel(self):
        self.pointer = None

    def area_at(self, pos):
        # С конца: нарисованное позже лежит сверху
        return next((k for k, (rect, _) in reversed(list(self.areas.items())) if inside(rect, pos)), None)

    def press(self, ident, pos, button):
        if button == 1 and self.area_at(pos) is None:
            self.on_touch_down(pos)  # каждый палец: игра принимает нажатия, пока другой держит кнопку
        if self.pointer:
            return
        self.last_pos = pos
        key = self.area_at(pos)
        if key is None and not self.regions:
            return  # палец на игровой кнопке не должен мешать нажать «Меню» или «Стоп» другим
        self.pointer = {"id": ident, "start": pos, "last": pos, "button": button,
                        "key": key, "moved": False, "drag": False}
        self.pointer["drag"] = bool(self.on_press(key, pos, button))

    def move(self, ident, pos):
        p = self.pointer
        if not p or p["id"] != ident:
            return
        self.last_pos = pos
        slop = SLOP if self.touch else 4
        if not p["moved"] and math.dist(pos, p["start"]) > slop:
            p["moved"] = True
        if p["drag"]:
            self.on_drag(pos)
        elif p["moved"]:
            self.scroll_at(p["start"], p["last"][1] - pos[1])
        if p["moved"]:
            p["last"] = pos

    def release(self, ident, pos):
        p = self.pointer
        if not p or p["id"] != ident:
            return
        self.pointer = None
        # Действие по отпусканию: прокрутка, начатая на кнопке, не должна её нажимать
        if not p["moved"]:
            self.on_tap(p["key"], p["start"], p["button"])
        self.on_release()

    def on_touch_down(self, pos):
        pass

    def on_press(self, key, pos, button):
        """True — это перетаскивание, а не прокрутка."""
        return False

    def on_drag(self, pos):
        pass

    def on_release(self):
        pass

    def on_tap(self, key, pos, button):
        if key in self.areas:
            self.areas[key][1]()

    # --- прокрутка --------------------------------------------------------
    def region(self, rect, attr, content):
        """Объявляет прокручиваемую область; смещение хранится в атрибуте attr."""
        limit = max(content - rect[3], 0)
        setattr(self, attr, min(max(getattr(self, attr), 0), limit))
        self.regions.append((rect, attr, limit))

    def scroll_at(self, pos, delta):
        for rect, attr, limit in reversed(self.regions):
            if inside(rect, pos):
                setattr(self, attr, min(max(getattr(self, attr) + delta, 0), limit))
                return

    def wheel(self, delta):
        scrollable = [r for r in self.regions if r[2] > 0]
        if not scrollable:
            return
        rect, attr, limit = next(
            (r for r in reversed(scrollable) if self.last_pos and inside(r[0], self.last_pos)), scrollable[0])
        setattr(self, attr, min(max(getattr(self, attr) + delta, 0), limit))

    # --- прочее -----------------------------------------------------------
    def step(self):
        self.window.input.end_step()

    def back(self):
        """True — «назад» обработано внутри экрана, уходить в меню не нужно."""
        return False

    def may_leave(self):
        return True

    def button_width(self, label, size=None):
        return max(self.r.text_width(label, size or self.font) + (20 if self.touch else 14),
                   44 if self.touch else 34)

    def button(self, key, label, x, y, on_click, color=CHIP, clip=None, size=None):
        size = size or self.font
        width, height = self.button_width(label, size), self.bh
        rect = (x, y, width, height)
        if self.pointer and self.pointer["key"] == key and not self.pointer["moved"]:
            color = tuple(min(c + 45, 255) for c in color[:3])
        self.r.box(*rect, color)
        self.r.text(label, x + (width - self.r.text_width(label, size)) / 2, y + (height - size * 0.68) / 2, size)
        if clip:
            top, bottom = max(y, clip[1]), min(y + height, clip[1] + clip[3])
            if bottom - top < height / 2:
                return width + 4
            rect = (x, top, width, bottom - top)
        self.areas[key] = (rect, on_click)
        return width + 4

    def fit(self, text, width, size):
        """Обрезает строку под ширину."""
        if self.r.text_width(text, size) <= width:
            return text
        while text and self.r.text_width(text + "…", size) > width:
            text = text[:-1]
        return text + "…"

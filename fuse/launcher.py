"""Стартовое меню: всё доступно мышью или пальцем, без командной строки."""
import os

from . import project as projects
from .ui import ACCENT, BAD, CARD, DIM, GOOD, Flow, Screen

FOLDERS = ("projects", "examples")


class Launcher(Screen):
    def __init__(self, app, message=""):
        super().__init__(app)
        self.message = message
        self.scroll = 0
        self.found = self.scan()

    def scan(self):
        paths = []
        for folder in FOLDERS:
            directory = os.path.join(self.app.root, folder)
            if os.path.isdir(directory):
                paths += [os.path.join(directory, n) for n in os.listdir(directory) if n.endswith(".json")]
        # Последний изменённый сверху: обычно продолжают именно его
        return sorted(paths, key=os.path.getmtime, reverse=True)

    def create(self):
        directory = os.path.join(self.app.root, "projects")
        os.makedirs(directory, exist_ok=True)
        number = 1
        # Имя выбирается само: на телефоне ввод текста до открытия редактора только мешает
        while os.path.exists(path := os.path.join(directory, f"project_{number}.json")):
            number += 1
        projects.save(path, projects.new_project(f"project_{number}"))
        self.app.open_editor(path)

    def draw(self):
        self.begin_ui()
        margin = 8 if self.touch else 40
        title = 36 if self.touch else 52
        self.r.text("Fuse", margin, margin + 6, title)
        head = Flow(margin + self.r.text_width("Fuse", title) + 20, margin, self.W - margin, self.row)
        for key, label, fn, color in (("menu.new", "+ Новый проект", self.create, ACCENT),
                                      ("menu.quit", "Выход", self.app.quit, BAD)):
            self.button(key, label, *head.place(self.button_width(label, 22)), fn, color, size=22)
        y = head.y + self.row
        if self.message:
            self.r.text(self.fit(self.message, self.W - 2 * margin, 20), margin, y + 4, 20, (255, 170, 90))
            y += 26
        area = (0, y + 4, self.W, self.H - y - 4)
        row = self.bh + 14
        self.region(area, "scroll", len(self.found) * row + 8)
        self.r.clip(self.to_pixels(area))
        width = min(self.W - 2 * margin, 1000)
        buttons = self.button_width("Играть") + self.button_width("Редактор") + 12
        for index, path in enumerate(self.found):
            top = area[1] + 4 + index * row - self.scroll
            if top + row < area[1] or top > self.H:
                continue
            name = os.path.relpath(path, self.app.root).replace(os.sep, "/")
            self.r.box(margin, top, width, self.bh + 8, CARD)
            self.r.text(self.fit(name, width - buttons - 20, 22), margin + 10, top + (self.bh + 8 - 15) / 2, 22)
            x = margin + width - buttons
            x += self.button(f"play.{name}", "Играть", x, top + 4, lambda p=path: self.app.open_play(p), GOOD, area)
            self.button(f"edit.{name}", "Редактор", x + 4, top + 4, lambda p=path: self.app.open_editor(p), ACCENT, area)
        if not self.found:
            self.r.text("Проектов пока нет — создайте новый", margin, area[1] + 8, 22, DIM)
        self.r.clip()

"""Оболочка: одно окно, один GL-контекст и один главный цикл для всех экранов."""
import argparse
import os
import sys

import pygame

from . import project as projects
from .controls import Controls
from .platform import Window
from .runtime import DT, Game
from .ui import H, W, Screen

BACK_KEYS = (pygame.K_ESCAPE, pygame.K_AC_BACK)
LOAD_ERRORS = (projects.ProjectError, OSError, ValueError, KeyError, TypeError, AttributeError)


class Player(Screen):
    def __init__(self, app, path):
        super().__init__(app)
        data = projects.load(path)
        self.title = data["name"]
        self.game = Game(data, self.window.input, self.window.audio,
                         base_dir=os.path.dirname(os.path.abspath(path)), save_path=path + ".save")
        self.controls = Controls()

    def step(self):
        self.game.step()

    def on_touch_down(self, pos):
        self.controls.tap(self.game, (pos[0] * self.k, pos[1] * self.k))

    def draw(self):
        self.layout()
        self.areas = {}
        width, height = self.window.size
        self.controls.draw(self, self.game)
        if self.touch:
            self.ui_view()
            self.button("play.menu", "Меню", self.W - self.button_width("Меню") - 8, 8,
                        self.app.leave_to_menu, (52, 58, 78, 180))
        errors = [str(e) for e in self.game.errors] + list(self.game.runtime_errors.values())
        if errors:
            # Ошибки видны и без консоли — на Android и при двойном клике её нет
            self.ui_view()
            for line, text in enumerate(errors[:5]):
                self.r.text(text[:100], 8, 8 + line * 20, 20, (255, 120, 120))


class App:
    def __init__(self, root, window):
        from .gfx import Renderer  # OpenGL импортируется после выбора платформы
        self.root, self.window = root, window
        self.renderer = Renderer(window.profile)
        self.screen = None
        self.show_menu()

    def switch(self, screen):
        self.screen = screen
        pygame.display.set_caption(f"Fuse — {screen.title}")
        # Нажатие, открывшее экран, не должно сработать ещё раз уже внутри него
        self.window.input.end_step()

    def show_menu(self, message=""):
        from .launcher import Launcher
        self.switch(Launcher(self, message))

    def _open(self, factory, path):
        try:
            self.switch(factory(self, path))
        except LOAD_ERRORS as err:
            self.show_menu(f"Не открыт {os.path.basename(path)}: {err}")

    def open_play(self, path):
        self._open(Player, path)

    def open_editor(self, path):
        from .editor import Editor
        self._open(Editor, path)

    def quit(self):
        if self.screen.may_leave():
            self.window.running = False

    def leave_to_menu(self):
        if self.screen.may_leave():
            self.show_menu()

    def back(self):
        from .launcher import Launcher
        if self.screen.back():
            return
        if isinstance(self.screen, Launcher):
            self.quit()
        else:
            self.leave_to_menu()

    def close(self):
        """Release game jobs and vector GPU resources before destroying the window."""
        game = getattr(self.screen, "game", None)
        if game is not None:
            game.close()
        self.renderer.close_vector_renderer(context_current=True)

    def tick(self, steps=1):
        """Один кадр. Тесты вызывают его же, поэтому проверяют настоящий цикл."""
        for event in self.window.poll():
            if event.type == pygame.QUIT:
                # Окно закрывается, только если экран не держит несохранённую работу
                self.window.running = True
                self.quit()
            elif event.type == pygame.KEYDOWN and event.key in BACK_KEYS:
                self.back()
            else:
                self.screen.handle(event)
        for _ in range(steps):
            if self.window.paused:
                self.window.input.end_step()
            else:
                self.screen.step()
        self.renderer.begin(*self.window.size)
        self.screen.draw()
        self.renderer.end_frame()
        pygame.display.flip()

    def run(self, max_frames=None):
        accumulator, frames = 0.0, 0
        while self.window.running and (max_frames is None or frames < max_frames):
            # Потолок долга: после паузы игра не должна «догонять» секунды
            accumulator = min(accumulator + self.window.clock.tick(60) / 1000, 5 * DT)
            steps = int(accumulator / DT)
            accumulator -= steps * DT
            self.tick(steps)
            frames += 1


def main(argv=None, root=None):
    parser = argparse.ArgumentParser(prog="main.py", description="Без аргументов открывается меню проектов.")
    parser.add_argument("mode", nargs="?", default="menu", choices=("menu", "edit", "play"))
    parser.add_argument("project", nargs="?", help="путь к .json; edit создаёт отсутствующий при сохранении")
    parser.add_argument("--frames", type=int, help="выйти после N кадров (для проверок)")
    args = parser.parse_args(argv)
    if args.mode != "menu" and not args.project:
        parser.error(f"для режима {args.mode} нужен путь к проекту")
    if args.mode == "play":
        try:
            projects.load(args.project)
        except LOAD_ERRORS as err:
            # Для скриптов важен код возврата, а не окно с сообщением
            print(f"Не открыт {args.project}: {err}", file=sys.stderr)
            return 2
    root = root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    window = Window("Fuse", W, H)
    app = None
    try:
        app = App(root, window)
        if args.mode == "edit":
            app.open_editor(os.path.abspath(args.project))
        elif args.mode == "play":
            app.open_play(os.path.abspath(args.project))
        app.run(args.frames)
    finally:
        try:
            if app is not None:
                app.close()
        finally:
            window.close()
    return 0

"""Рисует эталонную сцену в профиле из FUSE_GL — для сравнения ES и desktop."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fuse.platform import Window  # noqa: E402
from fuse import project as projects  # noqa: E402
from fuse.runtime import Game  # noqa: E402
import pygame  # noqa: E402

window = Window("probe", 960, 540)
from fuse.gfx import Renderer  # noqa: E402

renderer = Renderer(window.profile)
game = Game(projects.load(sys.argv[1]), window.input)
for effect in ("none", "crt"):
    game.effect = (effect, 1.0)
    renderer.begin(960, 540)
    game.draw(renderer, (0, 0, 960, 540))
    pygame.image.save(renderer.screenshot(), f"{sys.argv[2]}_{effect}.png")
print(window.profile)

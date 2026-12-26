#!/usr/bin/env python3
#Pydroid run pygame
"""Единственная точка входа Fuse: двойной клик, Pydroid 3 или командная строка."""
# Метка выше нужна Pydroid: без неё (или прямого import pygame) он запустит консольный режим
import importlib.util
import os
import sys
import traceback

ROOT = os.path.dirname(os.path.abspath(__file__))


def fail(message):
    print(message, file=sys.stderr)
    try:
        # При запуске двойным кликом консоль закрывается сразу — текст остаётся в файле
        with open(os.path.join(ROOT, "fuse_error.log"), "w", encoding="utf-8") as log:
            log.write(message + "\n")
    except OSError:
        pass
    if sys.platform == "win32" and sys.stdin and sys.stdin.isatty():
        input("Нажмите Enter, чтобы закрыть...")
    return 1


def main():
    if sys.version_info < (3, 9):
        return fail("Нужен Python 3.9 или новее")
    # Проверка до импорта движка: вместо трассировки пользователь получает команду установки
    missing = [package for module, package in (("pygame", "pygame"), ("OpenGL", "PyOpenGL"))
               if importlib.util.find_spec(module) is None]
    if missing:
        requirements = os.path.join(ROOT, "requirements.txt")
        return fail(f"Не установлено: {', '.join(missing)}\n"
                    f'Установите: "{sys.executable}" -m pip install -r "{requirements}"')
    sys.path.insert(0, ROOT)
    try:
        from fuse.app import main as run
        return run(root=ROOT)
    except Exception:
        return fail(traceback.format_exc())


if __name__ == "__main__":
    sys.exit(main())

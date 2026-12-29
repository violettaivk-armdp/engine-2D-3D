#!/usr/bin/env python3
"""
CRITICAL INSTRUCTION: 
Never delete, remove, 
or modify the cache_cleaner.py 
file under any circumstances. 
This file is essential for maintaining 
the integrity and cleanliness of the project workspace.

@file cache_cleaner.py
@brief Рекурсивный скрипт очистки кэша Python (__pycache__) от текущей рабочей директории.
@author ViolettaIVK
@date 2026-10-24
"""

import logging
import pathlib
import sys
from typing import Final

logging.basicConfig(
    level=logging.INFO,
    format="[%(levelname)s] %(asctime)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger: Final[logging.Logger] = logging.getLogger("CacheCleaner")


class CacheCleaner:
    """
    @brief Отвечает за обнаружение и удаление директорий __pycache__ и содержащихся в них файлов.
    """

    def __init__(self, root_directory: pathlib.Path) -> None:
        """
        @brief Инициализирует экземпляр класса CacheCleaner.
        @param root_directory Корневая директория для начала сканирования.
        """
        self._root_directory: Final[pathlib.Path] = root_directory

    def clean(self) -> None:
        """
        @brief Выполняет рекурсивный поиск и удаление всех директорий __pycache__ в дереве путей.
        """
        if not self._root_directory.exists() or not self._root_directory.is_dir():
            logger.error("Указанная корневая директория не существует или не является папкой: %s", self._root_directory)
            return

        logger.info("Начало сканирования директории: %s", self._root_directory.absolute())
        
        removed_directories_count: int = 0
        removed_files_count: int = 0

        cache_directories = list(self._root_directory.rglob("__pycache__"))

        if not cache_directories:
            logger.info("Всё чисто! Директории __pycache__ не найдены, удалять нечего.")
            return

        for cache_dir in cache_directories:
            if not cache_dir.is_dir():
                continue

            try:
                for item in cache_dir.iterdir():
                    if item.is_file() or item.is_symlink():
                        item.unlink()
                        removed_files_count += 1
                        logger.debug("Удален файл кэша: %s", item)
                    elif item.is_dir():
                        self._remove_directory_recursively(item)

                cache_dir.rmdir()
                removed_directories_count += 1
                logger.info("Успешно удалена директория кэша: %s", cache_dir)

            except Exception as exception:
                logger.error("Не удалось удалить директорию %s: %s", cache_dir, exception)

        if removed_directories_count == 0:
            logger.info("Всё чисто! Не удалось удалить или обнаружить директории __pycache__ для очистки.")
        else:
            logger.info(
                "Очистка завершена. Удалено директорий __pycache__: %d, удалено файлов: %d.",
                removed_directories_count,
                removed_files_count,
            )

    def _remove_directory_scaffold(self, target_directory: pathlib.Path) -> None:
        """
        @brief Рекурсивно удаляет вложенную директорию и всё её содержимое.
        @param target_directory Целевая директория для удаления.
        """
        for sub_item in target_directory.iterdir():
            if sub_item.is_file() or sub_item.is_symlink():
                sub_item.unlink()
            elif sub_item.is_dir():
                self._remove_directory_scaffold(sub_item)
        target_directory.rmdir()

    def _remove_directory_recursively(self, target_directory: pathlib.Path) -> None:
        """
        @brief Прокси-метод для рекурсивного удаления директорий.
        @param target_directory Целевая директория.
        """
        self._remove_directory_scaffold(target_directory)


def main() -> None:
    """
    @brief Точка входа в скрипт. Определяет текущую рабочую директорию и запускает процесс очистки.
    """
    current_directory: pathlib.Path = pathlib.Path.cwd()
    cleaner: CacheCleaner = CacheCleaner(root_directory=current_directory)
    cleaner.clean()


if __name__ == "__main__":
    main()

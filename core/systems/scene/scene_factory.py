"""Factory registry for configured scenes."""

from collections.abc import Callable, Mapping
from threading import RLock
from typing import Any

from .scene import Scene


class SceneFactory:
    def __init__(self) -> None:
        self._builders: dict[str, Callable[[Any], Scene]] = {}
        self._lock = RLock()

    def register(self, key: str, builder: Callable[[Any], Scene], *, replace: bool = False) -> None:
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Scene key must be a non-empty string")
        if not callable(builder):
            raise TypeError("Scene builder must be callable")
        with self._lock:
            if key in self._builders and not replace:
                raise ValueError(f"Scene factory key already registered: {key}")
            self._builders[key] = builder

    def unregister(self, key: str) -> bool:
        with self._lock:
            return self._builders.pop(key, None) is not None

    def contains(self, key: str) -> bool:
        with self._lock:
            return key in self._builders

    def create(self, key: str, payload: Any = None) -> Scene:
        with self._lock:
            builder = self._builders.get(key)
        if builder is None:
            raise KeyError(f"Unknown scene configuration: {key}")
        scene = builder(payload)
        if not isinstance(scene, Scene):
            raise TypeError(f"Scene builder {key!r} did not return a Scene")
        return scene

    def snapshot(self) -> Mapping[str, Callable[[Any], Scene]]:
        with self._lock:
            return dict(self._builders)

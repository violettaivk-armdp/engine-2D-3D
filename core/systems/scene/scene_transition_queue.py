""""FIFO queue for scene changes committed at a safe frame boundary."""

from collections import deque
from threading import RLock

from .scene_transition import SceneTransition


class SceneTransitionQueue:
    def __init__(self) -> None:
        self._items: deque[SceneTransition] = deque()
        self._lock = RLock()

    def enqueue(self, transition: SceneTransition) -> None:
        if not isinstance(transition, SceneTransition):
            raise TypeError("transition must be a SceneTransition")
        with self._lock:
            self._items.append(transition)

    def peek(self) -> SceneTransition | None:
        """Return the next transition without removing it."""
        with self._lock:
            return self._items[0] if self._items else None

    def dequeue(self) -> SceneTransition | None:
        with self._lock:
            return self._items.popleft() if self._items else None

    def snapshot(self) -> tuple[SceneTransition, ...]:
        with self._lock:
            return tuple(self._items)

    def clear(self) -> tuple[SceneTransition, ...]:
        with self._lock:
            items = tuple(self._items)
            self._items.clear()
            return items

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)

    def __bool__(self) -> bool:
        return len(self) > 0
"
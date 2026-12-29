"""FIFO event queue with optional bounded capacity."""

from collections import deque
from threading import RLock
from typing import Any


class EventQueue:
    def __init__(self, max_size: int | None = None):
        if max_size is not None and max_size < 1:
            raise ValueError("max_size must be positive")
        self._items = deque()
        self._max_size = max_size
        self._lock = RLock()

    def put(self, event: Any) -> None:
        with self._lock:
            if self._max_size is not None and len(self._items) >= self._max_size:
                raise OverflowError("event queue capacity reached")
            self._items.append(event)

    def get(self) -> Any:
        with self._lock:
            if not self._items:
                raise IndexError("event queue is empty")
            return self._items.popleft()

    def drain(self, limit: int | None = None) -> list[Any]:
        if limit is not None and limit < 0:
            raise ValueError("limit must be non-negative")
        with self._lock:
            count = len(self._items) if limit is None else min(limit, len(self._items))
            return [self._items.popleft() for _ in range(count)]

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

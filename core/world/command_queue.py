"""Thread-safe command handoff to a World owner thread."""
from __future__ import annotations

from collections import deque
from concurrent.futures import Future
from threading import Lock, get_ident
from typing import Callable


class WorldCommandQueue:
    """Queues mutations for deterministic execution by the World owner."""

    def __init__(self):
        self.owner_thread_id = get_ident()
        self._commands = deque()
        self._lock = Lock()
        self._closed = False

    def dispatch(self, callback: Callable, *args, **kwargs) -> Future:
        if not callable(callback):
            raise TypeError("callback must be callable")
        future = Future()
        with self._lock:
            if self._closed:
                future.set_exception(RuntimeError("World command queue is closed"))
                return future
            self._commands.append((future, callback, args, kwargs))
        return future

    def drain(self, *, limit: int | None = None) -> int:
        if get_ident() != self.owner_thread_id:
            raise RuntimeError("World commands must be drained on the owner thread")
        if limit is not None and limit < 0:
            raise ValueError("limit must be non-negative")
        with self._lock:
            count = len(self._commands) if limit is None else min(limit, len(self._commands))
            batch = [self._commands.popleft() for _ in range(count)]

        processed = 0
        for future, callback, args, kwargs in batch:
            if future.set_running_or_notify_cancel():
                try:
                    future.set_result(callback(*args, **kwargs))
                except BaseException as exc:
                    future.set_exception(exc)
            processed += 1
        return processed

    def close(self) -> None:
        with self._lock:
            self._closed = True
            pending = tuple(self._commands)
            self._commands.clear()
        for future, _, _, _ in pending:
            if not future.done():
                future.set_exception(RuntimeError("World was disposed before command execution"))

"""Typed event envelope and thread-safe publish/subscribe hub."""

from dataclasses import dataclass, field
from collections import defaultdict
from collections.abc import Callable
from threading import RLock
from typing import Any
from uuid import UUID, uuid4


@dataclass(frozen=True, slots=True)
class Event:
    name: str
    payload: Any = None
    event_id: UUID = field(default_factory=uuid4)
    timestamp: float | None = None

    def __post_init__(self):
        if not self.name or not self.name.strip():
            raise ValueError("event name must be non-empty")


class Subscription:
    def __init__(self, hub: "EventHub", name: str, token: UUID):
        self._hub, self._name, self._token = hub, name, token
        self._active = True

    def cancel(self) -> None:
        if self._active:
            self._hub.unsubscribe(self._name, self._token)
            self._active = False


class EventHub:
    def __init__(self):
        self._handlers: dict[str, dict[UUID, Callable[[Event], None]]] = defaultdict(dict)
        self._lock = RLock()

    def subscribe(self, name: str, handler: Callable[[Event], None]) -> Subscription:
        if not callable(handler):
            raise TypeError("handler must be callable")
        if not name or not name.strip():
            raise ValueError("event name must be non-empty")
        token = uuid4()
        with self._lock:
            self._handlers[name][token] = handler
        return Subscription(self, name, token)

    def unsubscribe(self, name: str, token: UUID) -> None:
        with self._lock:
            handlers = self._handlers.get(name)
            if handlers is not None:
                handlers.pop(token, None)
                if not handlers:
                    self._handlers.pop(name, None)

    def publish(self, event: Event | str, payload: Any = None) -> int:
        if isinstance(event, str):
            event = Event(event, payload)
        with self._lock:
            handlers = tuple(self._handlers.get(event.name, {}).values())
        for handler in handlers:
            handler(event)
        return len(handlers)

    def clear(self) -> None:
        with self._lock:
            self._handlers.clear()

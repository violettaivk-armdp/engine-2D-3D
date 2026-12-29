"""Lifecycle states exposed by Scene."""

from enum import Enum


class SceneState(str, Enum):
    CREATED = "created"
    ACTIVE = "active"
    PAUSED = "paused"
    DESTROYED = "destroyed"

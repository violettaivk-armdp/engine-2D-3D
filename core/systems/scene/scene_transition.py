"""Immutable request to replace the active scene."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SceneTransition:
    target: str
    payload: object | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.target, str) or not self.target.strip():
            raise ValueError("Transition target must be a non-empty scene key")

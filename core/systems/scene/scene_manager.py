""""Active scene ownership and safe scene replacement."""

from threading import RLock

from core.lifecycle import LifecycleState
from .scene import Scene
from .scene_factory import SceneFactory
from .scene_transition import SceneTransition
from .scene_transition_queue import SceneTransitionQueue


class SceneManager:
    def __init__(self, factory: SceneFactory | None = None,
                 transition_queue: SceneTransitionQueue | None = None) -> None:
        self.factory = factory if factory is not None else SceneFactory()
        self.transitions = (
            transition_queue if transition_queue is not None else SceneTransitionQueue()
        )
        self._active: Scene | None = None
        self._lock = RLock()
        self._committing = False

    @property
    def active_scene(self) -> Scene | None:
        with self._lock:
            return self._active

    def set_initial(self, scene: Scene) -> None:
        if not isinstance(scene, Scene):
            raise TypeError("scene must be a Scene")
        with self._lock:
            if self._active is not None:
                raise RuntimeError("An active scene is already assigned")
            if scene.state is LifecycleState.NEW:
                scene.initialize()
            scene.start()
            self._active = scene

    def request_transition(self, target: str, payload: object | None = None) -> None:
        self.transitions.enqueue(SceneTransition(target, payload))

    def commit_pending(self, *, limit: int | None = None) -> int:
        """Apply queued transitions; failed transitions remain pending for retry."""
        if limit is not None and limit < 0:
            raise ValueError("limit must be non-negative")
        with self._lock:
            if self._committing:
                raise RuntimeError("Scene transitions cannot be committed recursively")
            self._committing = True
            applied = 0
            try:
                while self.transitions and (limit is None or applied < limit):
                    transition = self.transitions.peek()
                    if transition is None:
                        break
                    self._replace(transition)
                    removed = self.transitions.dequeue()
                    if removed is not transition:
                        raise RuntimeError("Scene transition queue changed during commit")
                    applied += 1
                return applied
            finally:
                self._committing = False

    def _replace(self, transition: SceneTransition) -> None:
        candidate = self.factory.create(transition.target, transition.payload)
        try:
            candidate.initialize()
            candidate.start()
        except BaseException:
            candidate.dispose()
            raise

        old = self._active
        if old is not None:
            try:
                old.stop()
            except BaseException:
                try:
                    candidate.stop()
                finally:
                    candidate.dispose()
                raise
        self._active = candidate
        if old is not None:
            old.dispose()

    def close(self) -> None:
        with self._lock:
            scene, self._active = self._active, None
        self.transitions.clear()
        if scene is not None:
            if scene.state is LifecycleState.STARTED:
                scene.stop()
            scene.dispose()
"
"""World-owned entity identity, hierarchy and component composition."""
from __future__ import annotations

from .transform import Transform


class Entity:
    def __init__(self, entity_id: int, name: str | None = None):
        self.id = int(entity_id)
        self.name = name or f"Entity-{entity_id}"
        self.transform = Transform()
        self.world = None
        self.parent = None
        self.children: list[Entity] = []
        self._components: dict[type, object] = {}
        self._active = True
        self.destroyed = False

    @property
    def active(self): return self._active

    @active.setter
    def active(self, value):
        if self.world is None: self._active = bool(value)
        else: self.world.set_active(self, value)

    @property
    def components(self): return tuple(self._components.values())

    def add_component(self, component):
        if self.world is None: raise RuntimeError("Entity must belong to a World before adding components")
        return self.world.add_component(self, component)

    def get_component(self, component_type):
        for component in self._components.values():
            if isinstance(component, component_type): return component
        return None

    def require_component(self, component_type):
        component = self.get_component(component_type)
        if component is None: raise LookupError(f"{self.name} has no {component_type.__name__}")
        return component

    def remove_component(self, component_or_type):
        if self.world is None: raise RuntimeError("Entity is not attached to a World")
        return self.world.remove_component(self, component_or_type)

    def set_parent(self, parent, *, keep_world=False):
        if self.world is None: raise RuntimeError("Entity is not attached to a World")
        self.world.set_parent(self, parent, keep_world=keep_world)

    def __repr__(self): return f"Entity(id={self.id}, name={self.name!r})"

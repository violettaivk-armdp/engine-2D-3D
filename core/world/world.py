"""Deterministic owner of entities, components, hierarchy and world systems."""
from __future__ import annotations

from threading import RLock, get_ident
from core.lifecycle import Lifecycle
from core.scheduler import Phase
from core.systems import SystemRegistry, SystemSchedule
from .entity import Entity
from .component import Component
from .command_queue import WorldCommandQueue


class World(Lifecycle):
    def __init__(self, *, name="World"):
        super().__init__()
        self.name = name
        self._entities = {}
        self._next_id = 1
        self._lock = RLock()
        self._commands = WorldCommandQueue()
        self._owner_thread_id = get_ident()
        self.systems = SystemRegistry()
        self.schedule = SystemSchedule(self.systems)

    def _assert_owner_thread(self):
        if get_ident() != self._owner_thread_id:
            raise RuntimeError("World mutations must run on the owner thread")

    def dispatch(self, callback, *args, **kwargs):
        """Schedule a callback for execution on the World owner thread."""
        return self._commands.dispatch(callback, *args, **kwargs)

    def process_commands(self, *, limit=None):
        """Apply the command batch queued before this drain began."""
        return self._commands.drain(limit=limit)

    @property
    def entities(self): return tuple(self._entities.values())
    @property
    def entity_count(self): return len(self._entities)

    def query(self, *component_types):
        if not component_types: return tuple(entity for entity in self.entities if entity.active)
        return tuple(entity for entity in self.entities if entity.active and all(entity.get_component(kind) is not None for kind in component_types))

    def find_entities_in_aabb(self, bounds):
        from .spatial import entity_aabb
        return tuple(entity for entity in self.entities if entity.active and (box := entity_aabb(entity)) is not None and box.overlaps(bounds))

    def create_entity(self, name=None, *, parent=None):
        self._assert_owner_thread()
        with self._lock:
            if parent is not None and (not isinstance(parent, Entity) or parent.world is not self):
                raise ValueError("Parent must belong to this World")
            entity = Entity(self._next_id, name); self._next_id += 1
            entity.world = self; self._entities[entity.id] = entity
            try:
                if parent is not None: self.set_parent(entity, parent)
                if self.state.value in ("initialized", "started"):
                    self._initialize_entity(entity)
                    if self.state.value == "started": self._start_entity(entity)
            except BaseException:
                self._entities.pop(entity.id, None)
                if entity.parent is not None: entity.parent.children.remove(entity)
                entity.transform.detach()
                entity.parent = None; entity.world = None
                raise
            return entity

    def get_entity(self, entity_id): return self._entities.get(int(entity_id))

    def register_system(self, system, *, replace=False):
        self._assert_owner_thread()
        self.systems.register(system, replace=replace)
        self.schedule.rebuild()
        if self.state.value != "new": system.initialize()
        if self.state.value == "started": system.start()
        return system

    def set_active(self, entity, active):
        self._assert_owner_thread()
        entity = self._resolve(entity)
        if entity is None: raise ValueError("Entity must belong to this World")
        active = bool(active)
        if entity.active == active: return False
        entity._active = active
        for component in entity.components:
            if active and self.state.value == "started" and component.state.value in ("initialized", "stopped"): component.start()
            elif not active and component.state.value == "started": component.stop()
        return True

    def destroy_entity(self, entity, *, recursive=True):
        self._assert_owner_thread()
        with self._lock:
            entity = self._resolve(entity)
            if entity is None: return False
            if entity.children and not recursive:
                for child in tuple(entity.children): self.set_parent(child, entity.parent, keep_world=True)
            else:
                for child in tuple(entity.children): self.destroy_entity(child, recursive=True)
            if entity.parent is not None:
                entity.parent.children.remove(entity); entity.transform.detach()
            errors = []
            for component in reversed(entity.components):
                try: self._remove_component_instance(entity, component)
                except BaseException as exc: errors.append(exc)
            entity.active = False; entity.destroyed = True; entity.world = None
            self._entities.pop(entity.id, None)
            if errors: raise ExceptionGroup("Entity destruction failed", errors)
            return True

    def set_parent(self, entity, parent, *, keep_world=False):
        self._assert_owner_thread()
        if parent is not None and (not isinstance(parent, Entity) or parent.world is not self):
            raise ValueError("Parent must belong to this World")
        entity = self._resolve(entity)
        if entity is None: raise ValueError("Entity must belong to this World")
        if parent is entity: raise ValueError("Entity cannot parent itself")
        entity.transform.set_parent(parent.transform if parent else None, keep_world=keep_world)
        old_parent = entity.parent
        if old_parent is not None: old_parent.children.remove(entity)
        entity.parent = parent
        if parent is not None: parent.children.append(entity)

    def add_component(self, entity, component):
        self._assert_owner_thread()
        entity = self._resolve(entity)
        if entity is None: raise ValueError("Entity must belong to this World")
        if not isinstance(component, Component): raise TypeError("component must derive from Component")
        if component.entity is not None: raise ValueError("Component is already attached")
        kind = type(component)
        if kind in entity._components: raise ValueError(f"Duplicate component: {kind.__name__}")
        component.entity = entity; component.world = self; entity._components[kind] = component
        try:
            if self.state.value != "new": component.initialize()
            if self.state.value == "started" and entity.active: component.start()
        except BaseException:
            try: component.dispose()
            except BaseException: pass
            entity._components.pop(kind, None); component.entity = None; component.world = None
            raise
        return component

    def remove_component(self, entity, component_or_type):
        self._assert_owner_thread()
        entity = self._resolve(entity)
        if entity is None: return False
        component = component_or_type if isinstance(component_or_type, Component) else entity._components.get(component_or_type)
        if component is None or component not in entity._components.values(): return False
        self._remove_component_instance(entity, component)
        return True

    def _remove_component_instance(self, entity, component):
        if component.state.value == "started": component.stop()
        component.dispose()
        entity._components.pop(type(component), None)
        component.entity = None; component.world = None

    def _resolve(self, entity):
        if isinstance(entity, int): entity = self._entities.get(entity)
        return entity if isinstance(entity, Entity) and entity.world is self else None

    def _initialize_entity(self, entity):
        for component in entity.components: component.initialize()

    def _start_entity(self, entity):
        if entity.active:
            for component in entity.components: component.start()

    def on_initialize(self):
        for entity in self.entities: self._initialize_entity(entity)
        for system in self.systems: system.initialize()
        self.schedule.rebuild()

    def on_start(self):
        for entity in self.entities: self._start_entity(entity)
        for system in self.systems: system.start()

    def on_stop(self):
        for system in reversed(self.systems):
            if system.state.value == "started": system.stop()
        for entity in reversed(self.entities):
            for component in reversed(entity.components):
                if component.state.value == "started": component.stop()

    def on_dispose(self):
        self._commands.close()
        errors = []
        for entity in reversed(self.entities):
            try: self.destroy_entity(entity)
            except BaseException as exc: errors.append(exc)
        for system in reversed(self.systems):
            try: system.dispose()
            except BaseException as exc: errors.append(exc)
        if errors: raise ExceptionGroup("World disposal failed", errors)

    def run_phase(self, phase: Phase, delta_time: float):
        self._assert_owner_thread()
        if phase is Phase.PRE_UPDATE:
            self.process_commands()
        if self.state.value != "started": return 0
        return self.schedule.run(phase, self, delta_time)

    def step(self, delta_time: float):
        if delta_time < 0: raise ValueError("delta_time must be non-negative")
        count = 0
        for phase in (Phase.PRE_UPDATE, Phase.FIXED_UPDATE, Phase.UPDATE, Phase.POST_UPDATE):
            count += self.run_phase(phase, delta_time)
        return count

    def advance(self, delta_time: float, *, fixed_delta=1.0 / 60.0, max_substeps=8):
        if delta_time < 0 or fixed_delta <= 0 or max_substeps <= 0:
            raise ValueError("Invalid world time-step configuration")
        if not hasattr(self, "_fixed_accumulator"): self._fixed_accumulator = 0.0
        if self.state.value != "started": return 0
        count = self.run_phase(Phase.PRE_UPDATE, delta_time)
        self._fixed_accumulator += min(delta_time, fixed_delta * max_substeps)
        steps = min(int(self._fixed_accumulator / fixed_delta), max_substeps)
        for _ in range(steps):
            count += self.run_phase(Phase.FIXED_UPDATE, fixed_delta)
            self._fixed_accumulator -= fixed_delta
        count += self.run_phase(Phase.UPDATE, delta_time)
        count += self.run_phase(Phase.POST_UPDATE, delta_time)
        return count

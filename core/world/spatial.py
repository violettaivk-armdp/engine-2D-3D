"""2D bounds and deterministic broad/narrow-phase overlap queries."""
from dataclasses import dataclass
from math import cos, radians, sin
from core.world.component import Component
from core.systems import System
from core.scheduler import Phase


@dataclass(frozen=True, slots=True)
class AABB:
    min_x: float
    min_y: float
    max_x: float
    max_y: float

    def __post_init__(self):
        if self.max_x < self.min_x or self.max_y < self.min_y: raise ValueError("Invalid AABB bounds")
    def overlaps(self, other):
        return self.min_x <= other.max_x and self.max_x >= other.min_x and self.min_y <= other.max_y and self.max_y >= other.min_y
    def contains(self, point): return self.min_x <= point[0] <= self.max_x and self.min_y <= point[1] <= self.max_y


@dataclass(frozen=True, slots=True)
class Collision:
    entity_a: object
    entity_b: object
    normal: tuple[float, float]
    penetration: float


def entity_aabb(entity):
    collider = entity.get_component(BoxCollider)
    if collider is None: return None
    x, y, rotation, sx, sy = entity.transform.world
    angle = radians(rotation)
    hw = (abs(cos(angle)) * collider.width * abs(sx) + abs(sin(angle)) * collider.height * abs(sy)) * 0.5
    hh = (abs(sin(angle)) * collider.width * abs(sx) + abs(cos(angle)) * collider.height * abs(sy)) * 0.5
    return AABB(x-hw, y-hh, x+hw, y+hh)


class BoxCollider(Component):
    def __init__(self, width=1.0, height=1.0, *, is_trigger=False):
        super().__init__()
        if width <= 0 or height <= 0: raise ValueError("Collider dimensions must be positive")
        self.width=float(width); self.height=float(height); self.is_trigger=bool(is_trigger)


class CollisionSystem(System):
    def __init__(self, *, name="collisions", phase=Phase.FIXED_UPDATE):
        super().__init__(name=name, phase=phase, priority=200)
        self.collisions = ()
    def process(self, world, delta_time):
        colliders = [e for e in world.entities if e.active and e.get_component(BoxCollider) is not None]
        found = []
        for index, first in enumerate(colliders):
            a = entity_aabb(first)
            for second in colliders[index+1:]:
                b = entity_aabb(second)
                if not a.overlaps(b): continue
                dx=(b.min_x+b.max_x-a.min_x-a.max_x)*0.5; dy=(b.min_y+b.max_y-a.min_y-a.max_y)*0.5
                px=(a.max_x-a.min_x+b.max_x-b.min_x)*0.5-abs(dx)
                py=(a.max_y-a.min_y+b.max_y-b.min_y)*0.5-abs(dy)
                if px < py: normal=(1.0 if dx >= 0 else -1.0, 0.0); penetration=px
                else: normal=(0.0, 1.0 if dy >= 0 else -1.0); penetration=py
                found.append(Collision(first, second, normal, penetration))
        self.collisions = tuple(found)

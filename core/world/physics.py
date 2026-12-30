"""Minimal deterministic 2D kinematic integration and collision response."""
from core.scheduler import Phase
from core.systems import System
from .component import Component
from .spatial import BoxCollider, CollisionSystem


class RigidBody2D(Component):
    def __init__(self, *, mass=1.0, velocity=(0.0, 0.0), gravity_scale=1.0, is_static=False, restitution=0.0):
        super().__init__()
        if mass <= 0: raise ValueError("mass must be positive")
        if not 0.0 <= restitution <= 1.0: raise ValueError("restitution must be between 0 and 1")
        self.mass=float(mass); self.velocity=list(map(float, velocity)); self.gravity_scale=float(gravity_scale)
        self.is_static=bool(is_static); self.restitution=float(restitution)


class PhysicsSystem(System):
    def __init__(self, *, gravity=(0.0, 980.0), name="physics"):
        super().__init__(name=name, phase=Phase.FIXED_UPDATE, priority=100)
        self.gravity=tuple(map(float, gravity))
    def process(self, world, delta_time):
        for entity in world.entities:
            if not entity.active: continue
            body=entity.get_component(RigidBody2D)
            if body is None or body.is_static: continue
            body.velocity[0] += self.gravity[0] * body.gravity_scale * delta_time
            body.velocity[1] += self.gravity[1] * body.gravity_scale * delta_time
            x,y=entity.transform.position
            entity.transform.position=(x+body.velocity[0]*delta_time, y+body.velocity[1]*delta_time)
        for system in world.systems:
            if isinstance(system, CollisionSystem):
                for hit in system.collisions:
                    collider_a=hit.entity_a.get_component(BoxCollider)
                    collider_b=hit.entity_b.get_component(BoxCollider)
                    if collider_a.is_trigger or collider_b.is_trigger: continue
                    a=hit.entity_a.get_component(RigidBody2D); b=hit.entity_b.get_component(RigidBody2D)
                    if a is None and b is None: continue
                    inv_a=0.0 if a is None or a.is_static else 1.0/a.mass
                    inv_b=0.0 if b is None or b.is_static else 1.0/b.mass
                    total=inv_a+inv_b
                    if total == 0: continue
                    correction=hit.penetration/total
                    if inv_a:
                        x,y=hit.entity_a.transform.position; hit.entity_a.transform.position=(x-hit.normal[0]*correction*inv_a,y-hit.normal[1]*correction*inv_a)
                    if inv_b:
                        x,y=hit.entity_b.transform.position; hit.entity_b.transform.position=(x+hit.normal[0]*correction*inv_b,y+hit.normal[1]*correction*inv_b)
                    va=(a.velocity if a else [0.0,0.0]); vb=(b.velocity if b else [0.0,0.0])
                    relative=(vb[0]-va[0])*hit.normal[0]+(vb[1]-va[1])*hit.normal[1]
                    if relative < 0:
                        restitution=min(a.restitution if a else 0.0,b.restitution if b else 0.0)
                        impulse=-(1+restitution)*relative/total
                        if inv_a: va[0]-=impulse*inv_a*hit.normal[0]; va[1]-=impulse*inv_a*hit.normal[1]
                        if inv_b: vb[0]+=impulse*inv_b*hit.normal[0]; vb[1]+=impulse*inv_b*hit.normal[1]

"""Deterministic procedural vector asset generators (all curve commands retained)."""
from __future__ import annotations
from math import cos, pi, sin
from random import Random
from .assets import VectorAsset, VectorFill, VectorStroke
from .path import ClosePath, CubicTo, LineTo, MoveTo, VectorPath
from .primitives import Vector2

def star_asset(*, asset_id:str="procedural.star", points:int=5, inner_radius:float=0.45,
               outer_radius:float=1.0, seed:int=0, fill:VectorFill|None=None,
               stroke:VectorStroke|None=None, rotation:float=-pi/2)->VectorAsset:
    """Create a deterministic star using straight segments (not curve flattening)."""
    if points<2: raise ValueError("points must be >= 2")
    if not 0.0<inner_radius<outer_radius: raise ValueError("radii must satisfy 0 < inner < outer")
    if fill is None and stroke is None: fill=VectorFill((1.0,1.0,1.0,1.0))
    verts=[]
    for i in range(points*2):
        radius=outer_radius if i%2==0 else inner_radius
        angle=rotation+i*pi/points
        verts.append(Vector2(cos(angle)*radius,sin(angle)*radius))
    commands=[MoveTo(verts[0]),*(LineTo(p) for p in verts[1:]),ClosePath()]
    return VectorAsset(asset_id,VectorPath(tuple(commands)),fill,stroke,seed,
        (("points",points),("inner_radius",inner_radius),("outer_radius",outer_radius),("rotation",rotation)))

def organic_blob_asset(*, asset_id:str="procedural.blob", lobes:int=6, radius:float=1.0,
                       variation:float=0.18, seed:int=0, fill:VectorFill|None=None,
                       stroke:VectorStroke|None=None)->VectorAsset:
    """Create a closed cubic-Bezier blob with repeatable control points.

    A local PRNG is used; global random state is never read or modified.
    """
    if lobes<3: raise ValueError("lobes must be >= 3")
    if radius<=0: raise ValueError("radius must be positive")
    if not 0.0<=variation<0.8: raise ValueError("variation must be in [0, 0.8)")
    if fill is None and stroke is None: fill=VectorFill((1.0,1.0,1.0,1.0))
    rng=Random(seed); angles=[2*pi*i/lobes for i in range(lobes)]
    radii=[radius*(1+rng.uniform(-variation,variation)) for _ in angles]
    anchors=[Vector2(cos(a)*r,sin(a)*r) for a,r in zip(angles,radii)]
    # Tangents derive from adjacent anchors; handles stay analytic cubic controls.
    commands=[MoveTo(anchors[0])]
    for i in range(lobes):
        p0=anchors[i]; p1=anchors[(i+1)%lobes]
        prev=anchors[(i-1)%lobes]; nxt=anchors[(i+2)%lobes]
        c1=Vector2(p0.x+(p1.x-prev.x)/6,p0.y+(p1.y-prev.y)/6)
        c2=Vector2(p1.x-(nxt.x-p0.x)/6,p1.y-(nxt.y-p0.y)/6)
        commands.append(CubicTo(c1,c2,p1))
    commands.append(ClosePath())
    return VectorAsset(asset_id,VectorPath(tuple(commands)),fill,stroke,seed,
        (("lobes",lobes),("radius",radius),("variation",variation)))

__all__=["organic_blob_asset","star_asset"]

# Game-content primitives. These return ordinary source-preserving VectorAssets,
# so the engine does not need game-specific renderer branches.
def crystal_asset(*, asset_id: str = "environment.crystal", height: float = 2.0,
                  width: float = 0.8, seed: int = 0) -> VectorAsset:
    if height <= 0 or width <= 0: raise ValueError("crystal dimensions must be positive")
    from .assets import VectorFill
    rng = Random(seed); shoulder = height * rng.uniform(0.62, 0.82)
    points = [Vector2(0, height), Vector2(width*.36, shoulder), Vector2(width*.5, height*.12),
              Vector2(width*.18, 0), Vector2(-width*.42, height*.08), Vector2(-width*.5, shoulder)]
    commands = [MoveTo(points[0]), *(LineTo(p) for p in points[1:]), ClosePath()]
    return VectorAsset(asset_id, VectorPath(tuple(commands)), VectorFill((0.22, 0.82, 0.94, 1)), None, seed,
                       (("height", height), ("width", width)))

def plant_asset(*, asset_id: str = "environment.plant", height: float = 2.0,
                leaves: int = 5, seed: int = 0) -> VectorAsset:
    if height <= 0 or leaves < 2: raise ValueError("plant height must be positive and leaves >= 2")
    from .assets import VectorFill, VectorStroke
    rng = Random(seed); commands = [MoveTo(Vector2(0, 0)), CubicTo(Vector2(-.12, height*.35), Vector2(.14, height*.7), Vector2(0, height))]
    for i in range(leaves):
        y = height * (0.2 + 0.68 * (i + 1) / (leaves + 1)); side = -1 if i % 2 else 1
        length = height * rng.uniform(.13, .25)
        tip = Vector2(side * length, y + height * .08)
        commands.extend((MoveTo(Vector2(0, y)), CubicTo(Vector2(side*length*.35, y), Vector2(side*length*.65, tip.y), tip),
                         LineTo(Vector2(0, y + height*.025))))
    return VectorAsset(asset_id, VectorPath(tuple(commands)), VectorFill((.22,.62,.25,1)),
                       VectorStroke((.12,.34,.12,1), max(height*.018,.005)), seed,
                       (("height",height),("leaves",leaves)))

def rock_asset(*, asset_id: str = "environment.rock", radius: float = 1.0, seed: int = 0) -> VectorAsset:
    if radius <= 0: raise ValueError("rock radius must be positive")
    return organic_blob_asset(asset_id=asset_id, lobes=7, radius=radius, variation=.24, seed=seed,
                              fill=VectorFill((.42,.43,.46,1)))

def item_asset(*, asset_id: str = "item.gem", size: float = 1.0, seed: int = 0) -> VectorAsset:
    if size <= 0: raise ValueError("item size must be positive")
    from .assets import VectorFill
    # A reusable faceted pickup icon; shape remains line-command geometry.
    pts = [Vector2(0,size),Vector2(size*.7,size*.35),Vector2(size*.45,-size*.65),Vector2(-size*.45,-size*.65),Vector2(-size*.7,size*.35)]
    return VectorAsset(asset_id, VectorPath(tuple([MoveTo(pts[0]),*(LineTo(p) for p in pts[1:]),ClosePath()])),
                       VectorFill((1,.68,.18,1)), None, seed, (("size",size),))

def environment_asset(*, asset_id: str = "environment.mushroom", size: float = 1.0, seed: int = 0) -> VectorAsset:
    if size <= 0: raise ValueError("environment size must be positive")
    from .assets import VectorFill, VectorStroke
    commands = (MoveTo(Vector2(-.18*size,0)), LineTo(Vector2(-.12*size,.45*size)),
        LineTo(Vector2(.12*size,.45*size)), LineTo(Vector2(.18*size,0)), ClosePath(),
        MoveTo(Vector2(-.5*size,.45*size)), CubicTo(Vector2(-.48*size,.95*size),Vector2(.48*size,.95*size),Vector2(.5*size,.45*size)),
        LineTo(Vector2(-.5*size,.45*size)), ClosePath())
    return VectorAsset(asset_id, VectorPath(commands), VectorFill((.8,.24,.28,1)),
                       VectorStroke((.35,.12,.14,1), max(size*.025,.005)), seed, (("size",size),))

__all__ += ["crystal_asset", "plant_asset", "rock_asset", "item_asset", "environment_asset"]

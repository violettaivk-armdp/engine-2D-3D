"""2D camera component and world-to-screen coordinate conversion."""
from math import cos, radians, sin
from .component import Component


class Camera2D(Component):
    def __init__(self, *, viewport=(640, 480), zoom=1.0):
        super().__init__()
        if zoom <= 0: raise ValueError("zoom must be positive")
        self.viewport=tuple(map(float, viewport)); self.zoom=float(zoom)
    def world_to_screen(self, point):
        if self.entity is None: raise RuntimeError("Camera is not attached")
        cx,cy,rotation,_,_=self.entity.transform.world
        dx,dy=point[0]-cx,point[1]-cy; angle=radians(-rotation); co,si=cos(angle),sin(angle)
        return ((dx*co-dy*si)*self.zoom+self.viewport[0]*0.5, (dx*si+dy*co)*self.zoom+self.viewport[1]*0.5)
    def screen_to_world(self, point):
        if self.entity is None: raise RuntimeError("Camera is not attached")
        cx,cy,rotation,_,_=self.entity.transform.world
        dx=(point[0]-self.viewport[0]*0.5)/self.zoom; dy=(point[1]-self.viewport[1]*0.5)/self.zoom
        angle=radians(rotation); co,si=cos(angle),sin(angle)
        return (cx+dx*co-dy*si, cy+dx*si+dy*co)

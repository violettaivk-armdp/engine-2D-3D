"""2D hierarchical transform with cached world-space composition."""
from __future__ import annotations

from math import cos, radians, sin


class Transform:
    __slots__ = ("_x", "_y", "_rotation", "_scale_x", "_scale_y", "_parent", "_children", "_revision", "_cached_revision", "_world")

    def __init__(self, x=0.0, y=0.0, rotation=0.0, scale_x=1.0, scale_y=1.0):
        self._parent = None
        self._children = set()
        self._revision = 0
        self._cached_revision = -1
        self._world = (0.0, 0.0, 0.0, 1.0, 1.0)
        self._x = float(x); self._y = float(y)
        self._rotation = float(rotation)
        self._scale_x = float(scale_x); self._scale_y = float(scale_y)

    def _changed(self): self._revision += 1
    @property
    def position(self): return self._x, self._y
    @position.setter
    def position(self, value): self._x, self._y = map(float, value); self._changed()
    @property
    def x(self): return self._x
    @x.setter
    def x(self, value): self._x = float(value); self._changed()
    @property
    def y(self): return self._y
    @y.setter
    def y(self, value): self._y = float(value); self._changed()
    @property
    def rotation(self): return self._rotation
    @rotation.setter
    def rotation(self, value): self._rotation = float(value); self._changed()
    @property
    def scale(self): return self._scale_x, self._scale_y
    @scale.setter
    def scale(self, value): self._scale_x, self._scale_y = map(float, value); self._changed()
    @property
    def parent(self): return self._parent
    @property
    def children(self): return tuple(self._children)

    def set_parent(self, parent, *, keep_world=False):
        if parent is self: raise ValueError("Transform cannot parent itself")
        node = parent
        while node is not None:
            if node is self: raise ValueError("Transform hierarchy cycle")
            node = node._parent
        old_world = self.world if keep_world else None
        if keep_world and parent is not None and (parent.world[3] == 0 or parent.world[4] == 0):
            raise ZeroDivisionError("Cannot preserve world transform under zero scale")
        if self._parent is not None: self._parent._children.discard(self)
        self._parent = parent
        if parent is not None: parent._children.add(self)
        if keep_world:
            if parent is None:
                self._x, self._y, self._rotation, self._scale_x, self._scale_y = old_world
            else:
                self._x, self._y = parent.inverse_transform_point(old_world[:2])
                _, _, parent_rotation, parent_sx, parent_sy = parent.world
                if parent_sx == 0 or parent_sy == 0:
                    raise ZeroDivisionError("Cannot preserve world transform under zero scale")
                self._rotation = old_world[2] - parent_rotation
                self._scale_x, self._scale_y = old_world[3] / parent_sx, old_world[4] / parent_sy
        self._changed()

    @property
    def world(self):
        parent_world = self._parent.world if self._parent else None
        stamp = (self._revision, parent_world)
        if stamp != self._cached_revision:
            if self._parent is None:
                self._world = (self._x, self._y, self._rotation, self._scale_x, self._scale_y)
            else:
                px, py, pr, psx, psy = parent_world
                angle = radians(pr); c, s = cos(angle), sin(angle)
                self._world = (px + (self._x * psx * c - self._y * psy * s), py + (self._x * psx * s + self._y * psy * c), pr + self._rotation, psx * self._scale_x, psy * self._scale_y)
            self._cached_revision = stamp
        return self._world

    def transform_point(self, point):
        x, y, r, sx, sy = self.world
        px, py = point; a = radians(r); c, s = cos(a), sin(a)
        return x + px * sx * c - py * sy * s, y + px * sx * s + py * sy * c

    def inverse_transform_point(self, point):
        x, y, r, sx, sy = self.world
        if sx == 0 or sy == 0: raise ZeroDivisionError("Cannot invert a zero-scale transform")
        a = radians(-r); c, s = cos(a), sin(a); px, py = point[0]-x, point[1]-y
        return (px*c-py*s)/sx, (px*s+py*c)/sy

    def detach(self): self.set_parent(None)

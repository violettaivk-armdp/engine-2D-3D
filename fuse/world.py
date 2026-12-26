"""Состояние игры: экземпляры и пространственный поиск."""


class Instance:
    __slots__ = ("type", "x", "y", "w", "h", "vx", "vy", "angle", "alive", "vars",
                 "on_floor", "behavior_state", "initial_size", "text", "color", "shape", "image", "vector_asset_id", "behaviors", "fixed")

    def __init__(self, type_name, spec, x, y, w=None, h=None, angle=None):
        self.type, self.x, self.y = type_name, float(x), float(y)
        self.w = max(float(w or spec.get("w", 32)), 1.0)
        self.h = max(float(h or spec.get("h", 32)), 1.0)
        self.initial_size = (self.w, self.h)
        self.vx = self.vy = 0.0
        self.angle = float(spec.get("angle", 0.0) if angle is None else angle) % 360.0
        self.alive, self.on_floor = True, False
        self.behavior_state = {}
        self.vars = dict(spec.get("vars", {}))
        self.text = spec.get("text", "")
        self.apply_look(spec)

    def apply_look(self, spec):
        """Отдельно от координат, чтобы горячая перезагрузка не сбивала состояние."""
        self.color = spec.get("color", [200, 200, 200])
        self.shape = spec.get("shape", "rect")
        self.image = spec.get("image")
        self.vector_asset_id = spec.get("vector_asset")
        self.behaviors = spec.get("behaviors", {})
        self.behavior_state = {name: state for name, state in self.behavior_state.items()
                               if name in self.behaviors}
        self.fixed = bool(spec.get("fixed"))  # интерфейс: не двигается вместе с камерой


def overlap(a, b):
    return abs(a.x - b.x) * 2 < a.w + b.w and abs(a.y - b.y) * 2 < a.h + b.h


class Grid:
    """Хеш-сетка: без неё пары и твёрдые тела растут как N*M."""

    def __init__(self, items, cell=64):
        self.cell, self.cells, self.item_keys = cell, {}, {}
        for item in items:
            self._insert(item)

    def _keys(self, i):
        c = self.cell
        for gx in range(int((i.x - i.w / 2) // c), int((i.x + i.w / 2) // c) + 1):
            for gy in range(int((i.y - i.h / 2) // c), int((i.y + i.h / 2) // c) + 1):
                yield gx, gy

    def _insert(self, item):
        keys = tuple(self._keys(item))
        self.item_keys[item] = keys
        for key in keys:
            self.cells.setdefault(key, []).append(item)

    def update(self, item):
        """Перестраивает ячейки после перемещения динамического препятствия."""
        previous = self.item_keys.pop(item, ())
        for key in previous:
            bucket = self.cells.get(key)
            if bucket is None:
                continue
            bucket[:] = [entry for entry in bucket if entry is not item]
            if not bucket:
                del self.cells[key]
        self._insert(item)

    def near(self, item):
        # dict вместо set: порядок обхода обязан повторяться от запуска к запуску
        found = {}
        for key in self._keys(item):
            for other in self.cells.get(key, ()):
                found[other] = None
        return found

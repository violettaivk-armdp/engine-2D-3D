"""Встроенные поведения: независимые механики для игровых жанров."""
import math

from .registry import BEHAVIORS, behavior
from .world import overlap

MAX_STEP = 8.0


def move(inst, dx, dy, solids):
    """Оси решаются раздельно: столкновение по X не блокирует скольжение по Y."""
    hit_x = hit_y = False
    steps = max(1, math.ceil(max(abs(dx), abs(dy)) / MAX_STEP))
    for _ in range(steps):
        if dx and not hit_x:
            inst.x += dx / steps
            for solid in solids.near(inst):
                if solid is not inst and solid.alive and overlap(inst, solid):
                    inst.x = solid.x - math.copysign((solid.w + inst.w) / 2, dx)
                    hit_x = True
                    break
        if dy and not hit_y:
            inst.y += dy / steps
            for solid in solids.near(inst):
                if solid is not inst and solid.alive and overlap(inst, solid):
                    inst.y = solid.y - math.copysign((solid.h + inst.h) / 2, dy)
                    hit_y = True
                    break
    return hit_x, hit_y


def _platform_move(inst, dx, dy, solids, jumpthrus):
    hit_x, _ = move(inst, dx, 0.0, solids)
    hit_y = landed = False
    steps = max(1, math.ceil(abs(dy) / MAX_STEP))
    step = dy / steps
    for _ in range(steps):
        previous_bottom = inst.y + inst.h / 2
        inst.y += step
        candidates = list(solids.near(inst).keys())
        if step > 0:
            candidates.extend(jumpthrus.near(inst).keys())
        for obstacle in candidates:
            if obstacle is inst or not obstacle.alive or not overlap(inst, obstacle):
                continue
            top = obstacle.y - obstacle.h / 2
            bottom = obstacle.y + obstacle.h / 2
            if step > 0 and previous_bottom <= top + MAX_STEP:
                inst.y = top - inst.h / 2
                landed = True
            elif "jumpthru" not in obstacle.behaviors:
                inst.y = bottom + inst.h / 2 if step < 0 else top - inst.h / 2
            else:
                continue
            hit_y = True
            break
        if hit_y:
            break
    return hit_x, hit_y, landed


@behavior("solid", "Твёрдый")
def solid(rt, inst, props, solids):
    pass


@behavior("jumpthru", "Платформа насквозь")
def jumpthru(rt, inst, props, solids):
    pass


@behavior("spawn_point", "Точка появления")
def spawn_point(rt, inst, props, solids):
    pass


@behavior("respawn_point", "Точка респавна")
def respawn_point(rt, inst, props, solids):
    pass


@behavior("respawnable", "Можно возродить")
def respawnable(rt, inst, props, solids):
    pass


@behavior("attached", "Прикреплён к объекту")
def attached(rt, inst, props, solids):
    state = inst.behavior_state.get("attached")
    if not state:
        return
    parent = state["parent"]
    if not parent.alive:
        if "respawnable" not in parent.behaviors:
            inst.behavior_state.pop("attached", None)
        return
    ox, oy = state["x"], state["y"]
    scale_x = parent.w / parent.initial_size[0] if state.get("inherit_scale", False) else 1.0
    scale_y = parent.h / parent.initial_size[1] if state["inherit_scale"] else 1.0
    inst.w = inst.initial_size[0] * scale_x
    inst.h = inst.initial_size[1] * scale_y
    if state["inherit_rotation"]:
        radians = math.radians(parent.angle)
        local_x, local_y = ox * scale_x, oy * scale_y
        inst.x = parent.x + local_x * math.cos(radians) - local_y * math.sin(radians)
        inst.y = parent.y + local_x * math.sin(radians) + local_y * math.cos(radians)
        inst.angle = (parent.angle + state["angle"]) % 360.0
    else:
        inst.x, inst.y = parent.x + ox * scale_x, parent.y + oy * scale_y


@behavior("platform", "Платформер", speed=220, acceleration=1200, deceleration=1600,
          jump=460, gravity=1200, max_fall=1500, double_jump=0)
def platform(rt, inst, props, solids):
    inp, dt = rt.input, rt.dt
    state = inst.behavior_state.setdefault("platform", {"jumps": 0})
    direction = inp.down("right") - inp.down("left")
    target = direction * props["speed"]
    rate = props["acceleration"] if direction else props["deceleration"]
    delta = max(-rate * dt, min(rate * dt, target - inst.vx))
    inst.vx += delta
    if inst.on_floor:
        state["jumps"] = 0
    if inp.was_pressed("jump") and (inst.on_floor or state["jumps"] <= props["double_jump"]):
        inst.vy = -props["jump"]
        state["jumps"] += 1
        inst.on_floor = False
    inst.vy = min(inst.vy + props["gravity"] * dt, props["max_fall"])
    falling = inst.vy >= 0
    hit_x, hit_y, landed = _platform_move(
        inst, inst.vx * dt, inst.vy * dt, solids, rt.jumpthrus
    )
    if hit_x:
        inst.vx = 0.0
    if hit_y:
        inst.vy = 0.0
    inst.on_floor = landed and falling
    if inst.on_floor:
        state["jumps"] = 0


@behavior("topdown", "Вид сверху", speed=200)
def topdown(rt, inst, props, solids):
    inp = rt.input
    dx = inp.down("right") - inp.down("left")
    dy = inp.down("down") - inp.down("up")
    length = math.hypot(dx, dy)
    scale = props["speed"] / length if length else 0.0
    inst.vx, inst.vy = dx * scale, dy * scale
    move(inst, inst.vx * rt.dt, inst.vy * rt.dt, solids)


@behavior("car", "Автомобиль", max_speed=260, acceleration=220, deceleration=180, turn_speed=150)
def car(rt, inst, props, solids):
    inp, dt = rt.input, rt.dt
    forward = math.cos(math.radians(inst.angle))
    side = math.sin(math.radians(inst.angle))
    speed = inst.vx * forward + inst.vy * side
    throttle = inp.down("up") - inp.down("down")
    steering = inp.down("right") - inp.down("left")
    if throttle:
        speed += throttle * props["acceleration"] * dt
    else:
        speed = math.copysign(max(0.0, abs(speed) - props["deceleration"] * dt), speed)
    speed = min(max(speed, -props["max_speed"]), props["max_speed"])
    if abs(speed) > 1.0:
        inst.angle = (inst.angle + steering * props["turn_speed"] * dt * (1 if speed > 0 else -1)) % 360
    radians = math.radians(inst.angle)
    inst.vx, inst.vy = math.cos(radians) * speed, math.sin(radians) * speed
    hit_x, hit_y = move(inst, inst.vx * dt, inst.vy * dt, solids)
    if hit_x or hit_y:
        inst.vx = inst.vy = 0.0


@behavior("eightdir", "Движение на 8 направлений", speed=220, directions=8)
def eightdir(rt, inst, props, solids):
    inp = rt.input
    dx = inp.down("right") - inp.down("left")
    dy = inp.down("down") - inp.down("up")
    if props["directions"] <= 4 and dx and dy:
        dy = 0
    length = math.hypot(dx, dy)
    scale = props["speed"] / length if length else 0.0
    inst.vx, inst.vy = dx * scale, dy * scale
    hit_x, hit_y = move(inst, inst.vx * rt.dt, inst.vy * rt.dt, solids)
    if hit_x:
        inst.vx = 0.0
    if hit_y:
        inst.vy = 0.0


@behavior("bullet", "Пуля / движение по углу", speed=300, angle=0, gravity=0, bounce=0)
def bullet(rt, inst, props, solids):
    state = inst.behavior_state.setdefault("bullet", {"initialized": False})
    if state.get("stopped"):
        return
    if not state["initialized"]:
        inst.angle = state.pop("angle", props["angle"]) % 360.0
        radians = math.radians(inst.angle)
        inst.vx = math.cos(radians) * props["speed"]
        inst.vy = math.sin(radians) * props["speed"]
        state["initialized"] = True
    inst.vy += props["gravity"] * rt.dt
    hit_x, hit_y = move(inst, inst.vx * rt.dt, inst.vy * rt.dt, solids)
    if hit_x or hit_y:
        if props["bounce"] <= 0:
            inst.vx = inst.vy = 0.0
            state["stopped"] = True
            return
        if hit_x:
            inst.vx = -inst.vx * props["bounce"]
        if hit_y:
            inst.vy = -inst.vy * props["bounce"]
        inst.angle = math.degrees(math.atan2(inst.vy, inst.vx))


@behavior("mover", "Движение по заданной скорости", gravity=0, bounce=1)
def mover(rt, inst, props, solids):
    inst.vy += props["gravity"] * rt.dt
    hit_x, hit_y = move(inst, inst.vx * rt.dt, inst.vy * rt.dt, solids)
    if hit_x:
        inst.vx = -inst.vx * props["bounce"]
    if hit_y:
        inst.vy = -inst.vy * props["bounce"]


@behavior("sine", "Синусоидальное движение", amplitude=48, period=2, axis=1)
def sine(rt, inst, props, solids):
    state = inst.behavior_state.setdefault(
        "sine", {"x": inst.x, "y": inst.y, "time": 0.0}
    )
    state["time"] += rt.dt
    period = max(props["period"], 0.001)
    offset = math.sin(state["time"] * math.tau / period) * props["amplitude"]
    if props["axis"] < 0.5:
        inst.x = state["x"] + offset
    else:
        inst.y = state["y"] + offset


@behavior("camera", "Камера следует за объектом")
def camera(rt, inst, props, solids):
    pass


@behavior("bounded", "Ограничить границами мира")
def bounded(rt, inst, props, solids):
    width, height = rt.world
    inst.x = min(max(inst.x, inst.w / 2), width - inst.w / 2)
    inst.y = min(max(inst.y, inst.h / 2), height - inst.h / 2)


@behavior("wrap", "Переход через край мира")
def wrap(rt, inst, props, solids):
    width, height = rt.world
    if inst.x + inst.w / 2 < 0:
        inst.x = width + inst.w / 2
    elif inst.x - inst.w / 2 > width:
        inst.x = -inst.w / 2
    if inst.y + inst.h / 2 < 0:
        inst.y = height + inst.h / 2
    elif inst.y - inst.h / 2 > height:
        inst.y = -inst.h / 2


@behavior("offscreen", "Удалять за краем мира")
def offscreen(rt, inst, props, solids):
    width, height = rt.world
    if not (-inst.w <= inst.x <= width + inst.w and -inst.h <= inst.y <= height + inst.h):
        inst.alive = False


def run_behavior(rt, name, inst, overrides, solids):
    _, defaults, fn = BEHAVIORS[name]
    fn(rt, inst, {**defaults, **overrides} if overrides else defaults, solids)

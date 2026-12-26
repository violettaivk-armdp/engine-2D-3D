"""Встроенные поведения — высокоуровневые механики, без которых nocode бесполезен."""
import math

from .registry import BEHAVIORS, behavior
from .world import overlap

MAX_STEP = 8.0  # крупнее этого смещения быстрый объект проскочил бы сквозь тонкую стену


def move(inst, dx, dy, solids):
    """Оси решаются раздельно, чтобы скольжение вдоль стены не застревало."""
    hit_x = hit_y = False
    steps = max(1, math.ceil(max(abs(dx), abs(dy)) / MAX_STEP))
    for _ in range(steps):
        if dx and not hit_x:
            inst.x += dx / steps
            for s in solids.near(inst):
                if s is not inst and s.alive and overlap(inst, s):
                    side = -1 if dx > 0 else 1
                    inst.x = s.x + side * (s.w + inst.w) / 2
                    hit_x = True
        if dy and not hit_y:
            inst.y += dy / steps
            for s in solids.near(inst):
                if s is not inst and s.alive and overlap(inst, s):
                    side = -1 if dy > 0 else 1
                    inst.y = s.y + side * (s.h + inst.h) / 2
                    hit_y = True
    return hit_x, hit_y


@behavior("solid", "Твёрдый")
def solid(rt, inst, props, solids):
    pass


@behavior("platform", "Платформер", speed=220, jump=460, gravity=1200)
def platform(rt, inst, props, solids):
    inp, dt = rt.input, rt.dt
    inst.vx = (inp.down("right") - inp.down("left")) * props["speed"]
    if inst.on_floor and inp.was_pressed("jump"):
        inst.vy = -props["jump"]
    inst.vy = min(inst.vy + props["gravity"] * dt, 1500)
    falling = inst.vy > 0
    hit_x, hit_y = move(inst, inst.vx * dt, inst.vy * dt, solids)
    inst.on_floor = hit_y and falling
    if hit_y:
        inst.vy = 0.0


@behavior("topdown", "Вид сверху", speed=200)
def topdown(rt, inst, props, solids):
    inp = rt.input
    dx = inp.down("right") - inp.down("left")
    dy = inp.down("down") - inp.down("up")
    k = props["speed"] / math.hypot(dx, dy) if dx or dy else 0.0
    inst.vx, inst.vy = dx * k, dy * k
    move(inst, inst.vx * rt.dt, inst.vy * rt.dt, solids)


@behavior("mover", "Движение по скорости", gravity=0, bounce=1)
def mover(rt, inst, props, solids):
    inst.vy += props["gravity"] * rt.dt
    hit_x, hit_y = move(inst, inst.vx * rt.dt, inst.vy * rt.dt, solids)
    if hit_x:
        inst.vx = -inst.vx * props["bounce"]
    if hit_y:
        inst.vy = -inst.vy * props["bounce"]


@behavior("camera", "Камера следит")
def camera(rt, inst, props, solids):
    pass  # камера выставляется после всех перемещений, см. Game.follow


@behavior("bounded", "Не выходить за край")
def bounded(rt, inst, props, solids):
    width, height = rt.world
    inst.x = min(max(inst.x, inst.w / 2), width - inst.w / 2)
    inst.y = min(max(inst.y, inst.h / 2), height - inst.h / 2)


@behavior("offscreen", "Удалять за краем")
def offscreen(rt, inst, props, solids):
    width, height = rt.world
    if not (-inst.w <= inst.x <= width + inst.w and -inst.h <= inst.y <= height + inst.h):
        inst.alive = False


def run_behavior(rt, name, inst, overrides, solids):
    _, defaults, fn = BEHAVIORS[name]
    fn(rt, inst, {**defaults, **overrides} if overrides else defaults, solids)

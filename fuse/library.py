"""Базовый словарь правил. Пользовательские расширения выглядят точно так же."""
import math

from .registry import action, background_function, condition, function, trigger
from .world import overlap

def bounded(v, limit=1e7):
    """inf/NaN из переполнения уронили бы пространственную сетку."""
    return max(-limit, min(v, limit)) if v == v else 0.0


trigger("tick", "каждый тик")
trigger("start", "при старте")
trigger("pressed", "нажата кнопка", "key:key")
trigger("every", "каждые N секунд", "seconds:seconds")
trigger("signal", "получен сигнал", "name:signal")
trigger("tap", "нажат объект", "obj:type")
trigger("function", "вызвана функция", "name:func")


@condition("overlaps", "касается", "pair", "a:type", "b:type")
def overlaps(a, b):
    return overlap(a, b)


@condition("where", "отобрать где", "filter", "obj:type", "test:bool")
def where(rt, inst, test):
    return test


@condition("on_floor", "стоит на опоре", "filter", "obj:type", requires="platform")
def on_floor(rt, inst):
    return inst.on_floor


@condition("check", "верно что", "global", "test:bool")
def check(rt, test):
    return test


@condition("key_down", "удерживается", "global", "key:key")
def key_down(rt, key):
    return rt.input.down(key)


@condition("once", "один раз при наступлении", "global")
def once(rt):
    raise NotImplementedError("компилируется в rt.once: нужно место в дереве правил")


@action("destroy", "уничтожить", "instance", "obj:type")
def destroy(rt, inst):
    inst.alive = False


@action("set_position", "переместить в", "instance", "obj:type", "x:number", "y:number")
def set_position(rt, inst, x, y):
    inst.x, inst.y = bounded(x), bounded(y)
    rt._update_attachments(inst)


@action("set_velocity", "задать скорость", "instance", "obj:type", "vx:number", "vy:number")
def set_velocity(rt, inst, vx, vy):
    inst.vx, inst.vy = bounded(vx, 2e4), bounded(vy, 2e4)


@action("set_size", "задать размер", "instance", "obj:type", "w:number", "h:number")
def set_size(rt, inst, w, h):
    inst.w, inst.h = max(bounded(w, 1e4), 1.0), max(bounded(h, 1e4), 1.0)
    rt._update_attachments(inst)


@action("set_text", "задать текст", "instance", "obj:type", "text:string")
def set_text(rt, inst, text):
    inst.text = text[:2000]


@action("set_var", "переменная объекта =", "instance", "obj:type", "var:ivar", "value:ivalue")
def set_var(rt, inst, var, value):
    inst.vars[var] = value[:2000] if isinstance(value, str) else value


@action("add_var", "переменная объекта +=", "instance", "obj:type", "var:ivar", "value:number")
def add_var(rt, inst, var, value):
    inst.vars[var] += value


@action("set_global", "присвоить", "global", "var:var", "value:gvalue")
def set_global(rt, sel, var, value):
    rt.vars[var] = value[:2000] if isinstance(value, str) else value


@action("add_global", "прибавить", "global", "var:var", "value:number")
def add_global(rt, sel, var, value):
    rt.vars[var] += value


@action("spawn", "создать", "global", "obj:type", "x:number", "y:number")
def spawn(rt, sel, obj, x, y):
    inst = rt.spawn(obj, bounded(x), bounded(y))
    if inst:
        # Созданный становится выбранным: следующие действия настраивают именно его
        sel[obj] = [inst]


@action("spawn_at", "создать в точке", "global", "obj:type", "point:type")
def spawn_at(rt, sel, obj, point_type):
    point = rt.first(sel, point_type)
    if not point.alive or not ({"spawn_point", "respawn_point"} & set(point.behaviors)):
        return
    inst = rt.spawn(obj, point.x, point.y)
    if inst:
        inst.w = inst.initial_size[0] * point.w / point.initial_size[0]
        inst.h = inst.initial_size[1] * point.h / point.initial_size[1]
        inst.angle = point.angle
        if "bullet" in inst.behaviors:
            inst.behavior_state["bullet"] = {"initialized": False, "angle": point.angle}
        sel[obj] = [inst]


@action("respawn_at", "респавн в точке", "global", "obj:type", "point:type")
def respawn_at(rt, sel, obj, point_type):
    point = rt.first(sel, point_type)
    if not point.alive or not ({"spawn_point", "respawn_point"} & set(point.behaviors)):
        return
    targets = list(sel[obj]) if obj in sel else list(rt.dead_objects.get(obj, ()))[:1]
    dead = rt.dead_objects.setdefault(obj, [])
    for inst in targets:
        inst.x, inst.y = point.x, point.y
        inst.w = inst.initial_size[0] * point.w / point.initial_size[0]
        inst.h = inst.initial_size[1] * point.h / point.initial_size[1]
        inst.angle = point.angle
        inst.vx = inst.vy = 0.0
        inst.on_floor = False
        inst.alive = True
        inst.behavior_state.clear()
        if "bullet" in inst.behaviors:
            inst.behavior_state["bullet"] = {"initialized": False, "angle": point.angle}
        if inst not in rt.objects[obj]:
            rt.objects[obj].append(inst)
        if inst in dead:
            dead.remove(inst)
    rt._update_attachments()


@action("attach_to", "прикрепить к объекту", "global",
       "child:type", "parent:type", "offset_x:number", "offset_y:number",
       "inherit_rotation:bool", "inherit_scale:bool")
def attach_to(rt, sel, child_type, parent_type, offset_x, offset_y, inherit_rotation, inherit_scale):
    parents = rt.live(sel, parent_type)
    if not parents:
        return
    parent = parents[0]
    inherit_rotation = bool(inherit_rotation)
    ox, oy = bounded(offset_x), bounded(offset_y)
    inherit_scale = bool(inherit_scale)
    scale_x = parent.w / parent.initial_size[0] if inherit_scale else 1.0
    scale_y = parent.h / parent.initial_size[1] if inherit_scale else 1.0
    state_angle = 0.0
    for child in sel.get(child_type, rt.objects.get(child_type, ())):
        if not child.alive:
            continue
        state_angle = child.angle - parent.angle if inherit_rotation else child.angle
        child.behavior_state["attached"] = {
            "parent": parent, "x": ox, "y": oy,
            "inherit_rotation": inherit_rotation, "inherit_scale": inherit_scale,
            "angle": state_angle,
        }
        child.w = child.initial_size[0] * scale_x
        child.h = child.initial_size[1] * scale_y
        if inherit_rotation:
            radians = math.radians(parent.angle)
            local_x, local_y = ox * scale_x, oy * scale_y
            child.x = parent.x + local_x * math.cos(radians) - local_y * math.sin(radians)
            child.y = parent.y + local_x * math.sin(radians) + local_y * math.cos(radians)
            child.angle = (parent.angle + state_angle) % 360.0
        else:
            child.x, child.y = parent.x + ox * scale_x, parent.y + oy * scale_y


@action("set_transform", "задать трансформацию", "instance",
       "obj:type", "x:number", "y:number", "w:number", "h:number", "angle:number")
def set_transform(rt, inst, x, y, w, h, angle):
    inst.x, inst.y = bounded(x), bounded(y)
    inst.w, inst.h = max(bounded(w, 1e4), 1.0), max(bounded(h, 1e4), 1.0)
    inst.angle = bounded(angle, 360000.0) % 360.0
    rt._update_attachments(inst)


@action("set_angle", "задать угол", "instance", "obj:type", "angle:number")
def set_angle(rt, inst, angle):
    inst.angle = bounded(angle, 360000.0) % 360.0
    rt._update_attachments(inst)


@action("set_scale", "задать масштаб", "instance",
       "obj:type", "scale_x:number", "scale_y:number")
def set_scale(rt, inst, scale_x, scale_y):
    sx, sy = max(bounded(scale_x, 1000.0), 0.01), max(bounded(scale_y, 1000.0), 0.01)
    inst.w = min(inst.initial_size[0] * sx, 10000.0)
    inst.h = min(inst.initial_size[1] * sy, 10000.0)
    rt._update_attachments(inst)


@action("rotate_by", "повернуть на", "instance", "obj:type", "angle:number")
def rotate_by(rt, inst, angle):
    inst.angle = (inst.angle + bounded(angle, 360000.0)) % 360.0
    rt._update_attachments(inst)


@action("play_sound", "звук", "global", "freq:number", "ms:number")
def play_sound(rt, sel, freq, ms):
    if rt.audio:
        rt.audio.tone(freq, ms)


@action("set_effect", "эффект экрана", "global", "effect:effect", "strength:number")
def set_effect(rt, sel, effect, strength):
    rt.effect = (effect, min(max(strength, 0.0), 1.0))


@action("emit", "послать сигнал", "global", "name:signal")
def emit(rt, sel, name):
    # Выборка едет вместе с сигналом: обработчик знает, о каких объектах речь
    rt.signals.append((name, dict(sel)))


@action("restart", "перезапустить уровень", "global")
def restart(rt, sel):
    rt.restart_requested = True


# Компилятор разворачивает операции, которым нужен контекст дерева правил.
action("wait", "подождать (сек)", "global", "seconds:number")(None)
action("call", "вызвать функцию", "global", "name:func")(None)
action("start_task", "запустить параллельную задачу", "global", "name:func", "task:var")(None)
action("wait_task", "дождаться задачи", "global", "task:var")(None)
action("join_tasks", "дождаться всех задач", "global", "tasks:tasks")(None)
action("race_tasks", "дождаться первой задачи", "global", "tasks:tasks", "winner:var")(None)


@action("cancel_task", "отменить задачу", "global", "task:var")
def cancel_task(rt, sel, task):
    rt.cancel_task(rt.vars.get(task, 0))


@action("go_scene", "перейти на сцену", "global", "name:scene")
def go_scene(rt, sel, name):
    rt.next_scene = name


@action("group_on", "включить группу", "global", "name:group")
def group_on(rt, sel, name):
    rt.off.discard(name)


@action("group_off", "выключить группу", "global", "name:group")
def group_off(rt, sel, name):
    rt.off.add(name)


@action("save_vars", "сохранить прогресс", "global")
def save_vars(rt, sel):
    rt.save()


@action("load_vars", "загрузить прогресс", "global")
def load_vars(rt, sel):
    rt.load()


for _name, _fn in (("abs", abs), ("floor", math.floor), ("round", round), ("sin", math.sin),
                   ("cos", math.cos)):
    function(_name, "number", "number")(lambda rt, sel, v, f=_fn: float(f(v)))
function("sqrt", "number", "number")(lambda rt, sel, v: math.sqrt(v) if v > 0 else 0.0)
function("min", "number", "number", "number")(lambda rt, sel, a, b: min(a, b))
function("max", "number", "number", "number")(lambda rt, sel, a, b: max(a, b))
function("clamp", "number", "number", "number", "number")(
    lambda rt, sel, v, lo, hi: max(lo, min(v, hi)))
function("random", "number", "number", "number")(lambda rt, sel, a, b: rt.rng.uniform(a, b))
function("count", "number", "type")(lambda rt, sel, t: float(len(rt.live(sel, t))))


@function("str", "string", "number")
def _str(rt, sel, v):
    return str(int(v)) if math.isfinite(v) and v == int(v) else f"{v:.2f}"


@background_function("sum_squares")
def _sum_squares(start, stop):
    start, stop = int(start), int(stop)
    if stop < start or stop - start > 10_000_000:
        raise ValueError("диапазон должен быть от 0 до 10 000 000 элементов")
    return sum(value * value for value in range(start, stop))


@background_function("count_primes")
def _count_primes(start, stop):
    start, stop = max(2, int(start)), int(stop)
    if stop < start or stop - start > 2_000_000:
        raise ValueError("диапазон должен быть от 0 до 2 000 000 элементов")
    count = 0
    for value in range(start, stop):
        if value == 2:
            count += 1
        elif value > 2 and value % 2:
            limit, divisor = math.isqrt(value), 3
            while divisor <= limit and value % divisor:
                divisor += 2
            count += divisor > limit
    return count


action("start_background", "запустить фоновый расчёт", "global",
       "job:var", "function:background", "start:number", "stop:number")(None)
action("wait_background", "получить результат расчёта", "global", "job:var", "result:var")(None)

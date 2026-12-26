"""Симуляция с фиксированным шагом и отрисовка мира."""
import copy
import hashlib
import json
import math
import os
import random
from concurrent.futures import ThreadPoolExecutor

from . import library  # noqa: F401 — регистрирует словарь правил
from .behaviors import run_behavior
from .compiler import compile_rules
from .registry import BACKGROUND_FUNCTIONS
from .world import Grid, Instance
from .vector_core.scene import VectorSceneBridge

_BACKGROUND_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="fuse-background")

DT = 1 / 60
MAX_INSTANCES = 20000  # правило «создавать каждый тик» не должно повесить редактор
MAX_RESPAWNABLE_PER_TYPE = 256
MAX_WAITING = 2000
MAX_TASKS = 2000
MAX_CALL_DEPTH = 16


class Game:
    def __init__(self, project, input_, audio=None, seed=0, base_dir=".", scene="main", save_path=None):
        self.input, self.audio, self.seed, self.base_dir = input_, audio, seed, base_dir
        self.save_path, self.saved_vars = save_path, None
        self.scene = scene
        self.dt = DT
        self.project = copy.deepcopy(project)
        self.vector_scene = VectorSceneBridge(self.project.get("vector_library"))
        self.rules, self.errors = compile_rules(self.project)
        self.reset()

    def reset(self):
        p = self.project
        self.input.bind(p["input"], p["touch"])
        self.rng = random.Random(self.seed)
        self.vars = dict(p["variables"])
        self.time = 0.0
        self.restart_requested = False
        self.runtime_errors = {}
        self.load_scene(self.scene)

    def load_scene(self, name):
        """Объекты, таймеры и ожидания принадлежат сцене; переменные игры переживают переход."""
        p = self.project
        self.scene, self.next_scene = name, None
        self.world = tuple(p.get("scenes", {}).get(name, {}).get("world", p["size"]))
        self.objects = {type_name: [] for type_name in p["types"]}
        self.dead_objects = {type_name: [] for type_name in p["types"]}
        for data in p["instances"]:
            if data.get("scene", "main") == name:
                self.spawn(data["type"], data["x"], data["y"], data.get("w"), data.get("h"), data.get("angle"))
        self.frame = 0
        self.fired, self.hit, self.timers, self.seen = {}, {}, {}, {}
        self.signals, self.effect = [], ("none", 0.0)
        self.waiting, self.taps, self.off, self.depth = [], [], set(), 0
        for job in getattr(self, "background_jobs", {}).values():
            job.cancel()
        self.background_jobs, self.next_background_id = {}, 1
        self.tasks, self.next_task_id = {}, 1
        self.camera = (0.0, 0.0)
        self.follow()

    def follow(self):
        view_w, view_h = self.project["size"]
        for items in self.objects.values():
            for inst in items:
                if "camera" in inst.behaviors:
                    self.camera = (max(0.0, min(inst.x - view_w / 2, self.world[0] - view_w)),
                                   max(0.0, min(inst.y - view_h / 2, self.world[1] - view_h)))
                    return

    def tap(self, x, y):
        """Нажатие в координатах экрана игры (0..size)."""
        self.taps.append((x, y))

    def instance_at(self, type_name, x, y):
        for inst in reversed(self.objects.get(type_name, ())):
            wx, wy = (x, y) if inst.fixed else (x + self.camera[0], y + self.camera[1])
            dx, dy = wx - inst.x, wy - inst.y
            angle = math.radians(inst.angle)
            local_x = dx * math.cos(angle) + dy * math.sin(angle)
            local_y = -dx * math.sin(angle) + dy * math.cos(angle)
            if inst.alive and abs(local_x) <= inst.w / 2 and abs(local_y) <= inst.h / 2:
                return inst
        return None

    def later(self, seconds, fn, rule_id):
        if len(self.waiting) < MAX_WAITING:
            self.waiting.append((self.frame + max(1, round(min(seconds, 3600) / DT)), fn, rule_id))

    def active(self, rule):
        return rule.group not in self.off and rule.scene in (None, self.scene)

    def call(self, name, sel, args):
        for rule in self.rules:
            if rule.trigger == "function" and rule.arg == name and self.active(rule):
                yield from rule.fn(self, sel, args)

    def _new_task(self, rule_id, coroutine):
        if len(self.tasks) >= MAX_TASKS:
            raise RuntimeError("достигнут лимит параллельных задач")
        task_id = self.next_task_id
        self.next_task_id += 1
        self.tasks[task_id] = {"id": task_id, "rule": rule_id, "coroutine": coroutine,
                               "wake": self.frame, "status": "running"}
        self._resume_task(task_id)
        return task_id

    def _resume_task(self, task_id):
        task = self.tasks.get(task_id)
        if not task or task["status"] != "running":
            return
        try:
            delay = next(task["coroutine"])
            frames = max(1, round(max(float(delay), 0.0) / DT))
            task["wake"] = self.frame + frames
        except StopIteration:
            task["status"] = "completed"
        except Exception as err:
            task["status"] = "failed"
            self.runtime_errors[task["rule"]] = f"{type(err).__name__}: {err}"

    def start_task(self, name, sel, args):
        rules = [r for r in self.rules if r.trigger == "function" and r.arg == name and self.active(r)]
        if not rules:
            return 0
        def run():
            for rule in rules:
                yield from rule.fn(self, dict(sel), args)
        return self._new_task(rules[0].id, run())

    def wait_task(self, task_id):
        while task_id in self.tasks and self.tasks[task_id]["status"] == "running":
            yield 0.0

    def join_tasks(self, task_ids):
        """Ожидает завершения всех переданных задач, не блокируя игровой тик."""
        ids = tuple(dict.fromkeys(int(value) for value in task_ids if value))
        while any(self.tasks.get(task_id, {}).get("status") == "running" for task_id in ids):
            yield 0.0

    def race_tasks(self, task_ids):
        """Возвращает ID первой завершившейся задачи и отменяет проигравших."""
        ids = tuple(dict.fromkeys(int(value) for value in task_ids if value))
        if not ids:
            return 0
        while True:
            winner = next((task_id for task_id in ids
                           if self.tasks.get(task_id, {}).get("status") not in (None, "running")), None)
            if winner is not None:
                for task_id in ids:
                    if task_id != winner:
                        self.cancel_task(task_id)
                return winner
            if not any(self.tasks.get(task_id, {}).get("status") == "running" for task_id in ids):
                return 0
            yield 0.0

    def start_background(self, name, *args):
        """Отправляет только зарегистрированную чистую функцию в ограниченный пул потоков."""
        fn = BACKGROUND_FUNCTIONS.get(name)
        if fn is None:
            raise ValueError(f"неизвестная фоновая функция: {name}")
        if len(self.background_jobs) >= 2000:
            self.background_jobs = {key: job for key, job in self.background_jobs.items()
                                    if not job.done()}
        if len(self.background_jobs) >= 2000:
            raise RuntimeError("достигнут лимит фоновых задач")
        job_id = self.next_background_id
        self.next_background_id += 1
        self.background_jobs[job_id] = _BACKGROUND_POOL.submit(fn, *args)
        return job_id

    def wait_background(self, job_id):
        future = self.background_jobs.get(int(job_id))
        if future is None:
            raise ValueError("фоновая задача не найдена")
        while not future.done():
            yield 0.0
        return future.result()

    def cancel_task(self, task_id):
        task = self.tasks.get(task_id)
        if task and task["status"] == "running":
            task["status"] = "cancelled"
            task["coroutine"].close()

    def _advance_tasks(self):
        for task_id, task in tuple(self.tasks.items()):
            if task["status"] == "running" and task["wake"] <= self.frame:
                self._resume_task(task_id)
        if len(self.tasks) > MAX_TASKS // 2:
            self.tasks = {key: task for key, task in self.tasks.items()
                          if task["status"] == "running"}

    def close(self):
        for task_id in tuple(self.tasks):
            self.cancel_task(task_id)
        for job in self.background_jobs.values():
            job.cancel()
        self.background_jobs.clear()

    def save(self):
        self.saved_vars = dict(self.vars)
        if self.save_path:
            with open(self.save_path, "w", encoding="utf-8") as f:
                json.dump(self.saved_vars, f, ensure_ascii=False)

    def load(self):
        data = self.saved_vars
        if self.save_path:
            try:
                with open(self.save_path, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                pass  # первый запуск: сохранения ещё нет
        if isinstance(data, dict):
            for name, value in data.items():
                if name in self.vars and type(value) is type(self.vars[name]):
                    self.vars[name] = value

    def reload_logic(self, project):
        """Горячая перезагрузка: новые правила и внешний вид, позиции и счёт остаются."""
        for task_id in tuple(self.tasks):
            self.cancel_task(task_id)
        self.tasks.clear()
        for job in self.background_jobs.values():
            job.cancel()
        self.background_jobs.clear()
        self.project = copy.deepcopy(project)
        self.vector_scene = VectorSceneBridge(self.project.get("vector_library"))
        self.rules, self.errors = compile_rules(self.project)
        self.runtime_errors = {}
        self.world = tuple(self.project.get("scenes", {}).get(self.scene, {}).get("world", self.project["size"]))
        self.input.bind(self.project["input"], self.project["touch"])
        for name, value in self.project["variables"].items():
            if name not in self.vars or type(self.vars[name]) is not type(value):
                self.vars[name] = value
        self.objects = {n: self.objects.get(n, []) for n in self.project["types"]}
        self.dead_objects = {n: self.dead_objects.get(n, []) for n in self.project["types"]}
        for name, items in self.objects.items():
            spec = self.project["types"][name]
            for inst in items + self.dead_objects.get(name, []):
                inst.apply_look(spec)
                for var, value in spec.get("vars", {}).items():
                    inst.vars.setdefault(var, value)
            self.dead_objects[name] = [
                inst for inst in self.dead_objects.get(name, []) if "respawnable" in inst.behaviors
            ]

    def spawn(self, type_name, x, y, w=None, h=None, angle=None):
        if sum(map(len, self.objects.values())) >= MAX_INSTANCES:
            return None
        inst = Instance(type_name, self.project["types"][type_name], x, y, w, h, angle)
        self.objects[type_name].append(inst)
        return inst

    def live(self, sel, type_name):
        return [i for i in sel.get(type_name, self.objects[type_name]) if i.alive]

    def first(self, sel, type_name):
        found = self.live(sel, type_name)
        if found:
            return found[0]
        # Пустая выборка читается нулями, а не роняет кадр
        return Instance(type_name, self.project["types"][type_name], 0, 0)

    def pick(self, sel, type_name, test):
        result = dict(sel)
        result[type_name] = [i for i in self.live(sel, type_name) if test(i)]
        return result

    def pairs(self, test, sel, a_type, b_type):
        """Каждая пара получает свою выборку: действие касается ровно этих двух."""
        first, second = self.live(sel, a_type), self.live(sel, b_type)
        grid = Grid(second) if len(first) * len(second) > 128 else None
        for a in first:
            for b in (grid.near(a) if grid else second):
                if a.alive and b.alive and test(a, b):
                    pair = dict(sel)
                    pair[a_type], pair[b_type] = [a], [b]
                    yield pair

    def touching(self, test, sel, a, b_type):
        return any(test(a, b) for b in self.live(sel, b_type))

    def once(self, key):
        previous = self.seen.get(key)
        self.seen[key] = self.frame
        return previous is None or previous < self.frame - 1

    @staticmethod
    def div(a, b):
        return a / b if b else 0.0

    @staticmethod
    def floordiv(a, b):
        return a // b if b else 0.0

    @staticmethod
    def mod(a, b):
        return math.fmod(a, b) if b else 0.0

    @staticmethod
    def join(a, b):
        return (a + b)[:2000]

    def _guard(self, rule_id, fn, *args):
        try:
            fn(*args)
        except Exception as err:  # ошибка расширения не должна закрывать редактор
            self.runtime_errors[rule_id] = f"{type(err).__name__}: {err}"

    def _prune_objects(self):
        for name, items in self.objects.items():
            active, dead = [], self.dead_objects.setdefault(name, [])
            for inst in items:
                if inst.alive:
                    active.append(inst)
                elif "respawnable" in inst.behaviors and inst not in dead:
                    if len(dead) >= MAX_RESPAWNABLE_PER_TYPE:
                        dead.pop(0)
                    dead.append(inst)
            self.objects[name] = active

    def _run(self, rule, incoming, args=None):
        try:
            self._new_task(rule.id, rule.fn(self, incoming, args))
        except Exception as err:
            self.runtime_errors[rule.id] = f"{type(err).__name__}: {err}"
        self._prune_objects()

    def _update_attachments(self, parent=None, solids=None):
        for items in list(self.objects.values()):
            for inst in items:
                if not inst.alive or "attached" not in inst.behaviors:
                    continue
                state = inst.behavior_state.get("attached")
                if parent is not None and (not state or state.get("parent") is not parent):
                    continue
                try:
                    run_behavior(self, "attached", inst, inst.behaviors["attached"], solids)
                except Exception as err:
                    self.runtime_errors[f"behavior:{inst.type}:attached"] = f"{type(err).__name__}: {err}"
                if solids is not None and inst.alive and "solid" in inst.behaviors:
                    solids.update(inst)
                if solids is not None and inst.alive and "jumpthru" in inst.behaviors:
                    self.jumpthrus.update(inst)

    def step(self):
        self.frame += 1
        self.time += DT
        self._advance_tasks()
        all_instances = [i for items in self.objects.values() for i in items if i.alive]
        solids = Grid([i for i in all_instances if "solid" in i.behaviors])
        self.jumpthrus = Grid([i for i in all_instances if "jumpthru" in i.behaviors])
        for items in list(self.objects.values()):
            for inst in items:
                if not inst.alive:
                    continue
                for name, props in inst.behaviors.items():
                    if name == "attached":
                        continue
                    try:
                        run_behavior(self, name, inst, props, solids)
                    except Exception as err:
                        key = f"behavior:{inst.type}:{name}"
                        self.runtime_errors[key] = f"{type(err).__name__}: {err}"
                if inst.alive and "solid" in inst.behaviors:
                    solids.update(inst)
                if inst.alive and "jumpthru" in inst.behaviors:
                    self.jumpthrus.update(inst)
        # Attachments resolve after movement so sockets follow the parent's final transform this tick.
        self._update_attachments(solids=solids)
        self.follow()
        taps, self.taps = self.taps, []
        for x, y in taps:
            # Цели выбираются до правил: реакция первого не должна менять, что нажали
            targets = [(r, self.instance_at(r.arg, x, y)) for r in self.rules
                       if r.trigger == "tap" and self.active(r)]
            for rule, inst in targets:
                if inst and inst.alive:
                    self._run(rule, {rule.arg: [inst]})
        for rule in self.rules:
            kind = rule.trigger
            if not self.active(rule):
                continue
            if kind == "tick" or (kind == "start" and self.frame == 1):
                self._run(rule, {})
            elif kind == "pressed" and self.input.was_pressed(rule.arg):
                self._run(rule, {})
            elif kind == "every":
                elapsed = self.timers.get(rule.id, 0.0) + DT
                if elapsed >= rule.arg - 1e-9:
                    elapsed = max(elapsed - rule.arg, 0.0) if rule.arg > 0 else 0.0
                    self._run(rule, {})
                self.timers[rule.id] = elapsed
        due = [w for w in self.waiting if w[0] <= self.frame]
        if due:
            self.waiting = [w for w in self.waiting if w[0] > self.frame]
            for _, fn, rule_id in due:
                self._guard(rule_id, fn, self)
        # Ограничение раундов разрывает цикл «сигнал A шлёт B, B шлёт A»
        for _ in range(8):
            if not self.signals:
                break
            queue, self.signals = self.signals, []
            for name, sel in queue:
                for rule in self.rules:
                    if rule.trigger == "signal" and rule.arg == name and self.active(rule):
                        self._run(rule, sel)
        self.signals.clear()
        self._update_attachments()
        self.input.end_step()
        self._prune_objects()
        if self.restart_requested:
            self.reset()
        elif self.next_scene:
            self.load_scene(self.next_scene)

    def draw(self, renderer, rect):
        world = self.project["size"]
        self.follow()
        name, strength = self.effect
        if name != "none":
            renderer.begin_offscreen(rect[2], rect[3])
            renderer.view((0, 0, rect[2], rect[3]), world)
        else:
            renderer.view(rect, world)
        self.vector_scene.draw(
            renderer, self.project,
            (i for items in self.objects.values() for i in items),
            self.base_dir, self.camera, world,
        )
        if name != "none":
            renderer.end_offscreen(rect, name, strength, self.time)

    def state_hash(self):
        state = [(i.type, round(i.x, 4), round(i.y, 4), round(i.w, 4), round(i.h, 4),
                  round(i.angle, 4), i.alive, sorted(i.vars.items()))
                 for name, items in self.objects.items()
                 for i in items + self.dead_objects.get(name, [])]
        return hashlib.sha256(repr((self.scene, state, sorted(self.vars.items()))).encode()).hexdigest()


def draw_scene(renderer, project, instances, base_dir=".", camera=(0, 0), size=None):
    """Общая для игры и редактора, чтобы сцена выглядела одинаково."""
    width, height = size or project["size"]
    renderer.box(0, 0, width, height, project["background"])
    for i in instances:
        x, y = (i.x, i.y) if i.fixed else (i.x - camera[0], i.y - camera[1])
        if i.shape == "text":
            renderer.text(i.text, x - i.w / 2, y - i.h / 2, int(max(i.h, 8)), i.color)
            continue
        texture = renderer.image(os.path.join(base_dir, i.image)) if i.image else None
        if texture is not None:
            renderer.quad(x, y, i.w, i.h, (255, 255, 255), 2.0, i.angle, texture)
        else:
            renderer.quad(x, y, i.w, i.h, i.color, 1.0 if i.shape == "circle" else 0.0, i.angle)

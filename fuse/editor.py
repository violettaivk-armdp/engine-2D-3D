"""Визуальный редактор на том же рендерере, что и игра.

Интерфейс immediate-mode: каждый кадр заново строится из модели, поэтому
рассинхронизации виджетов и проекта не бывает.
"""
import copy
import math
import os

import pygame

from . import project as projects
from .controls import Controls
from .editor_model import EditorModel
from .platform import letterbox
from .registry import ACTIONS, BEHAVIORS, CONDITIONS, TRIGGERS
from .runtime import Game
from .vector_core.scene import VectorSceneBridge
from .ui import ACCENT, BAD, CARD, CHIP, DIM, GOOD, Flow, Screen, inside
from .world import Instance

PALETTE = ([90, 170, 255], [255, 205, 60], [110, 200, 110], [230, 90, 90], [170, 130, 240],
           [150, 150, 160], [255, 255, 255])
SHAPES = ("rect", "circle", "text")
LIVE_FRAMES = 10
HINTS = {"tool.type": "имя объекта", "tool.var": "имя=значение", "tool.newscene": "имя сцены",
         "tool.function": "имя(урон, подпись:text)"}
PROP_LABELS = {"speed": "скорость", "jump": "прыжок", "gravity": "гравитация", "bounce": "отскок",
               "acceleration": "ускорение", "deceleration": "торможение", "max_fall": "предел падения",
               "double_jump": "доп. прыжки", "directions": "направления", "amplitude": "амплитуда",
               "period": "период", "axis": "ось (0 X / 1 Y)", "angle": "начальный угол", "max_speed": "макс. скорость", "turn_speed": "скорость поворота"}


def tidy(value):
    return int(value) if isinstance(value, float) and value.is_integer() else value


class Editor(Screen):
    title = "редактор"

    def __init__(self, app, path):
        super().__init__(app)
        self.path = path
        exists = os.path.exists(path)
        data = projects.load(path) if exists else projects.new_project()
        self.saved = copy.deepcopy(data)
        self.leave_armed = False
        self.base_dir = os.path.dirname(os.path.abspath(path))
        self.model = EditorModel(data)
        self.vector_library = copy.deepcopy(data.get("vector_library"))
        self.vector_scene = VectorSceneBridge(self.vector_library)
        self.model.listeners.append(self._on_change)
        self.game = None
        self.brush = self.selected_type = self.selected = None
        self.focus_key = None
        self.scene = "main"
        self.zoom = 1.0
        self.camera = [0.0, 0.0]
        self.pan_drag = None
        self.drag = None
        self.block_drag = self.block_drop = self.block_drop_target = None
        self.active_rule = None
        self.palette_scroll = 0
        self.input_state = None  # (id, текст, функция применения)
        self.picker = None
        self.picker_target = None
        self.scroll, self.side_scroll, self.picker_scroll = 0, 0, 0
        self.content_height, self.side_height = 0, 0
        self.tab = "rules"  # вкладка правой панели на телефоне
        self.scene_area, self.panel, self.side = (0, 40, 720, 405), (724, 40, 556, 680), (0, 450, 720, 270)
        self.controls = Controls()

    def _on_change(self, data):
        if data.get("vector_library") != self.vector_library:
            self.vector_library = copy.deepcopy(data.get("vector_library"))
            self.vector_scene = VectorSceneBridge(self.vector_library)
        if self.game:
            self.game.reload_logic(data)

    def toggle_play(self):
        if self.game:
            self.game.close()
            self.game = None
        else:
            # Играем с той сцены, которую редактируем: уровень проверяется без прохождения меню
            self.game = Game(self.model.data, self.window.input, self.window.audio,
                             base_dir=self.base_dir, scene=self.scene, save_path=self.path + ".save")
        self.selected = self.drag = self.picker = self.input_state = None
        self.focus_key = None
        self.keyboard(False)

    def keyboard(self, show):
        if self.touch:
            (pygame.key.start_text_input if show else pygame.key.stop_text_input)()

    def history(self, step):
        step()
        self.selected = self.drag = None
        self.focus_key = None

    def save(self):
        projects.save(self.path, self.model.data)
        self.saved = copy.deepcopy(self.model.data)
        self.message = "Сохранено"

    def back(self):
        # «Назад» сначала закрывает самое верхнее: ввод, список, игру
        if self.input_state:
            self.input_state = None
            self.keyboard(False)
        elif self.picker:
            self.picker = None
            self.picker_target = None
        elif self.game:
            self.toggle_play()
        else:
            return False
        return True

    def may_leave(self):
        """Первая попытка уйти с несохранённым только предупреждает."""
        self.commit()
        if self.leave_armed or self.model.data == self.saved:
            return True
        self.leave_armed = True
        self.message = "Не сохранено! Повторите, чтобы выйти без сохранения"
        return False

    def step(self):
        if self.game:
            self.game.step()
        else:
            self.window.input.end_step()

    def safely(self, fn, *args):
        try:
            fn(*args)
            self.message = ""
        except (projects.ProjectError, KeyError, ValueError) as err:
            self.message = str(err)

    def edit_text(self, key, value, apply):
        self.input_state = (key, str(value), apply)
        self.keyboard(True)

    def commit(self):
        if self.input_state:
            _, text, apply = self.input_state
            self.input_state = None
            self.keyboard(False)
            self.safely(apply, text)

    # --- ввод -------------------------------------------------------------
    def scene_rect(self):
        pw, ph = self.view_size()
        ax, ay, aw, ah = self.scene_area
        k = min(aw / pw, ah / ph)
        return ax + (aw - pw * k) / 2, ay + (ah - ph * k) / 2, pw * k, ph * k

    def world_size(self):
        return self.model.data["size"] if self.game else self.model.world(self.scene)

    def view_size(self):
        """Размер видимой части мира с учётом масштаба редактора."""
        width, height = self.world_size()
        return (width / self.zoom, height / self.zoom) if not self.game else (width, height)

    def clamp_camera(self):
        world_w, world_h = self.world_size()
        view_w, view_h = self.view_size()
        if view_w >= world_w:
            self.camera[0] = (world_w - view_w) / 2
        else:
            self.camera[0] = min(max(self.camera[0], 0.0), world_w - view_w)
        if view_h >= world_h:
            self.camera[1] = (world_h - view_h) / 2
        else:
            self.camera[1] = min(max(self.camera[1], 0.0), world_h - view_h)

    def set_zoom(self, factor, anchor=None):
        if self.game:
            return
        old_w, old_h = self.view_size()
        rect = self.scene_rect()
        if anchor is None:
            anchor = (rect[0] + rect[2] / 2, rect[1] + rect[3] / 2)
        fx = min(max((anchor[0] - rect[0]) / rect[2], 0.0), 1.0)
        fy = min(max((anchor[1] - rect[1]) / rect[3], 0.0), 1.0)
        world_x = self.camera[0] + fx * old_w
        world_y = self.camera[1] + fy * old_h
        self.zoom = min(max(self.zoom * factor, 0.5), 8.0)
        new_w, new_h = self.view_size()
        self.camera = [world_x - fx * new_w, world_y - fy * new_h]
        self.clamp_camera()

    def reset_view(self):
        self.zoom, self.camera = 1.0, [0.0, 0.0]

    def to_world(self, ui_pos):
        x, y, w, h = self.scene_rect()
        view_w, view_h = self.view_size()
        origin = self.camera if not self.game else (0.0, 0.0)
        return (origin[0] + (ui_pos[0] - x) * view_w / w,
                origin[1] + (ui_pos[1] - y) * view_h / h)

    def instance_at(self, pos, slack=0):
        for index in range(len(self.model.data["instances"]) - 1, -1, -1):
            d = self.model.data["instances"][index]
            if d.get("scene", "main") != self.scene:
                continue
            spec = self.model.data["types"][d["type"]]
            i = Instance(d["type"], spec, d["x"], d["y"], d.get("w"), d.get("h"), d.get("angle"))
            dx, dy = pos[0] - i.x, pos[1] - i.y
            angle = math.radians(i.angle)
            local_x = dx * math.cos(angle) + dy * math.sin(angle)
            local_y = -dx * math.sin(angle) + dy * math.cos(angle)
            if abs(local_x) <= max(i.w / 2, slack) and abs(local_y) <= max(i.h / 2, slack):
                return index
        return None

    def find(self, pos):
        # Маленький объект под пальцем: зона захвата не меньше 40 единиц экрана
        slack = 20 * self.view_size()[0] / self.scene_rect()[2] if self.touch else 0
        world = self.to_world(pos)
        exact = self.instance_at(world)
        return exact if exact is not None or not slack else self.instance_at(world, slack)

    def on_scene(self, key, pos):
        return key is None and not self.game and not self.picker and inside(self.scene_rect(), pos)

    def on_touch_down(self, pos):
        if not self.game or self.picker or self.input_state:
            return
        if self.touch:
            self.controls.tap(self.game, (pos[0] * self.k, pos[1] * self.k))
        elif inside(self.scene_rect(), pos):
            x, y = self.to_world(pos)
            self.game.tap(x, y)

    def transform_handle(self, pos):
        if self.selected is None or self.selected >= len(self.model.data["instances"]):
            return None
        item = self.model.data["instances"][self.selected]
        if item.get("scene", "main") != self.scene:
            return None
        spec = self.model.data["types"][item["type"]]
        width, height = item.get("w", spec.get("w", 32)), item.get("h", spec.get("h", 32))
        world = self.to_world(pos)
        angle = math.radians(item.get("angle", 0.0))
        dx, dy = world[0] - item["x"], world[1] - item["y"]
        local_x = dx * math.cos(angle) + dy * math.sin(angle)
        local_y = -dx * math.sin(angle) + dy * math.cos(angle)
        scale = self.view_size()[0] / self.scene_rect()[2]
        hit = 8 * scale
        for sx in (-1, 1):
            for sy in (-1, 1):
                if math.hypot(local_x - sx * width / 2,
                               local_y - sy * height / 2) <= hit:
                    return {
                        "mode": "resize", "index": self.selected, "sx": sx, "sy": sy,
                        "anchor_x": -sx * width / 2,
                        "anchor_y": -sy * height / 2,
                        "center_x": item["x"], "center_y": item["y"],
                        "angle": angle, "first": True,
                    }
        handle_local_y = -height / 2 - 24 * scale
        handle_x = item["x"] - handle_local_y * math.sin(angle)
        handle_y = item["y"] + handle_local_y * math.cos(angle)
        if math.hypot(world[0] - handle_x, world[1] - handle_y) <= hit:
            return {
                "mode": "rotate", "index": self.selected,
                "center_x": item["x"], "center_y": item["y"],
                "start_pointer": math.atan2(world[1] - item["y"], world[0] - item["x"]),
                "start_angle": item.get("angle", 0.0), "first": True,
            }
        return None

    def on_press(self, key, pos, button):
        parts = (key or "").split(".")
        if button == 1 and len(parts) == 3 and parts[0] == "palette" and parts[1] in ("if", "do"):
            rid = self.active_rule_id()
            if rid:
                self.block_drag = ("palette", rid, parts[1], parts[2])
                self.block_drop = self.block_drop_target = None
                return True
        if button == 1 and self.picker and self.picker_target and len(parts) == 2 and parts[0] == "pick":
            rid, section = self.picker_target
            self.block_drag = ("palette", rid, section, parts[1])
            self.block_drop = self.block_drop_target = None
            self.picker = None
            self.picker_target = None
            return True
        if button == 1 and len(parts) == 5 and parts[0] == "rule" and parts[2] in ("if", "do", "else") and parts[4] in ("op", "not") and parts[3].isdigit():
            self.block_drag = ("block", parts[1], parts[2], int(parts[3]))
            self.block_drop = self.block_drop_target = None
            return True
        if key != "tool.menu":
            self.leave_armed = False
        if button == 1 and self.on_scene(key, pos):
            transform = self.transform_handle(pos)
            if transform:
                self.drag = transform
                return True
            found = self.find(pos)
            if found is not None:
                d = self.model.data["instances"][found]
                world = self.to_world(pos)
                self.drag = {
                    "mode": "move", "index": found,
                    "dx": world[0] - d["x"], "dy": world[1] - d["y"], "first": True,
                }
                self.selected, self.selected_type = found, d["type"]
                return True
            if not self.brush:
                self.pan_drag = (pos, tuple(self.camera))
                return True
        return False

    def on_drag(self, pos):
        if self.block_drag:
            kind, source_rid, section, source = self.block_drag
            self.block_drop = self.block_drop_target = None
            for key, (rect, _) in self.areas.items():
                parts = key.split(".")
                if parts[0] != "rule" or not inside(rect, pos):
                    continue
                rid = parts[1]
                if len(parts) == 3 and parts[2].startswith("add_"):
                    target_section = parts[2][4:]
                    if target_section != section and not (kind == "palette" and section == "do" and target_section == "else"):
                        continue
                    index = len(self.model.find_rule(rid)[0].get(target_section, []))
                elif (len(parts) == 5 and parts[2] in ("if", "do", "else") and
                      parts[4] in ("op", "not") and parts[3].isdigit()):
                    target_section = parts[2]
                    if target_section != section and not (kind == "palette" and section == "do" and target_section == "else"):
                        continue
                    index = int(parts[3])
                else:
                    continue
                if kind == "block" and (rid != source_rid or target_section != section):
                    continue
                self.block_drop = index
                self.block_drop_target = (rid, target_section, index, key)
                break
            return
        if self.pan_drag and self.pointer["moved"]:
            start, origin = self.pan_drag
            rect = self.scene_rect()
            view_w, view_h = self.view_size()
            self.camera = [origin[0] - (pos[0] - start[0]) * view_w / rect[2],
                           origin[1] - (pos[1] - start[1]) * view_h / rect[3]]
            self.clamp_camera()
            return
        if not self.drag or not self.pointer["moved"]:
            return
        x, y = self.to_world(pos)
        drag = self.drag
        index, mode = drag["index"], drag["mode"]
        d = self.model.data["instances"][index]
        self.selected, self.selected_type = index, d["type"]
        if mode == "move":
            moved = (round((x - drag["dx"]) / 4) * 4, round((y - drag["dy"]) / 4) * 4)
            if moved != (d["x"], d["y"]):
                self.model.move_instance(index, *moved, record=drag["first"])
                drag["first"] = False
        elif mode == "resize":
            angle = drag["angle"]
            dx, dy = x - drag["center_x"], y - drag["center_y"]
            local_x = dx * math.cos(angle) + dy * math.sin(angle)
            local_y = -dx * math.sin(angle) + dy * math.cos(angle)
            width = max(1.0, round(max(1.0, drag["sx"] * (local_x - drag["anchor_x"])) / 4) * 4)
            height = max(1.0, round(max(1.0, drag["sy"] * (local_y - drag["anchor_y"])) / 4) * 4)
            center_local_x = drag["anchor_x"] + drag["sx"] * width / 2
            center_local_y = drag["anchor_y"] + drag["sy"] * height / 2
            new_x = drag["center_x"] + center_local_x * math.cos(angle) - center_local_y * math.sin(angle)
            new_y = drag["center_y"] + center_local_x * math.sin(angle) + center_local_y * math.cos(angle)
            for key, value in (("x", new_x), ("y", new_y), ("w", width), ("h", height)):
                if abs(float(d.get(key, value)) - value) > 1e-6:
                    self.model.set_instance(index, key, value, record=drag["first"])
                    drag["first"] = False
        elif mode == "rotate":
            current = math.atan2(y - drag["center_y"], x - drag["center_x"])
            angle = (drag["start_angle"] + math.degrees(current - drag["start_pointer"])) % 360.0
            if abs(float(d.get("angle", 0.0)) - angle) > 1e-6:
                self.model.set_instance(index, "angle", angle, record=drag["first"])
                drag["first"] = False

    def on_release(self):
        if self.block_drag and self.block_drop_target and self.pointer is None:
            kind, source_rid, source_section, source = self.block_drag
            rid, section, index, _ = self.block_drop_target
            if kind == "palette":
                self.model.insert_item(rid, section, source, index)
            else:
                if ".add_" not in self.block_drop_target[3] and source < index:
                    index -= 1
                self.model.move_item_to(source_rid, source_section, source, index)
        self.block_drag = self.block_drop = self.block_drop_target = None
        self.drag = None
        self.pan_drag = None

    def cancel(self):
        super().cancel()
        self.drag = None
        self.pan_drag = None
        self.block_drag = self.block_drop = self.block_drop_target = None

    def wheel(self, delta):
        if not self.game and self.last_pos and inside(self.scene_rect(), self.last_pos):
            self.set_zoom(1.15 ** (-delta / 60), self.last_pos)
            return
        super().wheel(delta)

    def on_tap(self, key, pos, button):
        hit = self.areas.get(key)
        self.focus_key = key if hit else None
        # Кнопки строки ввода сами решают, что делать с набранным
        if not (key or "").startswith("input."):
            self.commit()
        if hit:
            hit[1]()
        elif self.picker:
            self.picker = None
        elif self.on_scene(key, pos):
            self.scene_click(pos, button)

    def scene_click(self, pos, button):
        found = self.find(pos)
        if button == 3:
            if found is not None:
                self.model.delete_instance(found)
                self.selected = None
        elif found is not None:
            self.selected, self.selected_type = found, self.model.data["instances"][found]["type"]
        elif self.brush in self.model.data["types"]:
            x, y = self.to_world(pos)
            self.model.add_instance(self.brush, round(x / 4) * 4, round(y / 4) * 4, self.scene)

    def delete_selected(self):
        if self.selected is not None:
            self.model.delete_instance(self.selected)
            self.selected = None

    def duplicate_selected(self):
        if self.selected is not None:
            self.selected = self.model.duplicate_instance(self.selected)

    def delete_instance_at(self, index):
        self.model.delete_instance(index)
        if self.selected == index:
            self.selected = None
        elif self.selected is not None and self.selected > index:
            self.selected -= 1

    def select_instance(self, index):
        self.selected = index
        self.selected_type = self.model.data["instances"][index]["type"]
        self.brush = None

    def move_selected_layer(self, step):
        if self.selected is None:
            return
        target = self.model.move_instance_order(self.selected, step)
        if target is not None:
            self.selected = target

    def cycle_instance_scene(self):
        if self.selected is None:
            return
        scenes = self.model.scenes()
        current = self.model.data["instances"][self.selected].get("scene", "main")
        target = scenes[(scenes.index(current) + 1) % len(scenes)]
        self.model.set_instance_scene(self.selected, target)
        self.scene = target
        self.reset_view()

    def delete_type(self, name):
        before = self.model.data["instances"]
        selected_type = before[self.selected]["type"] if self.selected is not None and self.selected < len(before) else None
        removed_before = sum(1 for item in before[:self.selected or 0] if item["type"] == name)
        self.safely(self.model.delete_type, name)
        if name not in self.model.data["types"]:
            if selected_type == name:
                self.selected = None
            elif self.selected is not None:
                self.selected -= removed_before
            if self.selected_type == name:
                self.selected_type = None
            if self.brush == name:
                self.brush = None

    def duplicate_type(self, name):
        try:
            self.selected_type = self.model.duplicate_type(name)
            self.selected = None
            self.brush = None
            self.message = ""
        except (projects.ProjectError, KeyError, ValueError) as err:
            self.message = str(err)

    def delete_scene(self):
        if self.scene == "main":
            self.message = "Главную сцену удалить нельзя"
            return
        self.safely(self.model.delete_scene, self.scene)
        if self.scene not in self.model.scenes():
            self.scene = "main"
            self.selected = None
            self.reset_view()

    def delete_function(self, name):
        self.safely(self.model.delete_function, name)

    def handle(self, e):
        if e.type == pygame.TEXTINPUT and self.input_state:
            key, text, apply = self.input_state
            self.input_state = (key, text + e.text, apply)
        elif e.type == pygame.KEYDOWN:
            self.leave_armed = False
            self.key(e)
        else:
            super().handle(e)

    def key(self, e):
        if self.input_state:
            key, text, apply = self.input_state
            if e.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.commit()
            elif e.key == pygame.K_BACKSPACE:
                text = "" if e.mod & pygame.KMOD_CTRL else text[:-1]
                self.input_state = (key, text, apply)
            return
        if e.mod & pygame.KMOD_CTRL:
            if e.key == pygame.K_z:
                self.history(self.model.undo)
            elif e.key == pygame.K_y:
                self.history(self.model.redo)
            elif e.key == pygame.K_s:
                self.save()
        elif e.key == pygame.K_F5:
            self.toggle_play()
        elif e.key == pygame.K_DELETE and self.selected is not None and not self.game:
            self.model.delete_instance(self.selected)
            self.selected = None

    # --- виджеты ----------------------------------------------------------
    def button(self, key, label, x, y, on_click, color=CHIP, clip=None, size=None):
        if key == self.focus_key:
            color = (76, 105, 166)
        return super().button(key, label, x, y, on_click, color, clip, size)

    def focus_caption(self):
        key = self.focus_key or ""
        parts = key.split(".")
        if len(parts) >= 3 and parts[0] == "rule":
            rid = parts[1]
            section = {"if": "условие", "do": "действие", "else": "ветка «иначе»",
                       "when": "триггер"}.get(parts[2], "свойство правила")
            argument = next((part for part in parts[4:] if part.startswith("a") and part[1:].isdigit()), None)
            if argument:
                section += f", параметр {int(argument[1:]) + 1}"
            return f"Выбрано: правило {rid} · {section}"
        if len(parts) > 1 and parts[0] == "type":
            return f"Выбрано: тип объекта «{parts[1]}»"
        if len(parts) > 1 and parts[0] == "insp":
            return "Выбрано: свойство объекта · " + " / ".join(parts[1:])
        if key.startswith("tool."):
            return "Активный инструмент: " + key.split(".", 1)[1]
        return "Выберите правило, параметр или объект"

    def field_label(self, key, value):
        editing = self.input_state and self.input_state[0] == key
        label = self.input_state[1] + "|" if editing else str(tidy(value))
        limit = 18 if self.touch else 30
        if len(label) > limit:
            label = "…" + label[1 - limit:]
        return label or " "

    def field(self, key, value, x, y, apply, clip=None, label=None):
        value = tidy(value)
        editing = self.input_state and self.input_state[0] == key
        return self.button(key, label or self.field_label(key, value), x, y,
                           lambda: self.edit_text(key, value, apply),
                           ACCENT if editing else (16, 18, 26), clip)

    def put(self, flow, key, label, fn, color=CHIP, clip=None):
        """Кнопка в потоке с переносом строк."""
        self.button(key, label, *flow.place(self.button_width(label)), fn, color, clip)

    def arg_widget(self, key, kind, value, args, flow, setter):
        choices = self.model.choices(kind, args)
        if choices is None:
            x, y = flow.place(self.button_width(self.field_label(key, value)))
            self.field(key, value, x, y, setter, self.panel)
            return

        def cycle():
            if choices:
                index = choices.index(value) + 1 if value in choices else 0
                setter(choices[index % len(choices)])
        self.put(flow, key, str(value) or "?", cycle, (70, 64, 110), self.panel)

    # --- панель правил ----------------------------------------------------
    def open_picker(self, title, table, choose, target=None):
        self.picker = (title, [(op, s.label) for op, s in table.items()], choose)
        self.picker_target = target
        self.picker_scroll = 0

    def active_rule_id(self):
        if self.active_rule and self.model.find_rule(self.active_rule):
            return self.active_rule

        def first(rules):
            for rule in rules:
                return rule["id"]
            return None

        self.active_rule = first(self.model.data["rules"])
        return self.active_rule

    def rule_menu(self, rid):
        """Действия над правилом целиком — по нажатию на его номер, как контекстное меню."""
        m = self.model
        actions = {
            "up": ("Выше", lambda: m.move_rule(rid, -1)),
            "down": ("Ниже", lambda: m.move_rule(rid, 1)),
            "copy": ("Копировать", lambda: m.duplicate_rule(rid)),
            "group": ("Задать группу", lambda: self.edit_text(
                f"rule.{rid}.group", m.find_rule(rid)[0].get("group", ""),
                lambda v: m.set_rule_key(rid, "group", v))),
        }
        self.picker = ("Правило " + rid, [(k, v[0]) for k, v in actions.items()], lambda k: actions[k][1]())
        self.picker_target = None
        self.picker_scroll = 0

    def is_live(self, marks, key):
        return bool(self.game) and self.game.frame - marks.get(key, -999) < LIVE_FRAMES

    def text_at(self, text, x, y, color=DIM):
        """Подпись, выровненная по середине строки кнопок."""
        self.r.text(text, x, y + (self.bh - self.font * 0.68) / 2, self.font, color)

    def item_menu(self, rid, section, index):
        actions = {
            "up": ("Переместить выше", lambda: self.model.move_item(rid, section, index, -1)),
            "down": ("Переместить ниже", lambda: self.model.move_item(rid, section, index, 1)),
            "copy": ("Дублировать блок", lambda: self.model.duplicate_item(rid, section, index)),
            "delete": ("Удалить блок", lambda: self.model.remove_item(rid, section, index)),
        }
        self.picker = ("Блок · " + rid, [(key, value[0]) for key, value in actions.items()],
                       lambda key: actions[key][1]())
        self.picker_target = None
        self.picker_scroll = 0

    def draw_item(self, rule, section, index, item, x, y):
        rid, m = rule["id"], self.model
        table = CONDITIONS if section == "if" else ACTIONS
        spec = table.get(item["op"])
        key = f"rule.{rid}.{section}.{index}"
        right = self.panel[0] + self.panel[2] - 6
        indent = 60 if self.touch else 52
        flow = Flow(x + indent, y, right, self.row)
        block_color = (48, 76, 112) if section == "do" else (62, 66, 92)
        self.r.box(x + indent - 5, y - 2, max(0, right - x - indent + 10), self.bh + 4, block_color)
        self.r.box(x + indent - 9, y - 2, 4, self.bh + 4, block_color)
        self.r.box(x + indent - 9, y + self.bh / 2 - 3, 8, 6, block_color)
        self.put(flow, key + ".del", "×", lambda: m.remove_item(rid, section, index), (60, 40, 48), self.panel)
        label = spec.label if spec else item["op"]
        if section == "if":
            if item.get("not"):
                label = "НЕ " + label
            color = GOOD if self.is_live(self.game.hit if self.game else {}, f"{rid}.{index}") else CARD
            self.put(flow, key + ".not", label, lambda: m.toggle_not(rid, index), color, self.panel)
            self.put(flow, key + ".menu", "⋯",
                     lambda: self.item_menu(rid, section, index), CHIP, self.panel)
        else:
            self.put(flow, key + ".op", label, lambda: self.item_menu(rid, section, index), CARD, self.panel)
        for a, ((_, kind), value) in enumerate(zip(m.params(spec, item["args"]) if spec else (), item["args"])):
            self.arg_widget(f"{key}.a{a}", kind, value, item["args"], flow,
                            lambda v, a=a: m.set_arg(rid, section, index, a, v))
        return flow.y + self.row

    def draw_rule(self, rule, depth, y):
        rid, m = rule["id"], self.model
        x = self.panel[0] + 8 + depth * (10 if self.touch else 20)
        right = self.panel[0] + self.panel[2] - 6
        live = self.is_live(self.game.fired if self.game else {}, rid)
        active_rule = self.focus_key.startswith(f"rule.{rid}.") if self.focus_key else False
        self.r.box(x, y, 6, self.bh, (90, 230, 130) if live else ACCENT if active_rule else DIM)
        delete_width = self.button_width("×")
        flow = Flow(x + 12, y, right - delete_width - 4, self.row)
        self.put(flow, f"rule.{rid}.title", rid,
                 lambda: setattr(self, "active_rule", rid),
                 ACCENT if self.active_rule_id() == rid else CARD, self.panel)
        self.put(flow, f"rule.{rid}.menu", "⋯", lambda: self.rule_menu(rid), CHIP, self.panel)
        key = f"rule.{rid}.group"
        if rule.get("group") or (self.input_state and self.input_state[0] == key):
            editing = self.input_state and self.input_state[0] == key
            label = self.field_label(key, rule.get("group", "")) if editing else "гр. " + rule["group"]
            x_, y_ = flow.place(self.button_width(label))
            self.field(key, rule.get("group", ""), x_, y_, lambda v: m.set_rule_key(rid, "group", v),
                       self.panel, label)
        if depth == 0 and len(m.scenes()) > 1:
            options = [""] + m.scenes()
            current = rule.get("scene", "")
            following = options[(options.index(current) + 1) % len(options)] if current in options else ""
            self.put(flow, f"rule.{rid}.scene", "сцена: " + (current or "все"),
                     lambda: m.set_rule_key(rid, "scene", following), CHIP, self.panel)
        when = rule.get("when") or {"op": "tick", "args": []}
        if depth == 0:
            self.put(flow, f"rule.{rid}.trigger",
                     "когда: " + getattr(TRIGGERS.get(when["op"]), "label", when["op"]),
                     lambda: self.open_picker("Триггер", TRIGGERS, lambda op: m.set_trigger(rid, op)),
                     ACCENT, self.panel)
            for a, ((_, kind), value) in enumerate(zip(getattr(TRIGGERS.get(when["op"]), "params", ()), when["args"])):
                self.arg_widget(f"rule.{rid}.when.0.a{a}", kind, value, when["args"], flow,
                                lambda v, a=a: m.set_arg(rid, "when", 0, a, v))
            if when["op"] == "function" and when["args"]:
                params = m.data.get("functions", {}).get(when["args"][0], {"params": []})["params"]
                if params:
                    text = "(" + ", ".join(p for p, _ in params) + ")"
                    x_, y_ = flow.place(self.r.text_width(text, self.font) + 6)
                    self.text_at(text, x_, y_)
        self.button(f"rule.{rid}.del", "×", right - delete_width, y,
                    lambda: m.remove_rule(rid), BAD, self.panel)
        y = flow.y + self.row
        for section, title, table, word in (("if", "УСЛОВИЯ · ВСЕ ДОЛЖНЫ ВЫПОЛНИТЬСЯ", CONDITIONS, "условие"),
                                            ("do", "ДЕЙСТВИЯ · ВЫПОЛНЯЮТСЯ ПО ПОРЯДКУ", ACTIONS, "действие"),
                                            ("else", "ИНАЧЕ · ЕСЛИ УСЛОВИЯ НЕ ВЫПОЛНЕНЫ", ACTIONS, "иначе")):
            self.r.box(x + 8, y, max(right - x - 16, 0), self.bh, (42, 47, 64))
            self.text_at(self.fit(title, right - x - 24, self.font - 2), x + 14, y, (190, 198, 218))
            y += self.row
            for index, item in enumerate(rule.get(section, [])):
                y = self.draw_item(rule, section, index, item, x, y)
            flow = Flow(x + (64 if self.touch else 74), y, right, self.row)
            self.put(flow, f"rule.{rid}.add_{section}", "+ " + word,
                     lambda t=table, s=section, w=word: self.open_picker(
                         w, t, lambda op: m.add_item(rid, s, op)), CARD, self.panel)
            if section == "else":
                self.put(flow, f"rule.{rid}.add_sub", "+ вложенное", lambda: m.add_rule(rid), CARD, self.panel)
            y = flow.y + self.row
        errors = [e.message for e in m.errors if e.rule_id == rid]
        if self.game and rid in self.game.runtime_errors:
            errors.append(self.game.runtime_errors[rid])
        for text in errors:
            self.r.text(self.fit(text, right - x - 8, self.font), x + 8, y + 2, self.font, (255, 120, 120))
            y += 22
        for sub in rule.get("sub", []):
            y = self.draw_rule(sub, depth + 1, y)
        return y + 8

    def draw_palette(self, rect):
        rid = self.active_rule_id()
        self.r.clip(self.to_pixels(rect))
        header_h = self.row + 12
        self.r.box(rect[0], rect[1], rect[2], header_h, (27, 34, 49))
        heading = "ПАЛИТРА" + (f" · {rid}" if rid else "")
        self.r.text(self.fit(heading, rect[2] - 16, self.font), rect[0] + 8, rect[1] + 3,
                    self.font, (190, 205, 232))
        body = (rect[0], rect[1] + header_h, rect[2], rect[3] - header_h)
        y = body[1] + 4 - self.palette_scroll
        start = y
        if not rid:
            self.text_at("Сначала создайте правило", rect[0] + 8, y)
            y += self.row
        else:
            for section, title, table, color in (
                    ("if", "УСЛОВИЯ", CONDITIONS, (62, 66, 92)),
                    ("do", "ДЕЙСТВИЯ", ACTIONS, (48, 76, 112))):
                self.r.box(rect[0] + 5, y, rect[2] - 10, self.bh, (42, 47, 64))
                self.text_at(title, rect[0] + 10, y, (190, 198, 218))
                y += self.row
                for op, spec in table.items():
                    label = self.fit(spec.label, rect[2] - 24, self.font)
                    key = f"palette.{section}.{op}"

                    def insert(operation=op, target=rid, target_section=section):
                        self.model.insert_item(target, target_section, operation)

                    self.button(key, label, rect[0] + 8, y, insert, color, rect)
                    y += self.row
        content = y - start + 8
        self.region(body, "palette_scroll", content)
        self.r.clip()

    def draw_panel(self):
        self.r.clip(self.to_pixels(self.panel))
        header_h = self.row + 12
        self.r.box(self.panel[0], self.panel[1], self.panel[2], header_h, (27, 34, 49))
        heading = self.fit("ЛОГИКА  /  СОБЫТИЯ · СВЕРХУ ВНИЗ", self.panel[2] - 16, self.font)
        self.r.text(heading, self.panel[0] + 8, self.panel[1] + 3, self.font, (190, 205, 232))
        caption = self.fit(self.focus_caption(), self.panel[2] - 16, self.font - 2)
        self.r.text(caption, self.panel[0] + 8, self.panel[1] + self.bh * 0.85, self.font - 2, DIM)
        start = self.panel[1] + header_h + 4 - self.scroll
        y = start
        for rule in self.model.data["rules"]:
            y = self.draw_rule(rule, 0, y)
        if not self.model.data["rules"]:
            self.text_at("Правил пока нет: «+ Правило»", self.panel[0] + 8, y)
        self.content_height = y - start + 40
        self.region((self.panel[0], self.panel[1] + header_h, self.panel[2], self.panel[3] - header_h),
                    "scroll", self.content_height)
        self.r.clip()

    # --- остальной интерфейс ---------------------------------------------
    def toolbar(self):
        """Рисует панель инструментов и возвращает её высоту: кнопки переносятся по ширине."""
        m, touch = self.model, self.touch
        step = self.bh + 6
        flow = Flow(6, 6 if touch else 8, self.W - 6, step)
        items = (("menu", "Меню", self.app.leave_to_menu, CHIP),
                 ("play", "Стоп" if self.game else "Играть" if touch else "Играть (F5)", self.toggle_play,
                  BAD if self.game else GOOD),
                 ("save", "Сохранить", self.save, CHIP),
                 ("undo", "Отмена" if touch else "Отменить", lambda: self.history(m.undo), CHIP),
                 ("redo", "Повтор" if touch else "Повторить", lambda: self.history(m.redo), CHIP),
                 ("rule", "+ Правило", self.add_rule, ACCENT),
                 ("scene", "Сцена: " + self.scene, self.next_scene, CHIP))
        fields = (("type", "+ объект", m.add_type), ("var", "+ переменная", m.add_variable),
                  ("function", "+ функция", m.add_function), ("newscene", "+ сцена", self.add_scene))
        if touch:
            # Одна строка вместо двух: всё «добавить» собрано в один список, сцене больше места
            items = items[:-2] + (items[-1], ("add", "+ Добавить", self.add_menu, ACCENT))
            fields = ()
        widths = [self.button_width(label) for _, label, _, _ in items] + [
            self.button_width(label) for _, label, _ in fields]
        places = [flow.place(width) for width in widths]
        height = flow.y + self.bh + (6 if touch else 8)
        self.r.box(0, 0, self.W, height, CARD)
        for (x, y), (key, label, fn, color) in zip(places, items):
            self.button("tool." + key, label, x, y, fn, color)
        for (x, y), (key, label, apply) in zip(places[len(items):], fields):
            self.field("tool." + key, "", x, y, apply, label=label)
        return height

    def add_menu(self):
        m = self.model
        inputs = {"type": ("Объект", m.add_type), "var": ("Переменную (имя=значение)", m.add_variable),
                  "function": ("Функцию: имя(параметры)", m.add_function),
                  "newscene": ("Сцену", self.add_scene)}

        def choose(key):
            if key == "rule":
                self.add_rule()
            else:
                self.edit_text("tool." + key, "", inputs[key][1])
        self.picker = ("Добавить", [("rule", "Правило")] + [(k, v[0]) for k, v in inputs.items()], choose)
        self.picker_target = None
        self.picker_scroll = 0

    def next_scene(self):
        if self.game:
            return
        names = self.model.scenes()
        self.scene = names[(names.index(self.scene) + 1) % len(names)]
        self.selected = None

    def add_scene(self, name):
        self.model.add_scene(name)
        self.scene, self.selected = name.strip(), None

    def add_rule(self):
        self.model.add_rule()
        self.tab = "rules"

    def choose_type(self, name):
        self.brush = None if self.brush == name else name
        self.selected_type, self.selected = name, None

    def draw_inspector(self):
        m, data, side = self.model, self.model.data, self.side
        self.r.clip(self.to_pixels(side))
        x0, right = side[0] + 8, side[0] + side[2] - 6
        header_h = self.row + 12
        self.r.box(side[0], side[1], side[2], header_h, (27, 34, 49))
        heading = self.fit("ИНСПЕКТОР  /  ОБЪЕКТЫ", side[2] - 16, self.font)
        self.r.text(heading, x0, side[1] + 3, self.font, (190, 205, 232))
        if self.selected is not None and self.selected < len(data["instances"]):
            instance = data["instances"][self.selected]
            context = f"Экземпляр #{self.selected + 1} · {instance['type']} · {self.scene}"
        elif self.brush:
            context = f"Кисть «{self.brush}» · нажмите на сцену, чтобы разместить"
        elif self.selected_type:
            context = f"Тип объекта «{self.selected_type}» · свойства типа"
        else:
            context = "Выберите экземпляр на сцене или тип объекта"
        self.r.text(self.fit(context, side[2] - 16, self.font - 2), x0, side[1] + self.bh * 0.85,
                    self.font - 2, DIM)
        start = side[1] + header_h + 4 - self.side_scroll
        flow = Flow(x0, start, right, self.row)
        for name in data["types"]:
            self.put(flow, f"type.{name}", name, lambda n=name: self.choose_type(n),
                     ACCENT if self.brush == name else GOOD if self.selected_type == name else CHIP, side)
            self.put(flow, f"type.{name}.copy", "Копия",
                     lambda n=name: self.duplicate_type(n), CHIP, side)
            self.put(flow, f"type.{name}.del", "×", lambda n=name: self.delete_type(n), BAD, side)
        if not data["types"]:
            self.text_at("Добавьте объект кнопкой «+ объект»", x0, flow.y)
        flow.newline()
        scene_instances = [
            index for index, item in enumerate(data["instances"])
            if item.get("scene", "main") == self.scene
        ]
        if scene_instances:
            flow.newline()
            self.text_at("ЭКЗЕМПЛЯРЫ СЦЕНЫ", x0, flow.y)
            flow.newline()
            for index in scene_instances:
                item = data["instances"][index]
                label = f"{index + 1}. {item['type']}"
                self.put(flow, f"insp.instance.{index}", label,
                         lambda n=index: self.select_instance(n),
                         ACCENT if self.selected == index else CARD, side)
                self.put(flow, f"insp.instance.{index}.del", "×",
                         lambda n=index: self.delete_instance_at(n), BAD, side)
        if self.selected is not None and self.selected < len(data["instances"]):
            instance = data["instances"][self.selected]
            spec = data["types"][instance["type"]]
            self.put(flow, "insp.instance.copy", "Дублировать экземпляр",
                     self.duplicate_selected, CHIP, side)
            self.put(flow, "insp.instance.delete", "Удалить экземпляр",
                     self.delete_selected, BAD, side)
            self.put(flow, "insp.instance.back", "На задний план",
                     lambda: self.move_selected_layer(-1), CHIP, side)
            self.put(flow, "insp.instance.front", "На передний план",
                     lambda: self.move_selected_layer(1), CHIP, side)
            self.put(flow, "insp.instance.scene",
                     "Сцена: " + instance.get("scene", "main"),
                     self.cycle_instance_scene, CHIP, side)
            flow.newline()
            for key in ("x", "y", "w", "h", "angle"):
                value = instance.get(key, spec.get(key, 0 if key in ("x", "y", "angle") else 32))
                width = self.button_width(self.field_label(f"insp.instance.{key}", value))
                x, y = flow.place(width + 18)
                self.text_at(key, x, y)
                self.field(f"insp.instance.{key}", value, x + 16, y,
                           lambda v, k=key: m.set_instance(self.selected, k, v), side)
            flow.newline()
        t = self.selected_type
        if t in data["types"]:
            spec = data["types"][t]
            for key in ("w", "h"):
                width = self.button_width(self.field_label(f"insp.{key}", spec[key]))
                x, y = flow.place(width + 18)
                self.text_at(key, x, y)
                self.field(f"insp.{key}", spec[key], x + 16, y,
                           lambda v, k=key: m.set_type(t, k, min(max(float(v), 1.0), 10000.0)), side)
            next_color = PALETTE[(PALETTE.index(spec["color"]) + 1) % len(PALETTE)
                                 if spec["color"] in PALETTE else 0]
            self.put(flow, "insp.color", "цвет", lambda: m.set_type(t, "color", next_color),
                     tuple(spec["color"]), side)
            shape = SHAPES[(SHAPES.index(spec["shape"]) + 1) % len(SHAPES)]
            self.put(flow, "insp.shape", spec["shape"], lambda: m.set_type(t, "shape", shape), CHIP, side)
            flow.newline()
            for name, (label, _, _) in BEHAVIORS.items():
                self.put(flow, f"insp.beh.{name}", label, lambda n=name: m.toggle_behavior(t, n),
                         GOOD if name in spec["behaviors"] else CHIP, side)
            self.put(flow, "insp.fixed", "На экране (интерфейс)",
                     lambda: m.set_type(t, "fixed", not spec.get("fixed")),
                     GOOD if spec.get("fixed") else CHIP, side)
            self.put(flow, "insp.type.delete", "Удалить тип",
                     lambda: self.delete_type(t), BAD, side)
            flow.newline()
            for name, props in spec["behaviors"].items():
                for prop, default in BEHAVIORS[name][1].items():
                    key, value = f"insp.prop.{name}.{prop}", props.get(prop, default)
                    label = PROP_LABELS.get(prop, prop)
                    width = self.r.text_width(label, self.font) + 6
                    x, y = flow.place(width + self.button_width(self.field_label(key, value)))
                    self.text_at(label, x, y)
                    self.field(key, value, x + width, y,
                               lambda v, n=name, p=prop: m.set_behavior_prop(t, n, p, v), side)
            if spec["shape"] == "text":
                label = self.field_label("insp.text", spec.get("text", "") or "текст…")
                x, y = flow.place(self.button_width(label))
                self.field("insp.text", spec.get("text", ""), x, y,
                           lambda v: m.set_type(t, "text", v), side, label)
            flow.newline()
            label = "переменные объекта:"
            x, y = flow.place(self.r.text_width(label, self.font) + 6)
            self.text_at(label, x, y)
            for var, value in spec["vars"].items():
                key = f"insp.var.{var}"
                width = self.button_width(self.field_label(key, value))
                x, y = flow.place(width)
                self.field(key, value, x, y,
                           lambda v, n=var: m.set_type_var(t, n, v), side)
                self.put(flow, key + ".del", "×",
                         lambda n=var: m.delete_type_var(t, n), BAD, side)
            x, y = flow.place(self.button_width(self.field_label("insp.newvar", "+")))
            self.field("insp.newvar", "", x, y, lambda v: m.add_type_var(t, v), side,
                       None if self.input_state and self.input_state[0] == "insp.newvar" else "+")
            flow.newline()
        if data.get("functions"):
            flow.newline()
            self.text_at("ФУНКЦИИ", x0, flow.y)
            flow.newline()
            for name in data["functions"]:
                self.put(flow, f"insp.function.{name}", name, lambda: None, CARD, side)
                self.put(flow, f"insp.function.{name}.del", "×",
                         lambda n=name: self.delete_function(n), BAD, side)
        flow.newline()
        self.text_at("ГЛОБАЛЬНЫЕ ПЕРЕМЕННЫЕ", x0, flow.y)
        flow.newline()
        for name, value in data["variables"].items():
            key = f"insp.global.{name}"
            width = self.button_width(self.field_label(key, value))
            x, y = flow.place(width)
            self.field(key, value, x, y,
                       lambda v, n=name: m.set_variable(n, v), side)
            self.put(flow, key + ".del", "×",
                     lambda n=name: self.safely(m.delete_variable, n), BAD, side)
        x, y = flow.place(self.button_width("+ переменная"))
        self.button("insp.global.add", "+ переменная", x, y,
                    lambda: self.edit_text("tool.var", "", m.add_variable), CHIP, side)
        if not self.game:
            x, y = flow.place(self.r.text_width("мир сцены", self.font) + 6)
            self.text_at("мир сцены", x, y)
            for axis, key in enumerate(("insp.world.w", "insp.world.h")):
                value = m.world(self.scene)[axis]
                x, y = flow.place(self.button_width(self.field_label(key, value)))
                self.field(key, value, x, y, lambda v, a=axis: m.set_world(self.scene, a, v), side)
            flow.newline()
        if not self.game and self.scene != "main":
            self.put(flow, "insp.scene.delete", "Удалить текущую сцену",
                     self.delete_scene, BAD, side)
        self.side_height = flow.y + 30 - start
        self.region((side[0], side[1] + header_h, side[2], side[3] - header_h), "side_scroll", self.side_height)
        self.r.clip()

    def draw(self):
        self.layout()
        if self.scene not in self.model.scenes():
            self.scene = "main"  # отмена могла убрать текущую сцену
        if self.game and self.touch:
            self.draw_playing()
            return
        self.begin_ui()
        top = self.toolbar()
        W, H = self.W, self.H
        if not self.touch:
            left = round(W * 0.5625)
            scene_h = min(left * 9 / 16, (H - top) * 0.62)
            self.scene_area = (0, top, left, scene_h)
            self.side = (0, top + scene_h + 5, left, H - top - scene_h - 5)
            self.panel = (left + 4, top, W - left - 4, H - top)
            self.draw_panel()
            palette_width = min(250, max(190, left * 0.36))
            palette_rect = (0, top + scene_h + 5, palette_width, H - top - scene_h - 5)
            self.draw_palette(palette_rect)
            self.side = (palette_width + 4, palette_rect[1], left - palette_width - 4, palette_rect[3])
            self.draw_inspector()
        else:
            pw, ph = self.view_size()
            if W >= H:
                # Сцена занимает столько ширины, сколько позволяет высота, но панели остаётся место
                left = min(max((H - top) * pw / ph, W * 0.45), W - 330)
                self.scene_area = (0, top, left, H - top)
                px, py, width = left + 4, top, W - left - 4
            else:
                scene_h = min(W * ph / pw, (H - top) * 0.45)
                self.scene_area = (0, top, W, scene_h)
                px, py, width = 0, top + scene_h + 4, W
            x = px + 6
            for tab, label in (("rules", "Правила"), ("object", "Объекты"), ("blocks", "Блоки")):
                x += self.button("tab." + tab, label, x, py + 4, lambda t=tab: setattr(self, "tab", t),
                                 ACCENT if self.tab == tab else CHIP)
            rest = (px, py + self.row + 4, width, H - py - self.row - 4)
            if self.tab == "rules":
                self.panel = rest
                self.draw_panel()
            elif self.tab == "blocks":
                self.draw_palette(rest)
            else:
                self.side = rest
                self.draw_inspector()
        rect = self.to_pixels(self.scene_rect())
        if self.game:
            self.game.draw(self.r, rect)
        else:
            self.draw_edit_scene(rect)
        self.ui_view()
        self.draw_overlay()
        self.draw_picker()
        self.draw_input_bar()
        self.r.flush()

    def draw_playing(self):
        """На телефоне игра занимает весь экран: редактор в это время не нужен."""
        self.areas, self.regions = {}, []
        self.controls.draw(self, self.game)
        self.ui_view()
        self.button("tool.play", "Стоп", self.W - self.button_width("Стоп") - 8, 8, self.toggle_play, BAD)
        self.r.flush()

    def draw_overlay(self):
        x, y, w, h = self.scene_area
        if not self.game:
            controls = (("scene.zoom_out", "−", lambda: self.set_zoom(1 / 1.25)),
                        ("scene.zoom_in", "+", lambda: self.set_zoom(1.25)),
                        ("scene.zoom_reset", "1:1", self.reset_view))
            right = x + w - 6
            for key, label, action in controls:
                width = self.button_width(label)
                right -= width
                self.button(key, label, right, y + 6, action, CHIP)
                right -= 4
            self.r.text(f"{self.zoom:.2f}×", x + 8, y + 8, self.font, (255, 225, 130))
        if self.selected is not None and self.touch and not self.game:
            self.button("scene.delete", "Удалить", x + 6, y + h - self.bh - 6, self.delete_selected, BAD)
        if self.block_drop_target:
            _, _, _, key = self.block_drop_target
            target = self.areas.get(key)
            if target:
                rx, ry, rw, rh = target[0]
                marker_y = ry + rh - 2 if ".add_" in key else ry - 2
                self.r.box(rx, marker_y, rw, 4, (255, 220, 82))
        if self.block_drag and self.last_pos:
            kind, rid, section, source = self.block_drag
            table = CONDITIONS if section == "if" else ACTIONS
            spec = table.get(source)
            label = spec.label if spec else source
            if not isinstance(label, str):
                label = str(source if label is None else label)
            px, py = self.last_pos[0] + 14, self.last_pos[1] + 14
            width = min(max(self.r.text_width(label, self.font) + 24, 100), max(self.W - 12, 100))
            px = min(px, self.W - width - 6)
            py = min(py, self.H - self.bh - 6)
            self.r.box(px, py, width, self.bh + 6, (55, 105, 165, 225))
            self.r.box(px, py, 4, self.bh + 6, (255, 220, 82))
            self.r.text(self.fit(label, width - 18, self.font), px + 10,
                        py + (self.bh + 6 - self.font * 0.68) / 2, self.font, (255, 255, 255))
        if self.message:
            text = self.fit(self.message, w - 12, self.font)
            self.r.box(x, y, self.r.text_width(text, self.font) + 12, 24, (0, 0, 0, 190))
            self.r.text(text, x + 6, y + 5, self.font, (255, 170, 90))

    def draw_edit_scene(self, rect):
        data = self.model.data
        world = self.model.world(self.scene)
        visible = self.view_size()
        self.clamp_camera()
        self.r.view(rect, visible, origin=self.camera)
        # Индексы совпадают с data["instances"]: чужие сцены заменены на None
        everything = [Instance(d["type"], data["types"][d["type"]], d["x"], d["y"], d.get("w"), d.get("h"), d.get("angle"))
                      if d.get("scene", "main") == self.scene else None for d in data["instances"]]
        items = [i for i in everything if i]
        for item in items:
            if item.shape == "text" and not item.text:
                item.text = item.type
        self.vector_scene.draw(
            self.r, data, items, self.base_dir, camera=self.camera, size=world,
            background_origin=self.camera, legacy_camera=(0, 0),
            legacy_view_origin=self.camera,
        )
        if self.selected is not None and self.selected < len(everything) and everything[self.selected]:
            i = everything[self.selected]
            scale = visible[0] / rect[2]
            pad, edge = 5 * scale, 3 * scale
            left, top = i.x - i.w / 2 - pad, i.y - i.h / 2 - pad
            width, height = i.w + 2 * pad, i.h + 2 * pad
            self.r.box(i.x, i.y, i.w, i.h, (255, 220, 90, 34))
            self.r.box(left, top, width, edge, (8, 12, 20))
            self.r.box(left, top + height - edge, width, edge, (8, 12, 20))
            self.r.box(left, top, edge, height, (8, 12, 20))
            self.r.box(left + width - edge, top, edge, height, (8, 12, 20))
            bright = (255, 224, 82)
            thickness, handle = 2 * scale, 10 * scale
            angle = math.radians(i.angle)
            cosine, sine = math.cos(angle), math.sin(angle)
            for sx in (-1, 1):
                for sy in (-1, 1):
                    hx = i.x + sx * i.w / 2 * cosine - sy * i.h / 2 * sine
                    hy = i.y + sx * i.w / 2 * sine + sy * i.h / 2 * cosine
                    self.r.box(hx - handle / 2, hy - handle / 2, handle, handle, bright)
                    self.r.box(hx - handle / 2 + thickness, hy - handle / 2 + thickness,
                               handle - 2 * thickness, handle - 2 * thickness, (35, 38, 48))
            rotate_offset = i.h / 2 + 24 * scale
            rotate_x = i.x + rotate_offset * sine
            rotate_y = i.y - rotate_offset * cosine
            self.r.box(rotate_x - handle / 2, rotate_y - handle / 2, handle, handle, (255, 175, 80))

    def draw_picker(self):
        if not self.picker:
            return
        title, items, choose = self.picker
        self.areas, self.regions = {}, []  # модальность: под списком ничего не нажимается
        self.r.box(0, 0, self.W, self.H, (0, 0, 0, 170))
        width = min(800, self.W - 12)
        columns = 2 if width >= 520 else 1
        row = self.bh + 8
        content = -(-len(items) // columns) * row
        head = self.row + 12
        height = min(content + head + 8, self.H - 12)
        left, top = (self.W - width) / 2, (self.H - height) / 2
        self.r.box(left, top, width, height, CARD)
        self.r.text(title, left + 12, top + 16, 26)
        self.button("pick.close", "Закрыть", left + width - self.button_width("Закрыть") - 6, top + 6,
                    lambda: (setattr(self, "picker", None), setattr(self, "picker_target", None)), BAD)
        area = (left, top + head, width, height - head - 4)
        self.region(area, "picker_scroll", content)
        self.r.clip(self.to_pixels(area))
        for index, (op, label) in enumerate(items):
            def pick(o=op):
                self.picker = None
                self.picker_target = None
                self.safely(choose, o)
            y = area[1] + (index // columns) * row - self.picker_scroll
            if area[1] - row < y < area[1] + area[3]:
                self.button(f"pick.{op}", label, left + 12 + (index % columns) * width / columns, y, pick, clip=area)
        self.r.clip()

    def draw_input_bar(self):
        """Строка ввода сверху: экранная клавиатура закрывает нижнюю половину вместе с полем."""
        if not self.touch or not self.input_state:
            return
        key, text, apply = self.input_state

        def set_text(value):
            self.input_state = (key, value, apply)

        def close():
            self.input_state = None
            self.keyboard(False)
        self.r.box(0, 0, self.W, self.row * 2 + 8, (8, 9, 14))
        shown = text + "|"
        while self.r.text_width(shown, 24) > self.W - 24 and len(shown) > 1:
            shown = shown[1:]
        self.r.text(shown, 12, 4 + (self.bh - 16) / 2, 24)
        hint = HINTS.get(key)
        if hint and not text:
            self.r.text(hint, 28, 4 + (self.bh - 15) / 2, 22, DIM)
        flow = Flow(8, self.row + 4, self.W - 8, self.row)
        self.put(flow, "input.erase", "Стереть", lambda: set_text(text[:-1]))
        self.put(flow, "input.clear", "Очистить", lambda: set_text(""))
        self.put(flow, "input.cancel", "Отмена", close, BAD)
        self.put(flow, "input.ok", "Готово", self.commit, GOOD)

"""Все изменения проекта идут отсюда: один путь для undo, перекомпиляции и тестов."""
import copy

from .compiler import compile_rules, group_names, scene_names
from .project import ProjectError, check_name
from .registry import ACTIONS, BEHAVIORS, CONDITIONS, TRIGGERS


class EditorModel:
    def __init__(self, data):
        self.data = data
        self.undo_stack, self.redo_stack = [], []
        self.listeners = []
        self.errors = compile_rules(data)[1]

    def _changed(self):
        self.errors = compile_rules(self.data)[1]
        for listener in self.listeners:
            listener(self.data)

    def _snapshot(self):
        # Снимок целиком вместо обратных команд: проект мал, а ошибиться негде
        self.undo_stack = self.undo_stack[-99:] + [copy.deepcopy(self.data)]
        self.redo_stack.clear()

    def _swap(self, source, target):
        if source:
            target.append(self.data)
            self.data = source.pop()
            self._changed()

    def undo(self):
        self._swap(self.undo_stack, self.redo_stack)

    def redo(self):
        self._swap(self.redo_stack, self.undo_stack)

    def add_type(self, name):
        check_name(name)
        if name in self.data["types"] or name in self.data["variables"] or name in self.data.get("functions", {}):
            raise ProjectError(f"имя «{name}» занято")
        self._snapshot()
        self.data["types"][name] = {"w": 32, "h": 32, "color": [90, 170, 255], "shape": "rect",
                                    "behaviors": {}, "vars": {}}
        self._changed()

    def set_type(self, name, key, value):
        self._snapshot()
        self.data["types"][name][key] = value
        self._changed()

    def delete_type(self, name):
        if name not in self.data["types"]:
            raise ProjectError(f"нет объекта «{name}»")
        self._snapshot()
        del self.data["types"][name]
        self.data["instances"] = [item for item in self.data["instances"] if item["type"] != name]
        self._changed()

    def duplicate_type(self, name):
        if name not in self.data["types"]:
            raise ProjectError(f"нет объекта «{name}»")
        base = f"{name}_copy"
        target, suffix = base, 2
        while (target in self.data["types"] or target in self.data["variables"]
               or target in self.data.get("functions", {})):
            target, suffix = f"{base}{suffix}", suffix + 1
        check_name(target)
        self._snapshot()
        self.data["types"][target] = copy.deepcopy(self.data["types"][name])
        self._changed()
        return target

    def set_type_var(self, type_name, name, value):
        if name not in self.data["types"][type_name]["vars"]:
            raise ProjectError(f"нет переменной объекта «{name}»")
        self._snapshot()
        self.data["types"][type_name]["vars"][name] = self._value(value)
        self._changed()

    def delete_type_var(self, type_name, name):
        if name not in self.data["types"][type_name]["vars"]:
            raise ProjectError(f"нет переменной объекта «{name}»")
        self._snapshot()
        del self.data["types"][type_name]["vars"][name]
        self._changed()

    def toggle_behavior(self, name, behavior):
        if behavior not in BEHAVIORS:
            raise ProjectError(f"нет поведения «{behavior}»")
        self._snapshot()
        behaviors = self.data["types"][name]["behaviors"]
        if behaviors.pop(behavior, None) is None:
            behaviors[behavior] = {}
        self._changed()

    @staticmethod
    def _value(raw):
        raw = str(raw).strip()
        try:
            return float(raw or 0)
        except ValueError:
            return raw.strip("\"'")

    def _add_named(self, table, text):
        name, _, raw = text.partition("=")
        name, raw = check_name(name.strip()), raw.strip()
        target = table()
        if name in target or (target is self.data["variables"] and
                             (name in self.data["types"] or name in self.data.get("functions", {}))):
            raise ProjectError(f"имя «{name}» уже занято")
        self._snapshot()
        target[name] = self._value(raw)
        self._changed()

    def add_variable(self, text):
        self._add_named(lambda: self.data["variables"], text)

    def set_variable(self, name, value):
        if name not in self.data["variables"]:
            raise ProjectError(f"нет переменной «{name}»")
        self._snapshot()
        self.data["variables"][name] = self._value(value)
        self._changed()

    def delete_variable(self, name):
        if name not in self.data["variables"]:
            raise ProjectError(f"нет переменной «{name}»")
        self._snapshot()
        del self.data["variables"][name]
        self._changed()

    def add_type_var(self, type_name, text):
        self._add_named(lambda: self.data["types"][type_name]["vars"], text)

    def add_instance(self, type_name, x, y, scene="main"):
        self._snapshot()
        item = {"type": type_name, "x": x, "y": y}
        if scene != "main":
            item["scene"] = scene
        self.data["instances"].append(item)
        self._changed()

    def scenes(self):
        return scene_names(self.data)

    def world(self, scene):
        return self.data.get("scenes", {}).get(scene, {}).get("world", self.data["size"])

    def add_scene(self, name):
        name = check_name(name.strip())
        if name in self.scenes():
            raise ProjectError(f"сцена «{name}» уже есть")
        self._snapshot()
        self.data.setdefault("scenes", {})[name] = {}
        self._changed()

    def delete_scene(self, name):
        if name == "main":
            raise ProjectError("главную сцену удалить нельзя")
        if name not in self.data.get("scenes", {}):
            raise ProjectError(f"нет сцены «{name}»")
        if any(rule.get("scene") == name for rule in self._walk_rules()):
            raise ProjectError(f"сначала переназначьте правила, использующие сцену «{name}»")
        self._snapshot()
        del self.data["scenes"][name]
        self.data["instances"] = [
            item for item in self.data["instances"] if item.get("scene", "main") != name
        ]
        self._changed()

    def _walk_rules(self, rules=None):
        for rule in self.data["rules"] if rules is None else rules:
            yield rule
            yield from self._walk_rules(rule.get("sub", []))

    def set_world(self, scene, axis, value):
        world = list(self.world(scene))
        # Мир не меньше экрана: иначе камере нечего показывать
        world[axis] = int(min(max(float(value), self.data["size"][axis]), 20000))
        self._snapshot()
        self.data.setdefault("scenes", {}).setdefault(scene, {})["world"] = world
        self._changed()

    def set_behavior_prop(self, type_name, behavior, prop, value):
        value = float(value)
        self._snapshot()
        self.data["types"][type_name]["behaviors"][behavior][prop] = value
        self._changed()

    def add_function(self, text):
        """«имя» или «имя(урон, подпись:text)»: тип параметра по умолчанию — число."""
        name, _, rest = text.strip().partition("(")
        name = check_name(name.strip())
        if name in self.data.get("functions", {}) or name in self.data["types"] or name in self.data["variables"]:
            raise ProjectError(f"функция «{name}» уже есть")
        params = []
        for part in rest.rstrip(") ").split(",") if rest.strip(") ") else []:
            param, _, kind = part.partition(":")
            kind = kind.strip() or "number"
            if kind not in ("number", "text", "string"):
                raise ProjectError(f"тип параметра: number или text, а не «{kind}»")
            param = check_name(param.strip())
            if param in [p for p, _ in params]:
                raise ProjectError(f"параметр «{param}» повторяется")
            params.append([param, "number" if kind == "number" else "string"])
        self._snapshot()
        self.data.setdefault("functions", {})[name] = {"params": params}
        self.data["rules"].append({"id": self._next_id(), "when": {"op": "function", "args": [name]},
                                   "if": [], "do": [], "else": [], "sub": []})
        self._changed()

    def params(self, spec, args):
        """Параметры действия; у вызова функции они зависят от выбранной функции."""
        if spec.op not in ("call", "start_task"):
            return spec.params
        target = self.data.get("functions", {}).get(args[0] if args else "", {"params": []})
        return spec.params + tuple((n, t) for n, t in target["params"])

    def call_args(self, name):
        params = self.data.get("functions", {}).get(name, {"params": []})["params"]
        return [name] + ["0" if t == "number" else '""' for _, t in params]

    def move_rule(self, rule_id, step):
        rule, siblings = self.find_rule(rule_id)
        index = siblings.index(rule)
        if 0 <= index + step < len(siblings):
            self._snapshot()
            rule, siblings = self.find_rule(rule_id)
            siblings.insert(index + step, siblings.pop(index))
            self._changed()

    def duplicate_rule(self, rule_id):
        self._snapshot()
        rule, siblings = self.find_rule(rule_id)
        clone = copy.deepcopy(rule)
        number = int(self._next_id()[1:])
        stack = [clone]
        while stack:
            item = stack.pop(0)
            item["id"], number = f"r{number}", number + 1
            stack += item.get("sub", [])
        siblings.insert(siblings.index(rule) + 1, clone)
        self._changed()

    def set_rule_key(self, rule_id, key, value):
        """group или scene правила; пустое значение убирает ключ."""
        value = str(value).strip()
        if value and key == "group":
            check_name(value)
        self._snapshot()
        rule = self.find_rule(rule_id)[0]
        if value:
            rule[key] = value
        else:
            rule.pop(key, None)
        self._changed()

    def move_instance(self, index, x, y, record=True):
        if record:
            self._snapshot()
        self.data["instances"][index].update(x=x, y=y)
        self._changed()

    def set_instance(self, index, key, value, record=True):
        if key not in ("x", "y", "w", "h", "angle"):
            raise ProjectError(f"неизвестное свойство экземпляра «{key}»")
        number = float(value)
        if key in ("w", "h"):
            number = min(max(number, 1.0), 10000.0)
        elif key == "angle":
            number %= 360.0
        if record:
            self._snapshot()
        self.data["instances"][index][key] = number
        self._changed()

    def set_instance_scene(self, index, scene):
        if scene not in self.scenes():
            raise ProjectError(f"нет сцены «{scene}»")
        self._snapshot()
        if scene == "main":
            self.data["instances"][index].pop("scene", None)
        else:
            self.data["instances"][index]["scene"] = scene
        self._changed()

    def duplicate_instance(self, index):
        clone = copy.deepcopy(self.data["instances"][index])
        clone["x"] = float(clone["x"]) + 16
        clone["y"] = float(clone["y"]) + 16
        self._snapshot()
        self.data["instances"].insert(index + 1, clone)
        self._changed()
        return index + 1

    def move_instance_order(self, index, step):
        instances = self.data["instances"]
        if not 0 <= index < len(instances):
            return None
        scene = instances[index].get("scene", "main")
        indices = [i for i, item in enumerate(instances) if item.get("scene", "main") == scene]
        position = indices.index(index) + int(step)
        if not 0 <= position < len(indices):
            return None
        target = indices[position]
        if target == index:
            return index
        self._snapshot()
        instances[index], instances[target] = instances[target], instances[index]
        self._changed()
        return target

    def delete_instance(self, index):
        self._snapshot()
        del self.data["instances"][index]
        self._changed()

    def find_rule(self, rule_id, rules=None):
        rules = self.data["rules"] if rules is None else rules
        for rule in rules:
            if rule["id"] == rule_id:
                return rule, rules
            found = self.find_rule(rule_id, rule.get("sub", []))
            if found:
                return found
        return None

    def _next_id(self):
        def numbers(rules):
            for r in rules:
                if r["id"][1:].isdigit():
                    yield int(r["id"][1:])
                yield from numbers(r.get("sub", []))
        return f"r{max(numbers(self.data['rules']), default=0) + 1}"

    def add_rule(self, parent=None):
        self._snapshot()
        rule = {"id": self._next_id(), "if": [], "do": [], "else": [], "sub": []}
        target = self.data["rules"] if parent is None else self.find_rule(parent)[0]["sub"]
        target.append(rule)
        self._changed()
        return rule["id"]

    def remove_rule(self, rule_id):
        found = self.find_rule(rule_id)
        if not found:
            raise ProjectError(f"нет правила «{rule_id}»")
        self._snapshot()
        rule, siblings = self.find_rule(rule_id)
        siblings.remove(rule)
        self._changed()

    def delete_function(self, name):
        if name not in self.data.get("functions", {}):
            raise ProjectError(f"нет функции «{name}»")
        self._snapshot()
        del self.data["functions"][name]
        def is_handler(rule):
            when = rule.get("when") or {}
            args = when.get("args") or []
            return when.get("op") == "function" and bool(args) and args[0] == name

        self.data["rules"] = [rule for rule in self.data["rules"] if not is_handler(rule)]
        self._changed()

    def defaults(self, spec, values=()):
        """Новое условие сразу валидно, насколько это возможно: меньше красных ошибок."""
        types = list(self.data["types"])
        if spec.requires:
            types = [t for t in types if spec.requires in self.data["types"][t]["behaviors"]] or types
        result = list(values)
        if spec.op == "call" and not result:
            return self.call_args(next(iter(self.data.get("functions", {})), ""))
        if spec.op == "join_tasks" and not result:
            tasks = [n for n, v in self.data["variables"].items() if type(v) in (int, float)]
            return [",".join(tasks[:2])]
        if spec.op == "race_tasks" and not result:
            tasks = [n for n, v in self.data["variables"].items() if type(v) in (int, float)]
            winner = next((n for n in tasks if n not in tasks[:2]), tasks[0] if tasks else "")
            return [",".join(tasks[:2]), winner]
        if spec.op == "start_background" and not result:
            task = next((n for n, v in self.data["variables"].items() if type(v) in (int, float)), "")
            return [task, "sum_squares", "0", "100000"]
        if spec.op == "wait_background" and not result:
            names = list(self.data["variables"])
            return names[:2] if len(names) >= 2 else names * 2
        if spec.op == "start_task" and not result:
            name = next(iter(self.data.get("functions", {})), "")
            variable = next((n for n, v in self.data["variables"].items()
                             if type(v) in (int, float)), "")
            return [name, variable] + self.call_args(name)[1:]
        if spec.op == "wait":
            return ["1"]
        for index, (_, kind) in enumerate(spec.params[len(result):], len(result)):
            if kind == "type":
                unused = [t for t in types if t not in result] or types
                result.append(unused[0] if unused else "")
            else:
                choices = self.choices(kind, result)
                if choices:
                    result.append(choices[0])
                else:
                    result.append({"number": "0", "seconds": "1", "string": '""', "bool": "True",
                                   "signal": "event", "ivalue": "0", "gvalue": "0"}.get(kind, ""))
        return result

    def choices(self, kind, args):
        """Значения, которые редактор листает по клику вместо набора с клавиатуры."""
        if kind == "type":
            return list(self.data["types"])
        if kind == "var":
            return list(self.data["variables"])
        if kind == "key":
            return ["jump", "left", "right", "up", "down"]
        if kind == "effect":
            return ["grayscale", "crt", "none"]
        if kind == "func":
            return list(self.data.get("functions", {}))
        if kind == "background":
            from .registry import BACKGROUND_FUNCTIONS
            return list(BACKGROUND_FUNCTIONS)
        if kind == "scene":
            return self.scenes()
        if kind == "group":
            return group_names(self.data)
        if kind == "ivar" and args:
            return list(self.data["types"].get(args[0], {}).get("vars", {}))
        return None

    def set_trigger(self, rule_id, op):
        self._snapshot()
        rule = self.find_rule(rule_id)[0]
        if op == "tick":
            rule.pop("when", None)
        else:
            rule["when"] = {"op": op, "args": self.defaults(TRIGGERS[op])}
        self._changed()

    def add_item(self, rule_id, section, op):
        table = CONDITIONS if section == "if" else ACTIONS
        self._snapshot()
        items = self.find_rule(rule_id)[0].setdefault(section, [])
        items.append({"op": op, "args": self.defaults(table[op])})
        self._changed()

    def insert_item(self, rule_id, section, op, index=None):
        table = CONDITIONS if section == "if" else ACTIONS
        if op not in table:
            raise ProjectError(f"неизвестный блок «{op}»")
        items = self.find_rule(rule_id)[0].setdefault(section, [])
        target = len(items) if index is None else min(max(int(index), 0), len(items))
        self._snapshot()
        items.insert(target, {"op": op, "args": self.defaults(table[op])})
        self._changed()

    def set_arg(self, rule_id, section, index, arg, value):
        self._snapshot()
        rule = self.find_rule(rule_id)[0]
        item = rule["when"] if section == "when" else rule[section][index]
        item["args"][arg] = value
        if item.get("op") == "call" and arg == 0:
            item["args"] = self.call_args(value)  # у другой функции другие параметры
        if item.get("op") == "start_task" and arg == 0:
            item["args"] = item["args"][:2] + self.call_args(value)[1:]
        self._changed()

    def move_item(self, rule_id, section, index, step):
        self.move_item_to(rule_id, section, index, index + step)

    def move_item_to(self, rule_id, section, index, target):
        items = self.find_rule(rule_id)[0].get(section, [])
        if not 0 <= index < len(items) or not 0 <= target <= len(items):
            return
        final_index = min(target, len(items) - 1)
        if index == final_index:
            return
        self._snapshot()
        items.insert(final_index, items.pop(index))
        self._changed()

    def duplicate_item(self, rule_id, section, index):
        self._snapshot()
        items = self.find_rule(rule_id)[0].setdefault(section, [])
        items.insert(index + 1, copy.deepcopy(items[index]))
        self._changed()

    def toggle_not(self, rule_id, index):
        self._snapshot()
        item = self.find_rule(rule_id)[0]["if"][index]
        item["not"] = not item.get("not")
        self._changed()

    def remove_item(self, rule_id, section, index):
        self._snapshot()
        del self.find_rule(rule_id)[0][section][index]
        self._changed()

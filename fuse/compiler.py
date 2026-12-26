"""Дерево правил -> функции Python.

Компиляция вместо интерпретации: типы проверяются до запуска, а в горячем
цикле не остаётся разбора JSON. Сгенерированный код доступен для просмотра.
"""
from .expr import ExprError, compile_expr, type_of
from .gfx_names import EFFECT_NAMES
from .registry import ACTIONS, BACKGROUND_FUNCTIONS, CONDITIONS, FUNCTIONS, TRIGGERS


class RuleError(Exception):
    def __init__(self, rule_id, where, message):
        super().__init__(f"{rule_id} [{where}]: {message}")
        self.rule_id, self.where, self.message = rule_id, where, message


def scene_names(project):
    return ["main"] + [n for n in project.get("scenes", {}) if n != "main"]


def group_names(project):
    return list(dict.fromkeys(r["group"] for r in project["rules"] if r.get("group")))


class CompiledRule:
    def __init__(self, rule_id, trigger, arg, fn, source):
        self.id, self.trigger, self.arg, self.fn, self.source = rule_id, trigger, arg, fn, source
        self.group = self.scene = None


class _RuleCompiler:
    def __init__(self, project, params=None):
        self.project, self.lines, self.serial = project, [], 0
        self.params = params or {}  # параметры функции: имя -> тип

    def expr(self, value, sel, self_type, expect):
        return compile_expr(value, self.project, sel, self_type, expect, self.params)[0]

    def emit(self, depth, text):
        self.lines.append("    " * depth + text)

    def name(self, prefix):
        self.serial += 1
        return f"{prefix}{self.serial}"

    def type_name(self, value, spec):
        if value not in self.project["types"]:
            raise ExprError(f"нет объекта «{value}»")
        if spec.requires and spec.requires not in self.project["types"][value].get("behaviors", {}):
            raise ExprError(f"«{spec.label}»: объекту «{value}» нужно поведение {spec.requires}")
        return value

    def arguments(self, spec, values, sel, self_type):
        if len(values) != len(spec.params):
            raise ExprError(f"«{spec.label}»: нужно параметров {len(spec.params)}")
        codes, ivar_type, gvar_type = [], None, None
        for (_, kind), value in zip(spec.params, values):
            if kind in ("number", "string", "bool", "ivalue", "gvalue"):
                expect = {"ivalue": ivar_type, "gvalue": gvar_type}.get(kind, kind)
                codes.append(self.expr(value, sel, self_type, expect))
                continue
            if kind == "type":
                self.type_name(value, spec)
            elif kind == "background":
                if value not in BACKGROUND_FUNCTIONS:
                    raise ExprError(f"нет фоновой функции «{value}»")
                codes.append(repr(str(value)))
                continue
            elif kind == "tasks":
                names = [part.strip() for part in str(value).split(",") if part.strip()]
                if len(names) < 2 or len(names) > 32:
                    raise ExprError("нужно указать от 2 до 32 переменных задач через запятую")
                if any(name not in self.project["variables"] or type(self.project["variables"][name]) not in (int, float) for name in names):
                    raise ExprError("каждая задача должна храниться в числовой переменной")
                codes.append("(" + ", ".join(f"rt.vars.get({name!r}, 0)" for name in names) + ")")
                continue
            elif kind == "var":
                if value not in self.project["variables"]:
                    raise ExprError(f"нет переменной «{value}»")
                gvar_type = type_of(self.project["variables"][value])
                if spec.op == "add_global" and gvar_type != "number":
                    raise ExprError("прибавлять можно только к числу")
            elif kind == "ivar":
                variables = self.project["types"][self_type].get("vars", {})
                if value not in variables:
                    raise ExprError(f"у «{self_type}» нет переменной «{value}»")
                ivar_type = type_of(variables[value])
                if spec.op == "add_var" and ivar_type != "number":
                    raise ExprError("прибавлять можно только к числу")
            elif kind == "key" and value not in self.project["input"]:
                raise ExprError(f"нет кнопки «{value}»")
            elif kind == "effect" and value not in EFFECT_NAMES:
                raise ExprError(f"нет эффекта «{value}»")
            elif kind == "scene" and value not in scene_names(self.project):
                raise ExprError(f"нет сцены «{value}»")
            elif kind == "group" and value not in group_names(self.project):
                raise ExprError(f"нет группы «{value}»")
            codes.append(repr(str(value)))
        return codes

    def rule(self, rule, parent_sel, depth):
        rid = rule["id"]
        sel, matched = self.name("s"), self.name("m")
        # Копия на входе: сужение и spawn не должны протекать в соседние правила
        self.emit(depth, f"{sel} = dict({parent_sel})")
        self.emit(depth, f"{matched} = False")
        self.conditions(rule, 0, sel, matched, depth)
        if rule.get("else"):
            self.emit(depth, f"if not {matched}:")
            self.emit(depth + 1, "pass")
            self.actions(rid, "else", list(enumerate(rule["else"])), sel, depth + 1)

    def conditions(self, rule, index, sel, matched, depth):
        rid, conds = rule["id"], rule.get("if", [])
        if index == len(conds):
            self.emit(depth, f"{matched} = True")
            self.emit(depth, f"rt.fired[{rid!r}] = rt.frame")
            def subrules(level):
                for sub in rule.get("sub", []):
                    if sub.get("when"):
                        raise RuleError(sub["id"], "when", "у вложенного правила не может быть триггера")
                    self.rule(sub, sel, level)
            self.actions(rid, "do", list(enumerate(rule.get("do", []))), sel, depth, subrules)
            return
        cond, where = conds[index], f"if.{index}"
        try:
            spec = CONDITIONS.get(cond["op"])
            if not spec:
                raise ExprError(f"неизвестное условие «{cond['op']}»")
            negate = "not " if cond.get("not") else ""
            values = cond.get("args", [])
            next_sel = sel
            if spec.op == "once":
                self.emit(depth, f"if {negate}rt.once({rid + '.' + str(index)!r}):")
            elif spec.kind == "pair":
                a, b = (self.type_name(v, spec) for v in values)
                if a == b:
                    raise ExprError("нужны два разных объекта")
                next_sel = self.name("s")
                if negate:
                    self.emit(depth, f"{next_sel} = rt.pick({sel}, {a!r}, lambda self: "
                                     f"not rt.touching(C[{spec.op!r}], {sel}, self, {b!r}))")
                    self.emit(depth, f"if {next_sel}[{a!r}]:")
                else:
                    self.emit(depth, f"for {next_sel} in rt.pairs(C[{spec.op!r}], {sel}, {a!r}, {b!r}):")
            elif spec.kind == "filter":
                type_name = self.type_name(values[0], spec)
                args = self.arguments(spec, values, sel, type_name)[1:]
                call = f"C[{spec.op!r}](rt, self{''.join(', ' + x for x in args)})"
                next_sel = self.name("s")
                self.emit(depth, f"{next_sel} = rt.pick({sel}, {type_name!r}, lambda self: {negate}{call})")
                self.emit(depth, f"if {next_sel}[{type_name!r}]:")
            else:
                args = self.arguments(spec, values, sel, None)
                self.emit(depth, f"if {negate}C[{spec.op!r}](rt{''.join(', ' + x for x in args)}):")
        except (ExprError, ValueError, KeyError, IndexError) as err:
            raise RuleError(rid, where, str(err)) from None
        # Отметка для живой отладки: видно, на каком именно условии цепочка оборвалась
        self.emit(depth + 1, f"rt.hit[{rid + '.' + str(index)!r}] = rt.frame")
        self.conditions(rule, index + 1, next_sel, matched, depth + 1)

    def actions(self, rid, branch, actions, sel, depth, tail=None):
        for position, (index, act) in enumerate(actions):
            try:
                spec = ACTIONS.get(act["op"])
                if not spec:
                    raise ExprError(f"неизвестное действие «{act['op']}»")
                values = act.get("args", [])
                if spec.op == "wait":
                    seconds = self.arguments(spec, values, sel, None)[0]
                    self.emit(depth, f"yield {seconds}")
                    continue
                if spec.op == "call":
                    self.call(spec, values, sel, depth)
                elif spec.op == "start_task":
                    self.start_task(values, sel, depth)
                elif spec.op == "wait_task":
                    if len(values) != 1 or values[0] not in self.project["variables"]:
                        raise ExprError("нужна переменная с идентификатором задачи")
                    self.emit(depth, f"yield from rt.wait_task(rt.vars[{values[0]!r}])")
                elif spec.op == "join_tasks":
                    tasks = self.arguments(spec, values, sel, None)[0]
                    self.emit(depth, f"yield from rt.join_tasks({tasks})")
                elif spec.op == "race_tasks":
                    if len(values) != 2 or values[1] not in self.project["variables"] or type(self.project["variables"][values[1]]) not in (int, float):
                        raise ExprError("нужна числовая переменная для ID победившей задачи")
                    tasks = self.arguments(spec, values, sel, None)[0]
                    self.emit(depth, f"rt.vars[{values[1]!r}] = yield from rt.race_tasks({tasks})")
                elif spec.op == "start_background":
                    if len(values) != 4 or values[0] not in self.project["variables"] or type(self.project["variables"][values[0]]) not in (int, float):
                        raise ExprError("ID фоновой задачи нужно хранить в числовой переменной")
                    args = self.arguments(spec, values, sel, None)
                    self.emit(depth, f"rt.vars[{values[0]!r}] = rt.start_background({args[1]}, {args[2]}, {args[3]})")
                elif spec.op == "wait_background":
                    if (len(values) != 2 or any(value not in self.project["variables"] for value in values)
                            or type(self.project["variables"][values[0]]) not in (int, float)
                            or type(self.project["variables"][values[1]]) not in (int, float)):
                        raise ExprError("нужны числовые переменные фоновой задачи и результата")
                    self.emit(depth, f"rt.vars[{values[1]!r}] = yield from rt.wait_background(rt.vars[{values[0]!r}])")
                elif spec.kind == "instance":
                    type_name = self.type_name(values[0], spec)
                    args = self.arguments(spec, values, sel, type_name)[1:]
                    self.emit(depth, f"for self in rt.live({sel}, {type_name!r}):")
                    self.emit(depth + 1, f"A[{spec.op!r}](rt, self{''.join(', ' + x for x in args)})")
                else:
                    args = self.arguments(spec, values, sel, None)
                    self.emit(depth, f"A[{spec.op!r}](rt, {sel}{''.join(', ' + x for x in args)})")
            except (ExprError, ValueError, KeyError, IndexError) as err:
                raise RuleError(rid, f"{branch}.{index}", str(err)) from None
        if tail:
            tail(depth)

    def call(self, spec, values, sel, depth):
        name = values[0] if values else ""
        target = self.project.get("functions", {}).get(name)
        if target is None:
            raise ExprError(f"нет функции «{name}»")
        params = target["params"]
        if len(values) != len(params) + 1:
            raise ExprError(f"«{name}»: нужно параметров {len(params)}")
        items = ", ".join(f"{p!r}: {self.expr(v, sel, None, t)}" for (p, t), v in zip(params, values[1:]))
        self.emit(depth, f"yield from rt.call({name!r}, {sel}, {{{items}}})")

    def start_task(self, values, sel, depth):
        name = values[0] if values else ""
        variable = values[1] if len(values) > 1 else ""
        target = self.project.get("functions", {}).get(name)
        if target is None:
            raise ExprError(f"нет функции «{name}»")
        if variable not in self.project["variables"] or type(self.project["variables"][variable]) not in (int, float):
            raise ExprError("идентификатор задачи нужно хранить в числовой переменной")
        params = target["params"]
        if len(values) != len(params) + 2:
            raise ExprError(f"«{name}»: нужно параметров {len(params)}")
        items = ", ".join(f"{p!r}: {self.expr(v, sel, None, t)}"
                          for (p, t), v in zip(params, values[2:]))
        self.emit(depth, f"rt.vars[{variable!r}] = rt.start_task({name!r}, {sel}, {{{items}}})")


def compile_rule(project, rule):
    when = rule.get("when") or {"op": "tick", "args": []}
    spec = TRIGGERS.get(when.get("op"))
    values = when.get("args", [])
    if not spec or len(values) != len(spec.params):
        raise RuleError(rule["id"], "when", "неверный триггер")
    arg = values[0] if values else None
    if spec.op == "pressed" and arg not in project["input"]:
        raise RuleError(rule["id"], "when", f"нет кнопки «{arg}»")
    if spec.op == "every":
        try:
            arg = float(arg)
        except (TypeError, ValueError):
            raise RuleError(rule["id"], "when", "нужно число секунд") from None
    params = {}
    if spec.op == "function":
        if arg not in project.get("functions", {}):
            raise RuleError(rule["id"], "when", f"нет функции «{arg}»")
        params = dict(project["functions"][arg]["params"])
    if spec.op == "tap" and arg not in project["types"]:
        raise RuleError(rule["id"], "when", f"нет объекта «{arg}»")
    if rule.get("scene") and rule["scene"] not in scene_names(project):
        raise RuleError(rule["id"], "when", f"нет сцены «{rule['scene']}»")
    compiler = _RuleCompiler(project, params)
    compiler.emit(0, "def run(rt, incoming, args=None):")
    compiler.emit(1, "if False: yield 0")
    compiler.rule(rule, "incoming", 1)
    source = "\n".join(compiler.lines)
    scope = {
        "__builtins__": {}, "dict": dict,
        "F": {n: f[2] for n, f in FUNCTIONS.items()},
        "C": {n: s.fn for n, s in CONDITIONS.items()},
        "A": {n: s.fn for n, s in ACTIONS.items()},
    }
    try:
        exec(compile(source, f"<{rule['id']}>", "exec"), scope)
    except SyntaxError as err:  # CPython ограничивает глубину вложенных циклов
        raise RuleError(rule["id"], "if", f"слишком глубокая вложенность: {err.msg}") from None
    compiled = CompiledRule(rule["id"], spec.op, arg, scope["run"], source)
    compiled.group, compiled.scene = rule.get("group") or None, rule.get("scene") or None
    return compiled


def compile_rules(project):
    """Сломанное правило не блокирует остальные: игру можно править на ходу."""
    rules, errors = [], []
    for rule in project["rules"]:
        try:
            rules.append(compile_rule(project, rule))
        except RuleError as err:
            errors.append(err)
    return rules, errors

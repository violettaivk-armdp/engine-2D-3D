"""Типизированные выражения: синтаксис Python по белому списку узлов AST.

Проект — это файл, который могут прислать чужие люди, поэтому ни один узел
вне списка и ни одно имя из JSON не попадают в код без проверки.
"""
import ast
import math

from .registry import FUNCTIONS

NUMBER, STRING, BOOL = "number", "string", "bool"
BUILTIN_ATTRS = ("x", "y", "w", "h", "vx", "vy", "angle")
RESERVED = {"self", "dt", "rt", "args", "main", "True", "False", "None"}


class ExprError(Exception):
    pass


def type_of(value):
    if isinstance(value, bool):
        return BOOL
    return STRING if isinstance(value, str) else NUMBER


def compile_expr(source, project, sel_var, self_type=None, expect=None, params=None):
    """Возвращает (код Python, тип)."""
    source = str(source)
    if len(source) > 500:
        raise ExprError("слишком длинное выражение")
    try:
        tree = ast.parse(source.strip(), mode="eval")
        code, kind = _Emitter(project, sel_var, self_type, params or {}).visit(tree.body)
    except (SyntaxError, ValueError, RecursionError):
        raise ExprError(f"синтаксическая ошибка в «{source}»") from None
    if expect and kind != expect:
        raise ExprError(f"нужен тип {expect}, а получен {kind}: «{source}»")
    return code, kind


class _Emitter:
    def __init__(self, project, sel_var, self_type, params):
        self.project, self.sel, self.self_type, self.params = project, sel_var, self_type, params

    def visit(self, node):
        method = getattr(self, "on_" + type(node).__name__, None)
        if not method:
            raise ExprError(f"недопустимая конструкция: {type(node).__name__}")
        return method(node)

    def need(self, node, kind):
        code, actual = self.visit(node)
        if actual != kind:
            raise ExprError(f"ожидался {kind}, получен {actual}")
        return code

    def on_Constant(self, n):
        v = n.value
        if isinstance(v, bool):
            return repr(v), BOOL
        if isinstance(v, str):
            return repr(v), STRING
        # Только float: бесконечный рост int (x*x в цикле) съел бы память
        if isinstance(v, (int, float)) and math.isfinite(v):
            return repr(float(v)), NUMBER
        raise ExprError(f"недопустимое значение {v!r}")

    def on_Name(self, n):
        if n.id == "dt":
            return "rt.dt", NUMBER
        if n.id in self.params:  # параметр функции заслоняет глобальную переменную
            return f"args[{n.id!r}]", self.params[n.id]
        if n.id in self.project["variables"]:
            return f"rt.vars[{n.id!r}]", type_of(self.project["variables"][n.id])
        raise ExprError(f"неизвестное имя «{n.id}»")

    def on_Attribute(self, n):
        if not isinstance(n.value, ast.Name):
            raise ExprError("точка допустима только после self или имени объекта")
        owner = n.value.id
        if owner == "self":
            if not self.self_type:
                raise ExprError("self здесь не определён")
            type_name, base = self.self_type, "self"
        elif owner in self.project["types"]:
            type_name, base = owner, f"rt.first({self.sel}, {owner!r})"
        else:
            raise ExprError(f"неизвестный объект «{owner}»")
        if n.attr in BUILTIN_ATTRS:
            return f"{base}.{n.attr}", NUMBER
        variables = self.project["types"][type_name].get("vars", {})
        if n.attr in variables:
            return f"{base}.vars[{n.attr!r}]", type_of(variables[n.attr])
        raise ExprError(f"у «{type_name}» нет свойства «{n.attr}»")

    def on_BinOp(self, n):
        (a, ta), (b, tb) = self.visit(n.left), self.visit(n.right)
        op = type(n.op)
        if op is ast.Add and ta == tb == STRING:
            return f"rt.join({a}, {b})", STRING
        if ta != NUMBER or tb != NUMBER:
            raise ExprError(f"операция не применима к {ta} и {tb}")
        plain = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*"}
        if op in plain:
            return f"({a} {plain[op]} {b})", NUMBER
        guarded = {ast.Div: "div", ast.FloorDiv: "floordiv", ast.Mod: "mod"}
        if op in guarded:
            return f"rt.{guarded[op]}({a}, {b})", NUMBER
        raise ExprError("эта операция не поддерживается")

    def on_UnaryOp(self, n):
        if isinstance(n.op, ast.Not):
            return f"(not {self.need(n.operand, BOOL)})", BOOL
        if isinstance(n.op, ast.USub):
            return f"(-{self.need(n.operand, NUMBER)})", NUMBER
        raise ExprError("эта операция не поддерживается")

    def on_BoolOp(self, n):
        joiner = " and " if isinstance(n.op, ast.And) else " or "
        return "(" + joiner.join(self.need(v, BOOL) for v in n.values) + ")", BOOL

    def on_Compare(self, n):
        ops = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=",
               ast.Gt: ">", ast.GtE: ">="}
        code, kind = self.visit(n.left)
        parts = [code]
        for op, right in zip(n.ops, n.comparators):
            if type(op) not in ops:
                raise ExprError("это сравнение не поддерживается")
            parts += [ops[type(op)], self.need(right, kind)]
        return "(" + " ".join(parts) + ")", BOOL

    def on_IfExp(self, n):
        test = self.need(n.test, BOOL)
        a, kind = self.visit(n.body)
        return f"({a} if {test} else {self.need(n.orelse, kind)})", kind

    def on_Call(self, n):
        name = n.func.id if isinstance(n.func, ast.Name) else None
        if name not in FUNCTIONS or n.keywords:
            raise ExprError(f"неизвестная функция «{name}»")
        arg_types, returns, _ = FUNCTIONS[name]
        if len(n.args) != len(arg_types):
            raise ExprError(f"{name}: нужно аргументов {len(arg_types)}")
        args = []
        for node, kind in zip(n.args, arg_types):
            if kind == "type":
                if not isinstance(node, ast.Name) or node.id not in self.project["types"]:
                    raise ExprError(f"{name}: нужно имя объекта")
                args.append(repr(node.id))
            else:
                args.append(self.need(node, kind))
        return f"F[{name!r}](rt, {self.sel}{''.join(', ' + a for a in args)})", returns

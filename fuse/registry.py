"""Единственное описание возможностей движка.

Редактор строит меню, компилятор проверяет типы, рантайм вызывает функции —
всё из этих записей. Новая механика добавляется одним декоратором.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Spec:
    op: str
    label: str
    kind: str
    params: tuple  # ((имя, вид), ...)
    fn: object = None
    requires: str = None  # поведение, без которого операция не имеет смысла


TRIGGERS, CONDITIONS, ACTIONS, FUNCTIONS, BEHAVIORS, BACKGROUND_FUNCTIONS = {}, {}, {}, {}, {}, {}


def _register(table, op, label, kind, params, requires=None):
    def wrap(fn):
        parsed = tuple(tuple(p.split(":")) for p in params)
        table[op] = Spec(op, label, kind, parsed, fn, requires)
        return fn
    return wrap


def trigger(op, label, *params):
    _register(TRIGGERS, op, label, "trigger", params)(None)


def condition(op, label, kind, *params, requires=None):
    """kind: filter — сужает выборку, global — да/нет, pair — пары экземпляров."""
    return _register(CONDITIONS, op, label, kind, params, requires)


def action(op, label, kind, *params, requires=None):
    """kind: instance — по каждому выбранному (первый параметр — тип), global — один раз."""
    return _register(ACTIONS, op, label, kind, params, requires)


def function(name, returns, *arg_types):
    def wrap(fn):
        FUNCTIONS[name] = (arg_types, returns, fn)
        return fn
    return wrap


def behavior(name, label, **defaults):
    def wrap(fn):
        BEHAVIORS[name] = (label, defaults, fn)
        return fn
    return wrap


def background_function(name):
    """Регистрирует чистую CPU-функцию, которую безопасно запускать вне игрового потока."""
    def wrap(fn):
        BACKGROUND_FUNCTIONS[name] = fn
        return fn
    return wrap

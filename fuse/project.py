"""Формат проекта: обычный JSON, который читается в diff."""
import json
import os

from .expr import RESERVED
from .registry import BEHAVIORS, FUNCTIONS


class ProjectError(Exception):
    pass


def new_project(name="игра"):
    return {
        "format": 1, "name": name, "size": [960, 540], "background": [24, 28, 40],
        "input": {"left": ["left", "a"], "right": ["right", "d"], "up": ["up", "w"],
                  "down": ["down", "s"], "jump": ["space", "up", "w"]},
        "touch": {"left": [0, .5, .2, .5], "right": [.2, .5, .2, .5], "jump": [.6, .5, .4, .5]},
        "variables": {}, "types": {}, "instances": [], "rules": [],
    }


def check_name(name):
    if not str(name).isidentifier() or name in RESERVED or name in FUNCTIONS:
        raise ProjectError(f"недопустимое имя «{name}»")
    return name


def validate(data):
    if data.get("format") != 1:
        raise ProjectError("неизвестная версия формата")
    # Необязательные разделы: старые проекты открываются без изменений
    data.setdefault("scenes", {})
    data.setdefault("functions", {})
    data.setdefault("vector_library", None)
    for name, spec in data["functions"].items():
        check_name(name)
        for param, kind in spec["params"]:
            check_name(param)
            if kind not in ("number", "string"):
                raise ProjectError(f"{name}: неизвестный тип параметра «{kind}»")
    for name in data["scenes"]:
        if name != "main":
            check_name(name)
    for key, value in new_project().items():
        if not isinstance(data.get(key), type(value)):
            raise ProjectError(f"поле «{key}» отсутствует или неверного типа")
    for name in data["variables"]:
        check_name(name)
    vector_store = None
    if data["vector_library"] is not None:
        if not isinstance(data["vector_library"], dict):
            raise ProjectError("vector_library must be an object")
        try:
            from .vector_core.asset_store import VectorAssetStore
            from .vector_core.gpu_sdf import pack_path_segments
            from .vector_core.opengl_driver import MAX_VECTOR_SEGMENTS
            vector_store = VectorAssetStore.from_dict(data["vector_library"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ProjectError(f"invalid vector_library: {exc}") from exc
    for name, spec in data["types"].items():
        check_name(name)
        vector_asset = spec.get("vector_asset")
        if vector_asset is not None:
            if not isinstance(vector_asset, str) or not vector_asset or vector_store is None:
                raise ProjectError(f"{name}: vector_asset requires a valid vector_library")
            try:
                asset = vector_store.get(vector_asset)
            except KeyError as exc:
                raise ProjectError(f"{name}: unknown vector asset {vector_asset!r}") from exc
            segment_count = len(pack_path_segments(asset.path))
            if not segment_count or segment_count > MAX_VECTOR_SEGMENTS:
                raise ProjectError(
                    f"{name}: vector asset {vector_asset!r} must contain 1..{MAX_VECTOR_SEGMENTS} segments"
                )
        for var in spec.get("vars", {}):
            check_name(var)
        # Дописываем пропуски: остальной код не должен проверять каждое поле
        for key, default in (("w", 32), ("h", 32), ("color", [200, 200, 200]), ("shape", "rect"),
                             ("behaviors", {}), ("vars", {})):
            spec.setdefault(key, default)
        unknown = set(spec.get("behaviors", {})) - set(BEHAVIORS)
        if unknown:
            raise ProjectError(f"неизвестные поведения: {sorted(unknown)}")
    for inst in data["instances"]:
        if inst.get("type") not in data["types"]:
            raise ProjectError(f"экземпляр неизвестного объекта «{inst.get('type')}»")
    _validate_rules(data["rules"])
    return data


def _validate_rules(rules):
    for rule in rules:
        if not isinstance(rule, dict) or not isinstance(rule.get("id"), str):
            raise ProjectError("правило без id")
        for section in ("if", "do", "else"):
            for item in rule.get(section, []):
                if not isinstance(item.get("op"), str) or not isinstance(item.get("args"), list):
                    raise ProjectError(f"{rule['id']}: повреждён блок «{section}»")
        _validate_rules(rule.get("sub", []))


def load(path):
    with open(path, encoding="utf-8") as f:
        return validate(json.load(f))


def save(path, data):
    # Замена целиком: сбой посреди записи не должен портить проект пользователя
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)

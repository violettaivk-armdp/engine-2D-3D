"""Versioned, deterministic JSON persistence for source-preserving vector assets."""
from __future__ import annotations

import json
from typing import Any

from .assets import VectorAsset, VectorFill, VectorGradient, VectorStroke
from .path import ClosePath, CubicTo, LineTo, MoveTo, QuadraticTo, VectorPath
from .primitives import Vector2

FORMAT = "trueviolet.vector_asset"
FORMAT_VERSION = 1


def _point(point: Vector2) -> list[float]:
    return [point.x, point.y]


def asset_to_dict(asset: VectorAsset) -> dict[str, Any]:
    """Serialize only declarative source data; runtime/GPU objects are excluded."""
    commands: list[dict[str, Any]] = []
    for command in asset.path.commands:
        if isinstance(command, MoveTo):
            commands.append({"op": "move", "point": _point(command.point)})
        elif isinstance(command, LineTo):
            commands.append({"op": "line", "point": _point(command.point)})
        elif isinstance(command, QuadraticTo):
            commands.append({"op": "quadratic", "control": _point(command.control), "end": _point(command.end)})
        elif isinstance(command, CubicTo):
            commands.append({"op": "cubic", "control1": _point(command.control1), "control2": _point(command.control2), "end": _point(command.end)})
        elif isinstance(command, ClosePath):
            commands.append({"op": "close"})
        else:
            raise TypeError(f"unsupported path command: {type(command).__name__}")
    data = {
        "format": FORMAT,
        "version": FORMAT_VERSION,
        "asset_id": asset.asset_id,
        "seed": asset.seed,
        "parameters": [[key, value] for key, value in asset.parameters],
        "path": {"fill_rule": asset.path.fill_rule, "commands": commands},
        "fill": None if asset.fill is None else {"color": list(asset.fill.color)},
        "stroke": None if asset.stroke is None else {
            "color": list(asset.stroke.color), "width": asset.stroke.width,
            "line_cap": asset.stroke.line_cap, "line_join": asset.stroke.line_join,
            "miter_limit": asset.stroke.miter_limit,
        },
    }
    if asset.fill and asset.fill.gradient:
        g=asset.fill.gradient
        data['fill']['gradient'] = dict(kind=g.kind, geometry=list(g.geometry),
            light=list(g.light), dark=list(g.dark), midpoint=g.midpoint)
    return data


def asset_from_dict(data: dict[str, Any]) -> VectorAsset:
    """Load a validated asset; unknown versions and commands fail explicitly."""
    if data.get("format") != FORMAT:
        raise ValueError("not a TrueViolet vector asset")
    if data.get("version") != FORMAT_VERSION:
        raise ValueError(f"unsupported vector asset version: {data.get('version')!r}")
    path_data = data["path"]
    commands = []
    for item in path_data["commands"]:
        op = item.get("op")
        if op == "move": commands.append(MoveTo(Vector2(*item["point"])))
        elif op == "line": commands.append(LineTo(Vector2(*item["point"])))
        elif op == "quadratic": commands.append(QuadraticTo(Vector2(*item["control"]), Vector2(*item["end"])))
        elif op == "cubic": commands.append(CubicTo(Vector2(*item["control1"]), Vector2(*item["control2"]), Vector2(*item["end"])))
        elif op == "close": commands.append(ClosePath())
        else: raise ValueError(f"unsupported path command: {op!r}")
    fill_data, stroke_data = data.get("fill"), data.get("stroke")
    gradient = None
    if fill_data and fill_data.get('gradient'):
        gradient=VectorGradient(**fill_data['gradient'])
    fill = None if fill_data is None else VectorFill(tuple(fill_data["color"]), gradient)
    stroke = None if stroke_data is None else VectorStroke(
        tuple(stroke_data["color"]), stroke_data["width"], stroke_data["line_cap"],
        stroke_data["line_join"], stroke_data["miter_limit"])
    return VectorAsset(data["asset_id"], VectorPath(tuple(commands), path_data["fill_rule"]),
                       fill, stroke, data.get("seed", 0),
                       tuple((item[0], item[1]) for item in data.get("parameters", [])))


def dumps_asset(asset: VectorAsset, *, indent: int | None = 2) -> str:
    return json.dumps(asset_to_dict(asset), ensure_ascii=False, sort_keys=True, indent=indent, allow_nan=False)


def loads_asset(payload: str) -> VectorAsset:
    value = json.loads(payload)
    if not isinstance(value, dict):
        raise ValueError("vector asset document must be a JSON object")
    return asset_from_dict(value)


__all__ = ["FORMAT", "FORMAT_VERSION", "asset_from_dict", "asset_to_dict", "dumps_asset", "loads_asset"]

"""Parse the CSS values of the transform properties into matrices (the rules Chromium applies).

``Invalid`` means the declaration is not valid CSS and the browser drops it; ``Unresolved`` means it is valid but
cannot be turned into a 2D matrix here (3D functions, ``perspective``, ``calc()``, ``var()``, units beyond em/rem/%).
"""
from __future__ import annotations

import math
from typing import Dict, List, Tuple

import tinycss2
from lxml import etree

from .geometry import IDENTITY, Matrix, multiply
from .lengths import to_user_units

ANGLE_UNITS = {"deg": 1.0, "grad": 0.9, "rad": 180.0 / math.pi, "turn": 360.0}
Box = Tuple[float, float, float, float]


class Unresolved(Exception):
    """A transform property whose value cannot be turned into a matrix here."""


class Invalid(Exception):
    """A declaration that is not valid CSS (the browser drops it)."""


def rotation(degrees: float) -> Matrix:
    """Matrix of a rotation about the origin, clockwise on screen."""
    cos, sin = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return (cos, sin, -sin, cos, 0.0, 0.0)


def tokens(value: str) -> list:
    return [t for t in tinycss2.parse_component_value_list(value) if t.type not in ("whitespace", "comment")]


def _angle(token: object) -> float:
    """Degrees of an angle token (a bare 0 is allowed); anything else is invalid, a function unresolved."""
    kind = getattr(token, "type", "")
    if kind == "function":
        raise Unresolved
    if kind == "number" and token.value == 0:  # type: ignore[attr-defined]
        return 0.0
    if kind == "dimension" and token.lower_unit in ANGLE_UNITS:  # type: ignore[attr-defined]
        return float(token.value) * ANGLE_UNITS[token.lower_unit]  # type: ignore[attr-defined]
    raise Invalid


def length_token(token: object, node: etree._Element, reference: float) -> float:
    """User units of a length or percentage token; ``reference`` is what 100% is."""
    kind = getattr(token, "type", "")
    if kind == "function":
        raise Unresolved
    if kind == "number" and token.value == 0:  # type: ignore[attr-defined]
        return 0.0
    if kind == "percentage":
        return float(token.value) * reference / 100.0  # type: ignore[attr-defined]
    if kind == "dimension":
        value = to_user_units(node, f"{token.value}{token.unit}", "x")  # type: ignore[attr-defined]
        if value is None:
            raise Unresolved
        return value
    raise Invalid


def _number(token: object) -> float:
    kind = getattr(token, "type", "")
    if kind == "function":
        raise Unresolved
    if kind != "number":
        raise Invalid
    return float(token.value)  # type: ignore[attr-defined]


def _arguments(function: object, low: int, high: int) -> list:
    groups: List[list] = [[]]
    for item in function.arguments:  # type: ignore[attr-defined]
        if item.type == "literal" and item.value == ",":
            groups.append([])
        elif item.type not in ("whitespace", "comment"):
            groups[-1].append(item)
    if any(len(group) != 1 for group in groups):
        raise Invalid
    if not low <= len(groups) <= high:
        raise Invalid
    return [group[0] for group in groups]


def _css_function(function: object, node: etree._Element, box: Box) -> Matrix:  # noqa: PLR0911
    name = function.lower_name  # type: ignore[attr-defined]
    if name == "matrix":
        v = [_number(a) for a in _arguments(function, 6, 6)]
        return (v[0], v[1], v[2], v[3], v[4], v[5])
    if name in ("translate", "translatex", "translatey"):
        args = _arguments(function, 1, 2 if name == "translate" else 1)
        if name == "translatey":
            return (1.0, 0.0, 0.0, 1.0, 0.0, length_token(args[0], node, box[3]))
        ty = length_token(args[1], node, box[3]) if len(args) > 1 else 0.0
        return (1.0, 0.0, 0.0, 1.0, length_token(args[0], node, box[2]), ty)
    if name in ("scale", "scalex", "scaley"):
        v = [_number(a) for a in _arguments(function, 1, 2 if name == "scale" else 1)]
        if name == "scaley":
            return (1.0, 0.0, 0.0, v[0], 0.0, 0.0)
        return (v[0], 0.0, 0.0, (v[1] if len(v) > 1 else v[0]) if name == "scale" else 1.0, 0.0, 0.0)
    if name in ("rotate", "rotatez"):
        return rotation(_angle(_arguments(function, 1, 1)[0]))
    if name in ("skew", "skewx", "skewy"):
        args = _arguments(function, 1, 2 if name == "skew" else 1)
        if name == "skewy":
            return (1.0, math.tan(math.radians(_angle(args[0]))), 0.0, 1.0, 0.0, 0.0)
        ay = math.tan(math.radians(_angle(args[1]))) if len(args) > 1 else 0.0
        return (1.0, ay, math.tan(math.radians(_angle(args[0]))), 1.0, 0.0, 0.0)
    if name in ("matrix3d", "translate3d", "translatez", "scale3d", "scalez", "rotate3d", "rotatex", "rotatey", "perspective"):
        raise Unresolved
    raise Invalid


def css_transform(value: str, node: etree._Element, box: Box) -> Matrix:
    """The matrix of a CSS ``transform`` value (``none`` is the identity)."""
    items = tokens(value)
    if len(items) == 1 and items[0].type == "ident" and items[0].lower_value == "none":
        return IDENTITY
    if not items or any(item.type != "function" for item in items):
        if any(item.type == "function" and item.lower_name in ("var", "calc") for item in items):
            raise Unresolved
        raise Invalid
    matrix = IDENTITY
    for item in items:
        matrix = multiply(matrix, _css_function(item, node, box))
    return matrix


def individual(properties: Dict[str, str], node: etree._Element, box: Box) -> Matrix:
    """The matrix of the ``translate``, ``rotate`` and ``scale`` properties, applied in that order."""
    matrix = IDENTITY
    for name in ("translate", "rotate", "scale"):
        value = properties.get(name)
        items = tokens(value) if value is not None else []
        if not items or (len(items) == 1 and items[0].type == "ident" and items[0].lower_value == "none"):
            continue
        try:
            step = _individual_step(name, items, node, box)
        except Invalid:
            continue  # an invalid declaration is dropped
        matrix = multiply(matrix, step)
    return matrix


def _individual_step(name: str, items: list, node: etree._Element, box: Box) -> Matrix:
    if any(item.type == "function" for item in items) or len(items) > 2:
        raise Unresolved  # calc()/var(), or the three-value 3D forms
    if name == "translate":
        return (1.0, 0.0, 0.0, 1.0, length_token(items[0], node, box[2]), length_token(items[1], node, box[3]) if len(items) > 1 else 0.0)
    if name == "rotate":
        if len(items) == 2:
            if items[0].type != "ident" or items[0].lower_value != "z":
                raise Unresolved  # x/y axis rotations are 3D
            items = items[1:]
        return rotation(_angle(items[0]))
    v = [item.value / 100.0 if item.type == "percentage" else _number(item) for item in items]
    return (v[0], 0.0, 0.0, v[1] if len(v) > 1 else v[0], 0.0, 0.0)

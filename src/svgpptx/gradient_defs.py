"""Read a ``linearGradient`` / ``radialGradient`` as SVG defines it: ``href`` templates, units, transform, spread, stops.

An attribute missing on a gradient comes from the gradient its ``href`` points at (and so on); the geometry
attributes only from a gradient of the same kind. The stops come from the first gradient of the chain that has any.
A stop offset is clamped to 0..1 and raised to the one before it; ``stop-color="currentColor"`` is the ``color``
the stop inherits; the alpha of a stop colour multiplies its ``stop-opacity``.

Numbers are read as Chromium (the reference renderer) reads them, in single precision: a length too small for a
float is zero. ``gradientTransform`` follows the grammar of the ``transform`` attribute; one that breaks it (a unit,
an unknown function, a number too large for a float) is ignored as a whole, and one that cannot be inverted once its
numbers are floats makes the gradient paint nothing (``GradientDef.paints`` is False).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
import math
from typing import Dict, List, Mapping, Optional, Tuple

from lxml import etree

from .cost import href_target, local
from .geometry import IDENTITY, Matrix, tag
from .lengths import parse_length, to_user_units
from .paint_values import BLACK, Colour, is_current_colour, parse_colour, parse_opacity
from .transforms import parse_attribute

MAX_HOPS = 32
FLOAT_MAX = 3.4028234663852886e38  # the largest single-precision float
KINDS = {"linearGradient": "linear", "radialGradient": "radial"}
GEOMETRY = {"linear": ("x1", "y1", "x2", "y2"), "radial": ("cx", "cy", "r", "fx", "fy", "fr")}
DEFAULTS = {"x1": "0%", "y1": "0%", "x2": "100%", "y2": "0%", "cx": "50%", "cy": "50%", "r": "50%", "fr": "0%"}
AXES = {"x1": "x", "x2": "x", "cx": "x", "fx": "x", "y1": "y", "y2": "y", "cy": "y", "fy": "y", "r": "xy", "fr": "xy"}


@dataclass(frozen=True)
class GradientStop:
    """One colour stop: offset in 0..1, ``#rrggbb`` and opacity."""

    offset: float
    colour: str
    alpha: float


@dataclass(frozen=True)
class GradientDef:
    """A gradient with everything inherited through ``href`` filled in; lengths still as written."""

    kind: str  # linear / radial
    bbox_units: bool
    transform: Matrix
    spread: str  # pad / reflect / repeat
    stops: Tuple[GradientStop, ...]
    lengths: Mapping[str, str]  # the geometry attributes that are set somewhere in the chain
    paints: bool = True  # False: the gradientTransform cannot be inverted, and a browser then paints nothing

    def geometry(self, node: etree._Element) -> Optional[Tuple[float, ...]]:
        """x1 y1 x2 y2, or cx cy r fx fy fr, in the gradient's units, for a shape ``node``; None when a length is unusable."""
        values: Dict[str, float] = {}
        for name in GEOMETRY[self.kind]:
            text = self.lengths.get(name, DEFAULTS.get(name))
            if text is None:  # fx / fy default to the centre
                values[name] = values["cx" if name == "fx" else "cy"]
                continue
            number = _fraction(text) if self.bbox_units else to_user_units(node, text, AXES[name])
            if number is None:
                return None
            values[name] = single(number)
        return tuple(values[name] for name in GEOMETRY[self.kind])


def single(value: float) -> float:
    """A number as a single-precision float holds it: tiny values become zero, huge ones the largest float."""
    try:
        return struct.unpack("f", struct.pack("f", value))[0]
    except OverflowError:
        return math.copysign(FLOAT_MAX, value)


def gradient_transform(text: Optional[str]) -> Optional[Matrix]:
    """The matrix of a ``gradientTransform``; the identity when the attribute is invalid; None when it cannot be inverted."""
    matrix = parse_attribute(text) if text and text.strip() else None
    if matrix is None or not all(math.isfinite(value) and abs(value) <= FLOAT_MAX for value in matrix):
        return IDENTITY
    a, b, c, d, e, f = (single(value) for value in matrix)
    return (a, b, c, d, e, f) if a * d - b * c != 0 else None


def _fraction(text: str) -> Optional[float]:
    """A length of a bounding-box gradient: a number, or a percentage as a share."""
    parsed = parse_length(text)
    if parsed is None:
        return None
    return parsed[0] / 100.0 if parsed[1] == "%" else parsed[0]


def _chain(gradient: etree._Element, ids: Mapping[str, etree._Element]) -> List[etree._Element]:
    """A gradient and the gradients it inherits from, nearest first (a cycle ends the chain)."""
    chain = [gradient]
    while len(chain) < MAX_HOPS:
        following = href_target(chain[-1], dict(ids))
        if following is None or local(following) not in KINDS or following in chain:
            break
        chain.append(following)
    return chain


def _colour_of(stop: etree._Element) -> Colour:
    """The ``color`` a stop inherits (for ``stop-color="currentColor"``)."""
    for holder in (stop, *stop.iterancestors()):
        found = parse_colour(holder.get("color")) if isinstance(holder.tag, str) and holder.get("color") else None
        if found is not None:
            return found
    return BLACK


def _stops(holder: etree._Element) -> Tuple[GradientStop, ...]:
    found: List[GradientStop] = []
    for stop in holder.findall(tag("stop")):
        parsed = parse_length(stop.get("offset") or "0")
        offset = 0.0 if parsed is None or parsed[1] not in ("", "%") else parsed[0] / (100.0 if parsed[1] == "%" else 1.0)
        offset = max(0.0, min(1.0, offset), found[-1].offset if found else 0.0)
        raw = stop.get("stop-color")
        colour = _colour_of(stop) if is_current_colour(raw) else (parse_colour(raw) if raw else None) or BLACK
        opacity = parse_opacity(stop.get("stop-opacity"))
        found.append(GradientStop(offset, colour[0], colour[1] * (1.0 if opacity is None else opacity)))
    return tuple(found)


def resolve_gradient(gradient: etree._Element, ids: Mapping[str, etree._Element]) -> Optional[GradientDef]:
    """The definition of a gradient element; None when it is not a gradient."""
    if not isinstance(gradient.tag, str) or local(gradient) not in KINDS:
        return None
    kind = KINDS[local(gradient)]
    chain = _chain(gradient, ids)

    def first(name: str, same_kind: bool = False) -> Optional[str]:
        for holder in chain:
            if holder.get(name) is not None and (not same_kind or KINDS[local(holder)] == kind):
                return holder.get(name)
        return None

    lengths = {name: value for name in GEOMETRY[kind] if (value := first(name, True)) is not None}
    spread = (first("spreadMethod") or "pad").strip()
    transform = gradient_transform(first("gradientTransform"))
    stops = next((found for holder in chain if (found := _stops(holder))), ())
    return GradientDef(kind, (first("gradientUnits") or "objectBoundingBox").strip() != "userSpaceOnUse",
                       transform or IDENTITY, spread if spread in ("reflect", "repeat") else "pad", stops, lengths, transform is not None)

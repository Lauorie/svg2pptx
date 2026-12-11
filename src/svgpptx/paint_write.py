"""Write the computed paint of one shape as plain attributes svg2ooxml reads correctly (see ``paint_cascade``)."""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from lxml import etree

from .cost import local
from .lengths import fmt_number
from .paint_values import Colour, Paint

PAINT_SERVERS = frozenset(("linearGradient", "radialGradient", "pattern", "meshgradient", "meshGradient", "hatch"))
MARKED_SHAPES = frozenset(("line", "path", "polyline", "polygon"))  # the shapes a browser draws markers on
MARKER_PROPERTIES = ("marker-start", "marker-mid", "marker-end")
STROKE_STYLE = ("stroke-width", "stroke-linecap", "stroke-linejoin", "stroke-miterlimit", "stroke-dasharray", "stroke-dashoffset",
                "stroke-opacity")
ZERO_DASH = 0.001  # svg2ooxml drops a dash of length 0; this draws the same dot under a round or square cap
OPAQUE = 1.0 - 1e-9


def concrete(paint: Paint, colour: Colour, in_marker: bool, ids: Mapping[str, etree._Element]) -> Tuple[str, float]:
    """A paint as attribute text and the alpha of its colour: ``none``, ``#rrggbb``, ``url(#id)`` or a context paint.

    ``currentColor`` is ``colour``; a reference to something that is no paint server gives the fallback (nothing
    without one); a fully transparent colour paints nothing; a context paint outside a marker paints nothing.
    """
    if paint.kind == "current":
        paint = Paint("colour", colour)
    if paint.kind == "colour":
        return (paint.colour[0], paint.colour[1]) if paint.colour[1] > 0 else ("none", 1.0)
    if paint.kind == "url":
        target = ids.get(paint.target)
        if target is not None and local(target) in PAINT_SERVERS:
            return f"url(#{paint.target})", 1.0
        return concrete(paint.fallback, colour, in_marker, ids) if paint.fallback is not None else ("none", 1.0)
    if paint.kind in ("context-fill", "context-stroke") and in_marker:
        return paint.kind, 1.0
    return "none", 1.0


def normalise_dashes(entries: Sequence[float], cap: str) -> Optional[Tuple[Tuple[float, ...], float]]:
    """A dash list as SVG draws it, without zero entries, and how far its start moved; None when nothing is drawn.

    An odd list is repeated. A gap of zero joins its neighbours into one dash; a dash of zero under a butt cap is
    not drawn and joins its neighbouring gaps (under a round or square cap it is a dot, kept as a tiny dash). The
    list is cyclic, so runs are joined across its end too; the pattern then starts earlier or later, by the second
    value returned, which has to be added to the dash offset. ``()`` is a solid line.
    """
    items = list(entries) * (2 if len(entries) % 2 else 1)
    runs: List[List[float]] = []  # [1.0 for a dash / 0.0 for a gap, length], neighbours of one kind joined
    for index, length in enumerate(items):
        drawn = float(index % 2 == 0)
        if length == 0 and (not drawn or cap == "butt"):
            continue
        if runs and runs[-1][0] == drawn:
            runs[-1][1] += length
        else:
            runs.append([drawn, length])
    if not runs or all(drawn for drawn, _ in runs):
        return ((), 0.0) if runs or not items else None
    if len(runs) == 1:
        return None  # gaps only
    shift = 0.0
    if not runs[0][0]:  # starts with a gap: the pattern begins that much later
        gap = runs.pop(0)
        shift = -gap[1]
        if runs[-1][0]:
            runs.append(gap)
        else:
            runs[-1][1] += gap[1]
    elif runs[-1][0]:  # ends with a dash that runs into the first one
        shift = runs[-1][1]
        runs[0][1] += runs.pop()[1]
    return tuple(length or ZERO_DASH for _, length in runs), shift


def _set(node: etree._Element, name: str, value: Optional[str]) -> None:
    if value is None:
        node.attrib.pop(name, None)
    else:
        node.set(name, value)


def _write_stroke(node: etree._Element, style: Mapping[str, Any], in_marker: bool, ids: Mapping[str, etree._Element]) -> None:
    text, alpha = concrete(style["stroke"], style["color"], in_marker, ids)
    width, cap = style["stroke-width"], style["stroke-linecap"]
    normalised = normalise_dashes(style["stroke-dasharray"], cap)
    if text == "none" or width <= 0 or normalised is None:
        node.set("stroke", "none")
        for name in STROKE_STYLE:
            node.attrib.pop(name, None)
        return
    dashes, shift = normalised
    opacity = style["stroke-opacity"] * alpha
    node.set("stroke", text)
    node.set("stroke-width", fmt_number(width))
    node.set("stroke-linecap", cap)
    node.set("stroke-linejoin", style["stroke-linejoin"])
    node.set("stroke-miterlimit", fmt_number(style["stroke-miterlimit"]))
    node.set("stroke-dasharray", " ".join(fmt_number(v) for v in dashes) if dashes else "none")
    offset = (style["stroke-dashoffset"] + shift) if dashes else 0.0
    _set(node, "stroke-dashoffset", fmt_number(offset) if offset else None)
    _set(node, "stroke-opacity", fmt_number(round(opacity, 6)) if opacity < OPAQUE else None)


def write_shape(node: etree._Element, style: Mapping[str, Any], opacity: float, in_marker: bool,
                ids: Dict[str, etree._Element]) -> int:
    """Write the computed paint of a basic shape on it. Returns the marker properties it got by inheritance."""
    text, alpha = concrete(style["fill"], style["color"], in_marker, ids)
    fill_opacity = style["fill-opacity"] * alpha
    node.set("fill", text)
    _set(node, "fill-opacity", fmt_number(round(fill_opacity, 6)) if fill_opacity < OPAQUE and text != "none" else None)
    _set(node, "fill-rule", "evenodd" if style["fill-rule"] == "evenodd" else None)
    _write_stroke(node, style, in_marker, ids)
    _set(node, "opacity", fmt_number(round(opacity, 6)) if opacity < OPAQUE else None)
    _set(node, "paint-order", "stroke" if style["paint-order"] == "stroke" else None)
    inherited = 0
    for name in MARKER_PROPERTIES:
        value = style[name]
        target = ids.get(value[5:-1]) if value != "none" else None
        usable = local(node) in MARKED_SHAPES and target is not None and local(target) == "marker"
        inherited += usable and node.get(name) is None
        _set(node, name, value if usable else None)
        if usable and node.get("stroke-width") is None:  # a marker is sized by the stroke width even where no stroke is painted
            node.set("stroke-width", fmt_number(style["stroke-width"]))
    return inherited

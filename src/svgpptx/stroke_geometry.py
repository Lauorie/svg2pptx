"""Dash patterns in the lengths svg2ooxml needs: scaled by the transforms above the shape and by ``pathLength``.

svg2ooxml writes a dash as a percentage of the *final* line width but takes its length in the shape's own user
units, so under ``scale(2)`` (or a viewBox that doubles the picture) dashes come out half as long as they are
drawn by a browser. ``pathLength`` - the author's own measure of the outline, in which dashes and offset are
given - is ignored. Both are multiplied into ``stroke-dasharray`` and ``stroke-dashoffset`` here. A
``vector-effect="non-scaling-stroke"`` stroke keeps its dashes in page pixels, as the converter writes them.
"""
from __future__ import annotations

import math
from typing import List, Optional, Tuple

from lxml import etree

from .cost import ITEM_SPLIT, children, local
from .geometry import IDENTITY, Matrix, linear_scale, multiply, parse_transform, view_box
from .lengths import fmt_number, parse_length
from .outline import outline_of, total_length

SHAPES = frozenset("rect circle ellipse line polyline polygon path".split())
ABSOLUTE_SIZE = {"": 1.0, "px": 1.0, "pt": 96.0 / 72.0, "pc": 16.0, "in": 96.0, "cm": 96.0 / 2.54, "mm": 96.0 / 25.4}


def root_matrix(root: etree._Element) -> Matrix:
    """The scale a root ``viewBox`` gives the user units (uniform, the smaller of the two axes: ``meet``)."""
    box = view_box(root)
    sizes = [parse_length(root.get(key)) for key in ("width", "height")]
    if box is None or root.get("viewBox") is None or any(size is None or size[1] not in ABSOLUTE_SIZE for size in sizes):
        return IDENTITY
    width, height = (size[0] * ABSOLUTE_SIZE[size[1]] for size in sizes)  # type: ignore[index]
    scale = min(width / box[2], height / box[3])
    return (scale, 0.0, 0.0, scale, 0.0, 0.0) if scale > 0 and math.isfinite(scale) else IDENTITY


def _path_length_factor(node: etree._Element) -> float:
    """Length of the outline divided by the author's ``pathLength`` (1 without a usable one)."""
    try:
        stated = float(node.get("pathLength") or "")
    except ValueError:
        return 1.0
    if not math.isfinite(stated) or stated <= 0:
        return 1.0
    actual = total_length(outline_of(node))
    return actual / stated if actual > 0 else 1.0


def _numbers(text: Optional[str]) -> Optional[List[float]]:
    try:
        return [float(part) for part in ITEM_SPLIT.split((text or "").strip()) if part]
    except ValueError:
        return None


def scale_dashes(root: etree._Element) -> int:
    """Multiply the transform scale and ``pathLength`` into every dash pattern. Returns patterns rewritten."""
    changed = 0
    stack: List[Tuple[etree._Element, Matrix]] = [(root, root_matrix(root))]
    while stack:
        node, matrix = stack.pop()
        own = multiply(matrix, parse_transform(node.get("transform")))
        if local(node) not in SHAPES:
            stack.extend((child, own) for child in children(node))
            continue
        dashes = _numbers(node.get("stroke-dasharray")) if (node.get("stroke-dasharray") or "none") != "none" else None
        if not dashes:
            continue
        factor = _path_length_factor(node)
        if (node.get("vector-effect") or "").strip() != "non-scaling-stroke":
            factor *= linear_scale(own)
        if abs(factor - 1.0) < 1e-9 or factor <= 0 or not math.isfinite(factor):
            continue
        node.set("stroke-dasharray", " ".join(fmt_number(value * factor) for value in dashes))
        offset = _numbers(node.get("stroke-dashoffset"))
        if offset:
            node.set("stroke-dashoffset", fmt_number(offset[0] * factor))
        changed += 1
    return changed

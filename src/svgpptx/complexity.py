"""Documents too big for the converter, and strokes that would explode.

svg2ooxml's cost is quadratic in the number of shapes of a group (``drawingml/group_runtime.py`` compares every
pair of children): 1,000 rects take 1.3 s, 3,000 take 8.6 s, 20,000 do not finish in three minutes. A ``<use>`` that
refers to a group that refers to a group ... multiplies the shapes by two per level (twelve levels: 4,096 shapes,
38 s). A dashed path of a thousand segments is written as an EMF whose dashes are all materialised (the process
needed more than 3 GB). The limits below are about ten times the largest of the development files (570 shapes) and
keep the worst case at about a quarter of a minute:

* more than ``MAX_ELEMENTS`` elements, or more than ``MAX_DRAWN`` shapes counting every ``<use>`` expansion, or a
  gradient of more than ``MAX_STOPS`` stops, is refused (``TooComplexError``);
* a ``stroke-dasharray`` that would cut a shape into more than ``MAX_DASHES`` dashes is replaced by a solid stroke
  (counted in ``dashes_dropped``; at that density the dashes are hair-thin anyway).
"""
from __future__ import annotations

import logging
import math
import re
from typing import Dict, List, Optional, Set, Tuple

from lxml import etree

from .geometry import XLINK_HREF, length, tag
from .lengths import parse_length
from .path_data import _end_point, parse_path, points_list

logger = logging.getLogger(__name__)
MAX_ELEMENTS = 300_000
MAX_DRAWN = 4000
MAX_STOPS = 500
MAX_DASHES = 3000
DRAWN = frozenset("rect circle ellipse line polyline polygon path text image".split())
NOT_RENDERED = frozenset("""defs symbol clipPath mask marker pattern linearGradient radialGradient filter style title desc metadata
    script""".split())
SHAPES = frozenset("rect circle ellipse line polyline polygon path".split())


class TooComplexError(ValueError):
    """The document has more shapes than the converter can handle in reasonable time."""


def _local(node: etree._Element) -> str:
    return etree.QName(node).localname


def _target(use: etree._Element, ids: Dict[str, etree._Element]) -> Optional[etree._Element]:
    ref = (use.get(XLINK_HREF) or use.get("href") or "").strip()
    return ids.get(ref[1:]) if ref.startswith("#") else None


def _parts(node: etree._Element, ids: Dict[str, etree._Element]) -> List[etree._Element]:
    """The elements whose shapes make up this one's: a use's target, a container's rendered children, nothing for a shape."""
    name = _local(node)
    if name in DRAWN:
        return []
    if name == "use":
        target = _target(node, ids)
        return [] if target is None else [target]
    if name in NOT_RENDERED and name != "symbol":
        return []
    return [child for child in node if isinstance(child.tag, str) and _local(child) not in NOT_RENDERED]


def drawn_count(root: etree._Element, limit: int = MAX_DRAWN) -> int:
    """The number of shapes drawn, every ``<use>`` expanded; the count is cut short (and is then above ``limit``) when it passes ``limit``."""
    ids = {node.get("id"): node for node in root.iter() if isinstance(node.tag, str) and node.get("id")}
    memo: Dict[etree._Element, int] = {}
    active: Set[etree._Element] = set()
    stack: List[Tuple[etree._Element, bool]] = [(root, False)]
    while stack:
        node, done = stack.pop()
        if not done:
            if node in memo or node in active:
                continue
            active.add(node)
            stack.append((node, True))
            stack.extend((part, False) for part in _parts(node, ids))
            continue
        active.discard(node)
        name = _local(node)
        total = sum(memo.get(part, 0) for part in _parts(node, ids))  # a part still active is a reference cycle: nothing
        memo[node] = total + (1 if name in DRAWN or name == "use" else 0)
        if memo[node] > limit:
            return memo[node]
    return memo.get(root, 0)


def check_complexity(root: etree._Element) -> None:
    """Raise ``TooComplexError`` for a document over the limits of this module."""
    elements = sum(1 for _ in root.iter())
    if elements > MAX_ELEMENTS:
        raise TooComplexError(f"the SVG has {elements} elements; more than {MAX_ELEMENTS} cannot be converted")
    for gradient in root.iter(tag("linearGradient"), tag("radialGradient")):
        if len(gradient.findall(tag("stop"))) > MAX_STOPS:
            raise TooComplexError(f"a gradient has more than {MAX_STOPS} stops")
    if drawn_count(root) > MAX_DRAWN:
        raise TooComplexError(f"the SVG draws more than {MAX_DRAWN} shapes (counting what <use> repeats); that cannot be converted")


def _path_length(node: etree._Element) -> float:
    """An upper estimate of the length of a shape's outline in its own user units."""
    name = _local(node)
    num = lambda key: length(node.get(key), 0.0) or 0.0  # noqa: E731
    if name == "rect":
        return 2 * (abs(num("width")) + abs(num("height")))
    if name in ("circle", "ellipse"):
        rx, ry = (num("r"), num("r")) if name == "circle" else (num("rx"), num("ry"))
        return 2 * math.pi * max(abs(rx), abs(ry))
    if name == "line":
        return math.hypot(num("x2") - num("x1"), num("y2") - num("y1"))
    if name in ("polyline", "polygon"):
        values = points_list(node.get("points") or "") or ()
        pairs = list(zip(values[0::2], values[1::2]))
        return sum(math.dist(a, b) for a, b in zip(pairs, pairs[1:])) + (math.dist(pairs[-1], pairs[0]) if len(pairs) > 1 else 0.0)
    total, current, start = 0.0, (0.0, 0.0), (0.0, 0.0)
    for segment in parse_path(node.get("d") or "").segments:
        if segment.cmd in "Zz":
            total, current = total + math.dist(current, start), start
            continue
        end = _end_point(segment, current)
        reach = max((abs(v) for v in segment.args[:2]), default=0.0) if segment.cmd in "Aa" else 0.0
        total += (0.0 if segment.cmd in "Mm" else _spread(segment, current, end)) + 2 * reach
        current = end
        if segment.cmd in "Mm":
            start = end
    return total


def _spread(segment: object, current: Tuple[float, float], end: Tuple[float, float]) -> float:
    """The chord plus what a curve's control points add to it (the control polygon is an upper bound)."""
    args = segment.args  # type: ignore[attr-defined]
    relative = segment.cmd.islower()  # type: ignore[attr-defined]
    points = [current]
    if segment.cmd in "CcSsQq":  # type: ignore[attr-defined]
        for i in range(0, len(args) - 2, 2):
            points.append((current[0] + args[i], current[1] + args[i + 1]) if relative else (args[i], args[i + 1]))
    points.append(end)
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


def _dash_period(value: str) -> float:
    """The length one repetition of a ``stroke-dasharray`` covers; 0 for ``none`` or anything unusable."""
    items = [parse_length(part) for part in re.split(r"[\s,]+", value.strip()) if part]
    if not items or any(item is None or item[1] not in ("", "px") or item[0] < 0 for item in items):
        return 0.0
    numbers = [item[0] for item in items if item]
    return sum(numbers) * (2 if len(numbers) % 2 else 1)


def limit_dashes(root: etree._Element) -> int:
    """Replace a ``stroke-dasharray`` that would cut a shape into more than ``MAX_DASHES`` dashes by a solid stroke. Returns how many."""
    dropped = 0
    for node in root.iter(*(tag(name) for name in SHAPES)):
        holder = next((n for n in (node, *node.iterancestors()) if n.get("stroke-dasharray") is not None), None)
        if holder is None:
            continue
        period = _dash_period(holder.get("stroke-dasharray", ""))
        if period <= 0:
            continue
        pieces = len(re.split(r"[\s,]+", holder.get("stroke-dasharray", "").strip()))
        if _path_length(node) / period * pieces > MAX_DASHES:  # dashes and outline share the shape's user space
            node.set("stroke-dasharray", "none")
            dropped += 1
    if dropped:
        logger.warning("%d strokes with too many dashes drawn solid", dropped)
    return dropped

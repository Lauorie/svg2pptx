"""Refuse a document that asks for more work than can be done in reasonable time, with the reason.

svg2ooxml's cost is quadratic in the shapes of a group (``drawingml/group_runtime.py`` compares every pair of
children: 1,000 rects take 1.3 s, 3,990 take 10 s, 20,000 do not finish in three minutes), quadratic in the tspans
of a text, and it processes the content of a clip path, mask, pattern or marker again for every shape that refers to
it (1,000 rects clipped by 1,000 rects: 53 s) and the stops of a gradient for every gradient that inherits them. A
``<use>`` multiplies whatever it points at. None of that shows in the size of the file, so the document is counted
the way it is drawn (``cost``) and refused over the bounds of ``limits.Limits``:

* ``check_structure`` - right after parsing, before any pass of ours that is not linear: elements, characters,
  shapes drawn, path points, text runs, and style rules times elements;
* ``check_references`` - once the CSS is resolved into attributes (a ``clip-path`` may come from a style sheet):
  gradient stops, the content behind every reference, and the filters.

Both raise ``TooComplexError``; ``measure_structure`` / ``measure_references`` return the numbers themselves.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set, Tuple

from lxml import etree

from .cost import CAP, DRAWN, NOT_RENDERED, URL, Edge, Edges, children, contents, href_target, index_ids, local, total, url_target
from .geometry import tag
from .limits import DEFAULT_LIMITS, Limits

logger = logging.getLogger(__name__)
NUMBER = re.compile(r"[0-9]*\.?[0-9]+")
COMMAND = re.compile(r"[A-DF-Za-df-z]")
ITEM = re.compile(r"[^\s,]+")
RULE = re.compile(r"\{")
POSITION_LISTS = ("x", "y", "dx", "dy", "rotate")
PAINTS = ("fill", "stroke")
MARKERS = ("marker-start", "marker-mid", "marker-end")
INHERITED = (*PAINTS, *MARKERS)
REFERENCED_CONTENT = frozenset("clipPath mask pattern marker symbol".split())
OUTLINES = frozenset(tag(name) for name in ("path", "polyline", "polygon"))
SHORT = 64  # a path this short is not worth counting exactly
BLUR_UNIT = 5.0  # a blur costs 1 + stdDeviation / BLUR_UNIT: measured 2 ms for a small one, 90-120 ms at a deviation of 500
CURVE_WEIGHT = 5  # a pair of curve or arc coordinates costs svg2ooxml five times what one of a line does (0.27 ms a curve)
SEGMENT = re.compile(r"([A-Za-z])([^A-DF-Za-df-z]*)")
PRIMITIVE_COST = {"feConvolveMatrix": 8, "feTurbulence": 8, "feMorphology": 4, "feDisplacementMap": 4, "feImage": 4,
                  "feDiffuseLighting": 4, "feSpecularLighting": 4}


class TooComplexError(ValueError):
    """The document asks for more work than the converter can do in reasonable time."""


@dataclass(frozen=True)
class Structure:
    """The size of a document as it is drawn (every ``<use>`` expanded)."""

    elements: int = 0
    characters: int = 0        # of all text content
    drawn: int = 0             # shapes, texts and images
    path_cost: int = 0         # coordinate pairs of all outlines, curves and arcs weighted
    text_runs: int = 0         # tspans and listed positions
    longest_text: int = 0      # the text runs of the single largest text
    style_work: int = 0        # style rules times elements


@dataclass(frozen=True)
class References:
    """What the shapes of a document refer to, counted once per shape that refers to it."""

    paint_servers: int = 0     # gradients and patterns defined
    most_stops: int = 0        # of one gradient, inherited ones included
    stop_work: int = 0         # stops of every gradient, plus those behind every fill and stroke
    reference_work: int = 0    # shapes inside the clip paths, masks, patterns and markers behind every shape
    filter_work: int = 0       # filter primitives behind every filtered element


def path_points(node: etree._Element) -> int:
    """About how many coordinate pairs a shape's outline has (cheap for megabytes of data)."""
    name = local(node)
    if name == "path":
        data = node.get("d") or ""
        return len(data) // 4 + 1 if len(data) < SHORT else max(sum(1 for _ in COMMAND.finditer(data)), sum(1 for _ in NUMBER.finditer(data)) // 2)
    if name in ("polyline", "polygon"):
        data = node.get("points") or ""
        return len(data) // 4 + 1 if len(data) < SHORT else sum(1 for _ in NUMBER.finditer(data)) // 2
    return 4 if name in DRAWN else 0


def path_cost(node: etree._Element) -> int:
    """The coordinate pairs of a shape's outline, those of curves and arcs weighted by ``CURVE_WEIGHT``."""
    data = node.get("d") or ""
    if local(node) != "path" or len(data) < SHORT:
        return path_points(node)
    cost = 0
    for match in SEGMENT.finditer(data):
        pairs = max(1, sum(1 for _ in NUMBER.finditer(match.group(2))) // 2)
        cost += pairs * CURVE_WEIGHT if match.group(1) in "CcSsQqTtAa" else pairs
    return cost


def text_runs(text: etree._Element) -> int:
    """The pieces one ``<text>`` falls into: itself, its tspans, and every listed character position."""
    runs = 0
    for node in text.iter():
        if not isinstance(node.tag, str):
            continue
        runs += 1
        for name in POSITION_LISTS:
            value = node.get(name)
            if value and len(value) > 8:  # shorter than this it holds a single position
                runs += sum(1 for _ in ITEM.finditer(value))
    return runs


def _structure_own(node: etree._Element) -> Tuple[int, int, int]:
    name = local(node)
    if name not in DRAWN:
        return (1 if name == "use" else 0, 0, 0)
    return (1, path_cost(node), text_runs(node) if name == "text" else 0)


def _structure_edges(ids: Dict[str, etree._Element]) -> Edges:
    ones = (1, 1, 1)

    def edges(node: etree._Element) -> Sequence[Edge]:
        name = local(node)
        if name in DRAWN:
            return ()
        if name == "use":
            target = href_target(node, ids)
            return () if target is None else ((target, ones),)
        if name in NOT_RENDERED and name != "symbol":
            return ()
        return [(child, ones) for child in children(node)]
    return edges


def measure_structure(root: etree._Element) -> Structure:
    """Count a parsed document (see ``Structure``)."""
    elements = characters = longest = rules = written = 0
    for node in root.iter():
        if not isinstance(node.tag, str):
            continue
        elements += 1
        if node.tag in OUTLINES:
            written += path_cost(node)  # a path that is not drawn (in ``defs``, under a ``textPath``) is parsed all the same
        characters += len(node.text or "") + len(node.tail or "")
        if node.tag == tag("text"):
            longest = max(longest, text_runs(node))
        elif node.tag == tag("style"):
            rules += sum(1 for _ in RULE.finditer(node.text or ""))
    drawn, points, runs = total(root, _structure_own, _structure_edges(index_ids(root)), 3)
    return Structure(elements, characters, drawn, max(points, written), runs, longest, rules * elements)


def check_structure(root: etree._Element, limits: Limits = DEFAULT_LIMITS) -> Structure:
    """Raise ``TooComplexError`` for a document over the structural bounds of ``limits``; return what was counted."""
    found = measure_structure(root)
    _refuse(found.elements, limits.max_elements, "has {n} elements; more than {limit} cannot be converted")
    _refuse(found.drawn, limits.max_drawn, "draws more than {limit} shapes (counting what <use> repeats); that cannot be converted")
    _refuse(found.path_cost, limits.max_path_cost, "draws paths of too many points (more than {limit}, a curve counting for fifteen, <use> repeating)")
    _refuse(found.longest_text, limits.max_text_runs_per_text, "has a text of more than {limit} tspans or listed positions")
    _refuse(found.text_runs, limits.max_text_runs, "has more than {limit} tspans or listed positions in its texts")
    _refuse(found.characters, limits.max_text_characters, "has more than {limit} characters of text")
    _refuse(found.style_work, limits.max_style_work, "has too many style rules for its number of elements")
    return found


def check_drawn(root: etree._Element, limits: Limits = DEFAULT_LIMITS) -> int:
    """Refuse a prepared document that draws more than ``limits.max_drawn`` shapes (texts are split into several by then)."""
    drawn = total(root, _structure_own, _structure_edges(index_ids(root)), 3)[0]
    _refuse(drawn, limits.max_drawn, "draws more than {limit} shapes and pieces of text; that cannot be converted")
    return drawn


def _refuse(count: int, limit: int, message: str) -> None:
    if count > limit:
        raise TooComplexError("the SVG " + message.format(n=count if count < CAP else "countless", limit=limit))


def _stops(root: etree._Element, ids: Dict[str, etree._Element]) -> Dict[etree._Element, int]:
    """The number of stops every gradient ends up with: its own, or those of the gradient its ``href`` chain leads to."""
    found: Dict[etree._Element, int] = {}
    for gradient in root.iter(tag("linearGradient"), tag("radialGradient")):
        chain: List[etree._Element] = []
        seen: Set[etree._Element] = set()
        node: Optional[etree._Element] = gradient
        count = 0
        while node is not None and node not in seen and local(node) in ("linearGradient", "radialGradient"):
            if node in found:
                count = found[node]
                break
            seen.add(node)
            chain.append(node)
            count = sum(1 for child in node if child.tag == tag("stop"))
            if count:
                break
            node = href_target(node, ids)
        for member in chain:
            found[member] = count
    return found


def _filter_cost(node: etree._Element, ids: Dict[str, etree._Element]) -> int:
    """The primitives of a filter (its ``href`` chain included), a blur weighted by its radius."""
    cost, seen = 0, set()
    current: Optional[etree._Element] = node
    while current is not None and current not in seen and local(current) == "filter":
        seen.add(current)
        for primitive in current.iter():
            if not isinstance(primitive.tag, str) or primitive is current:
                continue
            name = local(primitive)
            cost += PRIMITIVE_COST.get(name, 1)
            if name in ("feGaussianBlur", "feDropShadow"):
                radius = max((float(number) for number in NUMBER.findall(primitive.get("stdDeviation") or "0")[:2]), default=0.0)
                cost += int(min(radius, 1e6) / BLUR_UNIT)
        current = href_target(current, ids)
    return cost


CONTAINED = (1, 1, 1, 1)   # drawn where it stands (a child, the target of a use): every count carries over
REFERENCE = (0, 1, 1, 1)   # drawn on behalf of a shape (a clip path, mask, pattern): no shape of its own on the slide


class _Graph:
    """What every element draws once its references are followed: (shapes, shapes with referenced content, filter cost)."""

    def __init__(self, root: etree._Element) -> None:
        self.ids = index_ids(root)
        self.stops = _stops(root, self.ids)
        self._inherited = self._inheritance(root)
        self._filters: Dict[etree._Element, int] = {}

    def _inheritance(self, root: etree._Element) -> Dict[etree._Element, Tuple[Optional[str], ...]]:
        """For every drawn shape the paint and marker properties in force (its own or the nearest ancestor's).

        A shape that is drawn through ``<use>`` also inherits from where it is used; when it sets nothing itself it
        is given, for each property, the costliest value found on any ``<use>`` (an upper bound).
        """
        found: Dict[etree._Element, Tuple[Optional[str], ...]] = {}
        at_use: List[Tuple[Optional[str], ...]] = []
        stack: List[Tuple[etree._Element, Tuple[Optional[str], ...]]] = [(root, (None,) * len(INHERITED))]
        while stack:
            node, inherited = stack.pop()
            values = tuple(node.get(name, inherited[i]) for i, name in enumerate(INHERITED))
            name = local(node)
            if name in DRAWN:
                found[node] = values
                continue
            if name == "use":
                at_use.append(values)
            stack.extend((child, values) for child in node if isinstance(child.tag, str))
        worst: List[Optional[str]] = []
        for i in range(len(INHERITED)):
            options = {values[i] for values in at_use if values[i]}
            worst.append(max(options, key=lambda value: self._weight(value), default=None))
        return {node: tuple(value if value is not None else worst[i] for i, value in enumerate(values))
                for node, values in found.items()}

    def _weight(self, value: Optional[str]) -> int:
        target = url_target(value, self.ids)
        if target is None:
            return 0
        return self.stops.get(target, 0) + sum(1 for _ in target.iter())

    def own(self, node: etree._Element) -> Tuple[int, int, int, int]:
        name = local(node)
        drawn = 1 if name in DRAWN or name == "use" else 0
        filtered = url_target(node.get("filter"), self.ids)
        cost = self.filter_cost(filtered) if filtered is not None else 0
        behind = 0
        if name in DRAWN:
            for value in self._inherited.get(node, ())[:len(PAINTS)]:
                paint = url_target(value, self.ids)
                if paint is not None:
                    behind += self.stops.get(paint, 0)
        return (drawn, drawn, cost, behind)

    def filter_cost(self, node: etree._Element) -> int:
        """The cost of applying a filter once (0 for anything that is not a filter)."""
        if node not in self._filters:
            self._filters[node] = _filter_cost(node, self.ids)
        return self._filters[node]

    def edges(self, node: etree._Element) -> Sequence[Edge]:
        name = local(node)
        found: List[Edge] = []
        for prop in ("clip-path", "mask"):
            target = url_target(node.get(prop), self.ids)
            if target is not None and local(target) in ("clipPath", "mask"):
                found.append((target, REFERENCE))
        if name in DRAWN:
            values = self._inherited.get(node, ())
            for value in values[:len(PAINTS)]:
                target = url_target(value, self.ids)
                if target is not None and local(target) == "pattern":
                    found.append((target, REFERENCE))
            vertices = path_points(node)
            for value, times in zip(values[len(PAINTS):], (1, vertices, 1)):
                target = url_target(value, self.ids)
                if target is not None and local(target) == "marker" and name in ("path", "line", "polyline", "polygon"):
                    found.append((target, (0, times, times, times)))
            return found
        if name == "use":
            target = href_target(node, self.ids)
            if target is not None:
                found.append((target, CONTAINED))
            return found
        if name == "pattern" and not contents(node):
            target = href_target(node, self.ids)  # a pattern without content takes that of the one it refers to
            if target is not None and local(target) == "pattern":
                found.append((target, REFERENCE))
            return found
        if name in NOT_RENDERED and name not in REFERENCED_CONTENT:
            return found
        found.extend((child, CONTAINED) for child in (contents(node) if name in REFERENCED_CONTENT else children(node)))
        return found


def _unresolved_css(root: etree._Element) -> str:
    """The style rules ``css.inline_css`` left in the sheets (selectors it does not resolve): svg2ooxml may still apply them."""
    return "\n".join(sheet.text or "" for sheet in root.iter(tag("style")))


def measure_references(root: etree._Element) -> References:
    """Count what the shapes of a document refer to (see ``References``); CSS must be resolved into attributes.

    What a style rule left unresolved refers to is counted as if every shape referred to it.
    """
    graph = _Graph(root)
    memo: Dict[etree._Element, Tuple[int, ...]] = {}
    drawn, work, filters, behind = total(root, graph.own, graph.edges, 4, memo)
    stop_work = sum(graph.stops.values()) + behind
    for name in set(URL.findall(_unresolved_css(root))):
        target = graph.ids.get(name)
        if target is None:
            continue
        _, inside, filtered, stops = total(target, graph.own, graph.edges, 4, memo)
        work = min(CAP, work + drawn * inside)
        filters = min(CAP, filters + drawn * (filtered + graph.filter_cost(target)))
        stop_work = min(CAP, stop_work + drawn * (stops + graph.stops.get(target, 0)))
    servers = sum(1 for _ in root.iter(tag("linearGradient"), tag("radialGradient"), tag("pattern")))
    return References(servers, max(graph.stops.values(), default=0), stop_work, max(0, work - drawn), filters)


def check_references(root: etree._Element, limits: Limits = DEFAULT_LIMITS) -> References:
    """Raise ``TooComplexError`` for a document whose references ask for too much; return what was counted."""
    found = measure_references(root)
    _refuse(found.paint_servers, limits.max_paint_servers, "defines more than {limit} gradients and patterns")
    _refuse(found.most_stops, limits.max_stops, "has a gradient of more than {limit} stops")
    _refuse(found.stop_work, limits.max_stop_work, "has gradients of more than {limit} stops in all (counting every shape that uses one)")
    _refuse(found.reference_work, limits.max_reference_work,
            "repeats the content of its clip paths, masks, patterns and markers more than {limit} times in all")
    _refuse(found.filter_work, limits.max_filter_work, "applies more filter effects than can be converted")
    return found

"""Work out, for every shape painted with a gradient, the DrawingML fill that draws it; applied after conversion.

svg2ooxml writes a gradient with its stops as they stand and an angle (or, for a radial gradient, an inset
rectangle) taken from the vector alone. That is right only for a bounding-box gradient whose vector spans the
box along an axis. It ignores ``gradientTransform``, ``spreadMethod``, a user-space vector shorter or longer than
the shape, the aspect of the box, and the centre, radius and focal point of a radial gradient.

Here each such paint is computed from the SVG rules (``gradient_defs``, ``gradient_fill``) in the shape's final
position - which needs the shape's outline and every transform above it, ``<use>`` included - and kept as a
*plan*: the XML of the fill. The shape is tagged through its ``<title>`` (svg2ooxml copies it into the shape's
description), and ``paint_fixes.apply_paint_plans`` swaps the fill of the tagged shape for the planned one.
A gradient that comes to one colour (no room to vary, one stop, a zero-length vector) is written on the shape
as that colour straight away; one without stops, or a bounding-box gradient on a shape without area, paints
nothing, as in a browser.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Dict, Hashable, List, Optional, Tuple

from lxml import etree

from .cost import index_ids, local
from .geometry import IDENTITY, Matrix, apply, multiply, parse_transform, tag
from .gradient_defs import GradientDef, resolve_gradient
from .gradient_fill import linear_xml, radial_xml
from .lengths import fmt_number, to_user_units
from .outline import box_of, outline_of
from .paint_values import URL, parse_opacity
from .render_walk import Walker

logger = logging.getLogger(__name__)
PAINT_TAG = "s2p-pt"
TAGGED = re.compile(rf"{PAINT_TAG}:(\d+)")
SHAPES = frozenset("rect circle ellipse line polyline polygon path".split())
SLOTS = ("fill", "stroke")
MAX_COPIED = 20_000
SOLID = re.compile(r'^<a:solidFill><a:srgbClr val="([0-9A-F]{6})">(?:<a:alpha val="(\d+)"/>)?</a:srgbClr></a:solidFill>$')


@dataclass(frozen=True)
class PaintPlan:
    """The DrawingML fills of one tagged shape (None: leave what the converter wrote)."""

    fill: Optional[str] = None
    stroke: Optional[str] = None


@dataclass(frozen=True)
class GradientStats:
    """What ``plan_gradients`` found."""

    plans: Tuple[PaintPlan, ...] = ()
    planned: int = 0       # gradient paints computed for their shape
    approximate: int = 0   # of those, radial gradients DrawingML cannot draw exactly (elliptical, or with a focal point)
    flattened: int = 0     # gradient paints that come to one colour or to nothing, written as such
    targets_copied: int = 0


def _uses_gradient(node: etree._Element) -> bool:
    return any((node.get(slot) or "").startswith("url(") for slot in SLOTS)


class _Planner:
    """The callbacks of the walk: the context is the transform from an element's parent space to the document's."""

    def __init__(self, root: etree._Element) -> None:
        self.ids = index_ids(root)
        self.definitions: Dict[etree._Element, Optional[GradientDef]] = {}
        self.plans: List[PaintPlan] = []
        self.by_shape: Dict[etree._Element, int] = {}
        self.planned = self.approximate = self.flattened = 0
        self._sensitive = {holder for node in root.iter(*(tag(name) for name in SHAPES)) if _uses_gradient(node)
                           for holder in (node, *node.iterancestors())}

    def key(self, node: etree._Element, matrix: Optional[Matrix]) -> Hashable:
        if node not in self._sensitive or matrix is None:
            return None  # nothing below depends on where it is drawn
        return tuple(round(value, 6) for value in matrix[:4])

    def enter(self, node: etree._Element, matrix: Optional[Matrix]) -> Optional[Matrix]:
        name = local(node)
        if matrix is None:
            return None
        own = multiply(matrix, parse_transform(node.get("transform")))
        if name in SHAPES:
            if _uses_gradient(node):
                self._plan(node, own)
            return None
        if name == "use":
            x, y = (to_user_units(node, node.get(key), axis) or 0.0 if node.get(key) else 0.0 for key, axis in (("x", "x"), ("y", "y")))
            return multiply(own, (1.0, 0.0, 0.0, 1.0, x, y))
        if name in ("svg", "symbol") and node.getparent() is not None and (node.get("viewBox") or node.get("x") or node.get("y")):
            return None  # a viewport of its own: its content is left to the converter
        return own if name in ("g", "a", "switch", "svg", "symbol") else None

    def _definition(self, value: str) -> Optional[GradientDef]:
        match = URL.match(value)
        target = self.ids.get(match.group(2)) if match else None
        if target is None:
            return None
        if target not in self.definitions:
            self.definitions[target] = resolve_gradient(target, self.ids)
        return self.definitions[target]

    def _plan(self, node: etree._Element, matrix: Matrix) -> None:
        points = [point for subpath in outline_of(node) for point in subpath.points()]
        local_box = box_of(points)
        doc_box = box_of([apply(matrix, x, y) for x, y in points])
        found: Dict[str, str] = {}
        for slot in SLOTS:
            definition = self._definition(node.get(slot) or "")
            if definition is None:
                continue
            try:
                xml = self._paint(node, slot, definition, matrix, local_box, doc_box)
            except (ArithmeticError, ValueError) as error:  # numbers no float holds: the converter's own fill stays, and is reported
                logger.warning("gradient %s of a %s could not be computed (%r); left as the converter draws it", slot, local(node), error)
                self.approximate += 1
                continue
            if xml is not None:
                found[slot] = xml
        if found:
            self.planned += len(found)
            index = self.by_shape.get(node)
            if index is None:
                self.by_shape[node] = len(self.plans)
                self.plans.append(PaintPlan(found.get("fill"), found.get("stroke")))

    def _paint(self, node: etree._Element, slot: str, definition: GradientDef, matrix: Matrix,  # noqa: PLR0913, PLR0917
               local_box: Optional[Tuple[float, float, float, float]], doc_box: Optional[Tuple[float, float, float, float]]) -> Optional[str]:
        """The fill XML for one paint of a shape; None when the paint was settled on the shape itself (or is left alone)."""
        geometry = definition.geometry(node)
        if local_box is None or doc_box is None or geometry is None:
            return None
        if not definition.stops or not definition.paints or (definition.bbox_units and (local_box[2] <= 0 or local_box[3] <= 0)):
            self._flatten(node, slot, None, 1.0)
            return None
        to_shape = definition.transform
        if definition.bbox_units:
            to_shape = multiply((local_box[2], 0.0, 0.0, local_box[3], local_box[0], local_box[1]), to_shape)
        alpha = _opacity(node, f"{slot}-opacity") * _opacity(node, "opacity")
        stops = definition.stops if len(definition.stops) > 1 else definition.stops * 2
        if definition.kind == "linear":
            xml, exact = linear_xml(geometry, multiply(matrix, to_shape), doc_box, stops, definition.spread, 1.0), True
        else:
            xml, exact = radial_xml(geometry, multiply(matrix, to_shape), doc_box, stops, definition.spread, 1.0)
        solid = SOLID.match(xml)
        if solid:
            self._flatten(node, slot, "#" + solid.group(1).lower(), int(solid.group(2) or 100_000) / 100_000)
            return None
        self.approximate += not exact
        return xml if alpha >= 1.0 - 1e-9 else _with_alpha(xml, alpha)

    def _flatten(self, node: etree._Element, slot: str, colour: Optional[str], alpha: float) -> None:
        """Write a gradient that does not vary over the shape as a plain colour (or as nothing) on the shape."""
        self.flattened += 1
        if colour is None or alpha <= 0:
            node.set(slot, "none")
            return
        node.set(slot, colour)
        own = parse_opacity(node.get(f"{slot}-opacity")) if node.get(f"{slot}-opacity") else None
        total = alpha * (1.0 if own is None else own)
        if total < 1.0 - 1e-9:
            node.set(f"{slot}-opacity", fmt_number(round(total, 6)))


def _opacity(node: etree._Element, name: str) -> float:
    """An opacity attribute of a shape as a number; 1 when it is absent or not an opacity (0 is 0)."""
    value = parse_opacity(node.get(name)) if node.get(name) is not None else None
    return 1.0 if value is None else value


def _with_alpha(xml: str, alpha: float) -> str:
    """Fill XML with every stop's opacity multiplied by ``alpha``."""
    def stop(match: "re.Match[str]") -> str:
        own = int(match.group(2)) / 100_000 if match.group(2) else 1.0
        return f'<a:srgbClr val="{match.group(1)}"><a:alpha val="{round(own * alpha * 100_000)}"/></a:srgbClr>'
    return re.sub(r'<a:srgbClr val="([0-9A-F]{6})">(?:<a:alpha val="(\d+)"/>)?</a:srgbClr>', stop, xml)


def plan_gradients(root: etree._Element) -> GradientStats:
    """Compute the fill of every gradient-painted shape and tag the shapes; run after the transforms are final and the marked lines are tagged."""
    if not any(_uses_gradient(node) for node in root.iter(*(tag(name) for name in SHAPES))):
        return GradientStats()
    planner = _Planner(root)
    walker: Walker[Optional[Matrix]] = Walker(root, planner.enter, planner.key, MAX_COPIED)
    walker.descend(root, IDENTITY)
    walker.drain()
    for node, index in planner.by_shape.items():
        title = node.find(tag("title"))
        if title is None:
            title = etree.Element(tag("title"))
            node.insert(0, title)
            title.text = f"{PAINT_TAG}:{index}"
        else:
            title.text = f"{title.text or ''} {PAINT_TAG}:{index}".strip()
    return GradientStats(tuple(planner.plans), planner.planned, planner.approximate, planner.flattened, walker.copied)

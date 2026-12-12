"""Draw the markers a native line end cannot stand for as ordinary shapes, where SVG puts them.

PowerPoint has line ends: a standard head in the line's colour, its tip (or, for a dot, its middle) on the end of
the line, turned along it. ``slide_fixes`` turns the marker outlines svg2ooxml draws into such ends. That is right
for an end marker with ``orient="auto"`` (or a start marker with ``auto-start-reverse``) on an open line whose
content is opaque, plainly painted, sits on the reference point and is about as large as a native head can be. Every other marker - on a vertex in the
middle, on a closed outline, with a fixed angle, a start marker that follows the line, content away from the
reference point, translucent or with an outline of its own - is written here as a group holding a copy of the
marker's content, transformed as SVG says:

    translate(vertex) rotate(angle) scale(stroke width) translate(-reference) fit(viewBox -> viewport)

and the marker property is taken off the shape. Content cut by the marker's viewport is cut geometrically.
The line and the copies drawn for it are put into one group, where the line stood: on the slide a student moves an
arrow as one thing (``paint_fixes.name_marker_groups`` names the group).
"""
from __future__ import annotations

import copy
import logging
import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from lxml import etree

from .complexity import TooComplexError
from .copy_allowance import BitmapAllowance
from .cost import index_ids, local
from .geometry import Matrix, element_matrix, format_matrix, linear_scale, multiply, parse_transform, tag
from .lengths import fmt_number, to_user_units
from .marker_defs import (
    SHAPES,
    ContentShape,
    MarkerDef,
    apply,
    bounds,
    clip_polygon,
    clip_polyline,
    content_shapes,
    hidden,
    native_kind,
    outside,
    read_marker,
)
from .outline import Piece, Point, Subpath, outline_of
from .paint_values import parse_colour
from .stroke_geometry import root_matrix

logger = logging.getLogger(__name__)
SLOTS = ("marker-start", "marker-mid", "marker-end")
MARKED = frozenset(("line", "path", "polyline", "polygon"))
NOT_DRAWN = frozenset(["defs", "symbol", "clipPath", "mask", "marker", "pattern"])
MAX_INSTANCES = 8000     # marker copies written per document; more is refused. Measured: 8,000 on one line 11 s / 380 MB, 6,000 on 3,000 lines 15 s / 470 MB
GROUP_MARK = "data-s2p-heads"  # on a line grouped with its copies: "a" (copies on its ends only) or "m" (elsewhere too); read by ``markers``
NEAR_TIE_PX = 0.25       # page pixels a measure may be past its allowance and still count as within it
TIP_REACH = 1.0          # stroke widths the tip of a native head may be away from where SVG has it
MIDDLE_REACH = 0.5       # the same for the middle of the content (a dot or diamond sits on the end with its middle)
SIDE_REACH = 0.25        # stroke widths the content may be off the line sideways
TIP_REACH_PX, SIDE_REACH_PX = 3.0, 1.0  # page pixels that are allowed in any case (thin lines)
MIN_HEAD_LINE_PX = 96.0 / 72.0 * 2.0   # PowerPoint sizes the head of a thinner line as if the line were 2 pt
SMALLEST_HEAD, LARGEST_HEAD = 2.0, 5.0  # native head sizes in line widths (small, large)
SIZE_SLACK = (0.75, 1.35)               # how far the nearest native size may be off before the marker is drawn instead
OPAQUE = 0.999
PAINT_COPIED = ("fill", "fill-opacity", "fill-rule", "stroke", "stroke-width", "stroke-opacity", "stroke-linecap", "stroke-linejoin",
                "stroke-miterlimit", "stroke-dasharray", "stroke-dashoffset", "opacity")


@dataclass(frozen=True)
class MarkerStats:
    """What ``draw_markers`` did."""

    drawn: int = 0      # marker copies written as shapes
    shapes: int = 0     # the shapes those copies hold
    grouped: int = 0    # lines put into a group with their copies
    dropped: int = 0    # marker properties removed because the marker draws nothing (no size, hidden or no content)


@dataclass(frozen=True)
class Vertex:
    """A vertex of an outline with the directions of the segments that meet there (unit vectors; None at a free end)."""

    point: Point
    incoming: Optional[Point]
    outgoing: Optional[Point]

    def angle(self) -> float:
        """The direction ``orient="auto"`` gives a marker here, in degrees: halfway between the two segments' directions.

        As Chromium computes it: the incoming direction turned by half the turn the outline makes there; an outline
        that turns straight back gets the perpendicular on its left (checked against Chromium's picture).
        """
        if self.incoming is None and self.outgoing is None:
            return 0.0
        first, second = self.incoming or self.outgoing, self.outgoing or self.incoming
        assert first is not None and second is not None
        before, after = math.degrees(math.atan2(first[1], first[0])), math.degrees(math.atan2(second[1], second[0]))
        turn = (after - before + 180.0) % 360.0 - 180.0   # -180 <= turn < 180: straight back counts as a turn to the left
        if abs(turn + 180.0) < 1e-6:
            turn = -180.0
        return before + turn / 2.0


def _segments(subpath: Subpath) -> List[List[Piece]]:
    """The pieces of a subpath grouped into path segments (an arc is one segment of several pieces)."""
    groups: List[List[Piece]] = []
    for piece in subpath.pieces:
        if piece.continues and groups:
            groups[-1].append(piece)
        else:
            groups.append([piece])
    return groups


def _directions(groups: Sequence[Sequence[Piece]]) -> List[Tuple[Optional[Point], Optional[Point]]]:
    """Start and end direction of every segment; a segment of no length takes those of its neighbours."""
    found: List[Tuple[Optional[Point], Optional[Point]]] = []
    for group in groups:
        start = next((d for piece in group if (d := piece.direction(False)) is not None), None)
        end = next((d for piece in reversed(group) if (d := piece.direction(True)) is not None), None)
        found.append((start, end))
    for index, (start, end) in enumerate(found):
        if start is None:
            before = next((found[i][1] for i in range(index - 1, -1, -1) if found[i][1] is not None), None)
            after = next((found[i][0] for i in range(index + 1, len(found)) if found[i][0] is not None), None)
            found[index] = (before or after, before or after)
    return found


def vertices(subpaths: Sequence[Subpath]) -> List[Vertex]:
    """Every vertex of an outline in drawing order (the closing point of a closed subpath is a vertex of its own)."""
    found: List[Vertex] = []
    for subpath in subpaths:
        groups = _segments(subpath)
        directions = _directions(groups)
        points = [subpath.start] + [group[-1].end for group in groups]
        for index, point in enumerate(points):
            incoming = directions[index - 1][1] if index > 0 else None
            outgoing = directions[index][0] if index < len(groups) else None
            if subpath.closed and groups:
                incoming = incoming if index > 0 else directions[-1][1]
                outgoing = outgoing if index < len(groups) else directions[0][0]
            found.append(Vertex(point, incoming, outgoing))
    return found


def _opaque(node: etree._Element, names: Sequence[str]) -> bool:
    try:
        return all(float(node.get(name) or 1.0) >= OPAQUE for name in names)
    except ValueError:
        return False


def _plain(shape: ContentShape, line: etree._Element) -> bool:
    """Whether a native head can stand for this content shape: one opaque flat colour, fill or outline, and that the colour of the line.

    A native line end always has its line's colour. (The outline svg2ooxml draws for a head of another colour would
    stay a shape of its own, turned along the chord of a curved line instead of its end: such a head is drawn here.)
    """
    node = shape.node
    fill, stroke = _paint(node, "fill", line), _paint(node, "stroke", line)
    if fill.startswith("url(") or stroke.startswith("url(") or (fill != "none" and stroke != "none"):
        return False
    own, of_line = parse_colour(stroke if fill == "none" else fill), parse_colour(line.get("stroke"))
    if own is None or of_line is None or own[0] != of_line[0]:
        return False
    return _opaque(node, ("opacity", "fill-opacity", "stroke-opacity")) and (node.get("stroke-dasharray") or "none") == "none"


def _paint(node: etree._Element, name: str, line: etree._Element) -> str:
    """A paint of marker content with the context paints replaced by the marked shape's."""
    value = (node.get(name) or ("#000000" if name == "fill" else "none")).strip()
    if value in ("context-fill", "context-stroke"):
        return (line.get(value[8:]) or ("#000000" if value == "context-fill" else "none")).strip()
    return value


class _Marked:
    """One marked shape: decides slot by slot between the native end and a drawn copy."""

    def __init__(self, shape: etree._Element, markers: Dict[str, MarkerDef], page_scale: float,
                 contents: Dict[etree._Element, Tuple[List[ContentShape], bool]]) -> None:
        self.shape = shape
        self.contents = contents  # the content shapes of every marker read so far: the same for every shape that carries it
        self.page_scale = page_scale or 1.0  # page pixels per user unit of the shape
        self.markers = markers
        self.width = self._stroke_width()
        self.subpaths = outline_of(shape)
        self.vertices = vertices(self.subpaths)
        self.copies: List[etree._Element] = []
        self.dropped = 0
        self.between = False  # whether a copy stands anywhere but on a free end of the line

    def _stroke_width(self) -> float:
        value = to_user_units(self.shape, self.shape.get("stroke-width") or "1", "xy")
        return value if value is not None and value >= 0 else 1.0

    def _round(self, marker: MarkerDef, shapes: Sequence[ContentShape]) -> bool:
        """Whether the content looks the same at every angle: whole circles about the reference point (a dot, a ring)."""
        (a, _, _, d, _, _) = marker.fit
        if not shapes or not math.isclose(abs(a), abs(d), rel_tol=1e-9):
            return False
        unit = self.width if marker.stroke_units else 1.0
        reach = max(SIDE_REACH * self.width, SIDE_REACH_PX / self.page_scale) + NEAR_TIE_PX / self.page_scale
        clip = marker.content_clip() if marker.clips else None
        for shape in shapes:
            node, (ma, mb, mc, md, _, _) = shape.node, shape.matrix
            radii = (node.get("r"),) * 2 if local(node) == "circle" else (node.get("rx"), node.get("ry")) if local(node) == "ellipse" else (None, None)
            lengths = [to_user_units(node, radius, "xy") if radius else None for radius in radii]
            if None in lengths or not math.isclose(lengths[0], lengths[1], rel_tol=1e-9) or lengths[0] <= 0:
                return False
            turned = math.isclose(ma, md, abs_tol=1e-9) and math.isclose(mb, -mc, abs_tol=1e-9)
            mirrored = math.isclose(ma, -md, abs_tol=1e-9) and math.isclose(mb, mc, abs_tol=1e-9)
            box = bounds([shape], None)
            if not (turned or mirrored) or box is None or (clip is not None and outside(shape, clip)):
                return False
            centre = apply(marker.fit, (box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
            if math.hypot(centre[0] - marker.reference[0], centre[1] - marker.reference[1]) * unit > reach:
                return False
        return True

    def _native(self, slot: str, marker: MarkerDef, shapes: Sequence[ContentShape], simple: bool) -> bool:
        """Whether the converter's outline for this slot may become (or stay beside) a native line end."""
        if slot == "marker-mid" or not simple or len(self.subpaths) != 1 or self.subpaths[0].closed or len(self.vertices) < 2:
            return False
        if (marker.angle is not None or (slot == "marker-start" and not marker.reverse_start)) and not self._round(marker, shapes):
            return False  # a native end follows the line and points out of it; only a dot does not care
        if (self.shape.get("stroke") or "none") == "none":
            return False  # no line, no line end
        if any(hidden(child) for child in marker.node.iter() if isinstance(child.tag, str)):
            return False
        if len(shapes) != 1 or not _plain(shapes[0], self.shape) or self.width <= 0 or native_kind(shapes[0], marker.fit) is None:
            return False  # the slide fixes turn one outline of a standard head into a line end
        box = bounds(shapes, marker.content_clip() if marker.clips else None)
        if box is None:
            return False
        unit = self.width if marker.stroke_units else 1.0
        (a, _, _, d, e, f) = marker.fit
        tip = (max(box[0] * a, box[2] * a) + e - marker.reference[0]) * unit
        middle = ((box[0] + box[2]) / 2 * a + e - marker.reference[0]) * unit
        side = ((box[1] + box[3]) / 2 * d + f - marker.reference[1]) * unit
        tie = NEAR_TIE_PX / self.page_scale  # a hair past an allowance is no reason to give up the native end
        along = max(TIP_REACH * self.width, TIP_REACH_PX / self.page_scale) + tie
        if abs(side) > max(SIDE_REACH * self.width, SIDE_REACH_PX / self.page_scale) + tie:
            return False
        if abs(tip) > along and abs(middle) > MIDDLE_REACH * self.width + tie:
            return False
        sizing = max(self.width, MIN_HEAD_LINE_PX / self.page_scale)  # a native head is sized by its line, of at least 2 pt
        sizes = (abs((box[2] - box[0]) * a) * unit, abs((box[3] - box[1]) * d) * unit)
        return all(SMALLEST_HEAD * SIZE_SLACK[0] * sizing - tie <= size <= LARGEST_HEAD * SIZE_SLACK[1] * sizing + tie for size in sizes)

    def _copy(self, marker: MarkerDef, vertex: Vertex, angle: float, shapes: Sequence[ContentShape], simple: bool) -> Optional[etree._Element]:
        """The group that draws one marker at one vertex, in the coordinates of the marked shape's parent."""
        unit = self.width if marker.stroke_units else 1.0
        turn = math.radians(angle)
        cos, sin = math.cos(turn) * unit, math.sin(turn) * unit
        placed: Matrix = (cos, sin, -sin, cos, vertex.point[0], vertex.point[1])
        matrix = multiply(placed, multiply((1.0, 0.0, 0.0, 1.0, -marker.reference[0], -marker.reference[1]), marker.fit))
        matrix = multiply(parse_transform(self.shape.get("transform")), matrix)
        group = etree.Element(tag("g"), {"transform": format_matrix(matrix)})
        clip = marker.content_clip() if marker.clips else None
        if clip is not None and simple and any(outside(shape, clip) for shape in shapes):
            for shape in shapes:
                group.extend(self._cut(shape, clip))
        else:
            for child in marker.node:
                if isinstance(child.tag, str) and local(child) not in ("title", "desc", "metadata") and not hidden(child):
                    group.append(copy.deepcopy(child))
        for node in list(group.iter()):
            if not isinstance(node.tag, str):
                continue
            if node is not group and hidden(node):
                node.getparent().remove(node)
                continue
            node.attrib.pop("id", None)
            node.tail = None
            if local(node) in SHAPES:
                self._finish(node)
        return group if len(group) else None

    def _finish(self, node: etree._Element) -> None:
        """Context paints and the opacity of the marked shape on one copied content shape."""
        for name in ("fill", "stroke"):
            node.set(name, _paint(node, name, self.shape))
        try:
            opacity = float(self.shape.get("opacity") or 1.0) * float(node.get("opacity") or 1.0)
        except ValueError:
            opacity = 1.0
        if opacity < OPAQUE:
            node.set("opacity", fmt_number(round(opacity, 6)))

    @staticmethod
    def _cut(shape: ContentShape, clip: Tuple[float, float, float, float]) -> List[etree._Element]:
        """A content shape cut to the marker's viewport: its fill as a polygon, its outline as the runs left inside."""
        node, pieces = shape.node, []
        paint: Dict[str, str] = {name: value for name in PAINT_COPIED if (value := node.get(name)) is not None}
        polylines = shape.polylines()
        if (node.get("fill") or "#000000") != "none":
            cut = [clip_polygon(points, clip) for points, _ in polylines]
            data = " ".join("M" + " L".join(f"{fmt_number(x)} {fmt_number(y)}" for x, y in points) + " Z" for points in cut if len(points) > 2)
            if data:
                pieces.append(etree.Element(tag("path"), {**paint, "d": data, "stroke": "none"}))
        if (node.get("stroke") or "none") != "none":
            runs = [run for points, closed in polylines for run in clip_polyline([*points, points[0]] if closed else points, clip)]
            data = " ".join("M" + " L".join(f"{fmt_number(x)} {fmt_number(y)}" for x, y in run) for run in runs)
            if data:
                pieces.append(etree.Element(tag("path"), {**paint, "d": data, "fill": "none"}))
        return pieces

    def resolve(self, budget: int, bitmaps: BitmapAllowance) -> int:
        """Decide every slot of the shape; returns the copies written (they are in ``self.copies``)."""
        last = len(self.vertices) - 1
        for slot in SLOTS:
            marker = self.markers.get(slot)
            if marker is None:
                continue
            if marker.node not in self.contents:
                self.contents[marker.node] = content_shapes(marker.node)
            shapes, simple = self.contents[marker.node]
            if not marker.drawn or not self.vertices or (simple and not shapes) or (marker.stroke_units and self.width <= 0):
                self.shape.attrib.pop(slot, None)
                self.dropped += 1
                continue
            if self._native(slot, marker, shapes, simple):
                continue
            places = {"marker-start": [0], "marker-end": [last], "marker-mid": list(range(1, last))}[slot]
            if len(places) > budget - len(self.copies):
                raise TooComplexError(f"the SVG draws more than {MAX_INSTANCES} markers; that cannot be converted")
            if not bitmaps.take(marker.node, len(places)):
                logger.warning("markers left to the converter: their copies hold too many bitmaps")
                continue
            self.between = self.between or slot == "marker-mid" or any(subpath.closed for subpath in self.subpaths)
            for index in places:
                vertex = self.vertices[index]
                angle = marker.angle if marker.angle is not None else vertex.angle() + (180.0 if marker.reverse_start and slot == "marker-start" else 0.0)
                group = self._copy(marker, vertex, angle, shapes, simple)
                if group is not None:
                    self.copies.append(group)
            self.shape.attrib.pop(slot, None)
        return len(self.copies)


def draw_markers(root: etree._Element) -> MarkerStats:
    """Write every marker a native line end cannot stand for as shapes after its line. See the module text."""
    ids = index_ids(root)
    definitions: Dict[etree._Element, MarkerDef] = {}
    contents: Dict[etree._Element, Tuple[List[ContentShape], bool]] = {}
    page = root_matrix(root)
    drawn = dropped = pieces = grouped = 0
    bitmaps = BitmapAllowance()
    for shape in list(root.iter(*(tag(name) for name in MARKED))):
        if any(local(ancestor) in NOT_DRAWN for ancestor in shape.iterancestors()):
            continue
        markers: Dict[str, MarkerDef] = {}
        for slot in SLOTS:
            value = (shape.get(slot) or "none").strip()
            target = ids.get(value[5:-1].strip("'\" ")) if value.startswith("url(#") and value.endswith(")") else None
            if target is not None and local(target) == "marker":
                markers[slot] = definitions.setdefault(target, read_marker(target))
        if not markers:
            continue
        marked = _Marked(shape, markers, linear_scale(multiply(page, element_matrix(shape))), contents)
        drawn += marked.resolve(MAX_INSTANCES - drawn, bitmaps)
        dropped += marked.dropped
        if marked.copies:
            held = sum(1 for group in marked.copies for node in group.iter() if isinstance(node.tag, str) and local(node) in SHAPES)
            _group(shape, marked.copies)
            shape.set(GROUP_MARK, "m" if marked.between else "a")
            pieces, grouped = pieces + held, grouped + 1
    return MarkerStats(drawn=drawn, dropped=dropped, shapes=pieces, grouped=grouped)


def _group(shape: etree._Element, copies: Sequence[etree._Element]) -> None:
    """Put a line and its marker copies into one plain group where the line stood: the line first, the copies on top of it."""
    wrapper = etree.Element(tag("g"))
    wrapper.tail, shape.tail = shape.tail, None
    shape.addprevious(wrapper)
    wrapper.append(shape)
    wrapper.extend(copies)

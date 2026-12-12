"""What a ``<marker>`` says: its size, reference point, orientation, viewBox fitting and clip, and where its content lies.

A marker is a little viewport. Its content (in viewBox units, or marker units without a viewBox) is fitted into
``markerWidth`` x ``markerHeight`` like any viewBox (``preserveAspectRatio``), the point (refX, refY) of the content is
put on the vertex, and - unless ``overflow`` says otherwise - what leaves the viewport is cut off. The viewport is
measured in stroke widths of the marked shape unless ``markerUnits="userSpaceOnUse"``.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

from lxml import etree

from .cost import ITEM_SPLIT, local
from .geometry import IDENTITY, Matrix, apply, multiply, parse_transform
from .lengths import parse_length
from .outline import Point, outline_of

SHAPES = frozenset(["rect", "circle", "ellipse", "line", "polyline", "polygon", "path"])
CONTAINERS = frozenset(("g", "a", "switch"))
DEFAULT_SIZE = 3.0
ALIGN = {"min": 0.0, "mid": 0.5, "max": 1.0}
Rect = Tuple[float, float, float, float]  # x0, y0, x1, y1
CURVE_COMMANDS = re.compile(r"[CcSsQqTtAa]")
ROUND_ASPECT = (0.6, 1.67)   # a curved outline this near to round is an oval line end
NEAR = 0.2                   # of the size: how near a corner of a diamond is to its axis or waist


def _number(text: Optional[str], default: float) -> float:
    parsed = parse_length(text)
    return parsed[0] if parsed is not None and parsed[1] in ("", "px") and math.isfinite(parsed[0]) else default


@dataclass(frozen=True)
class MarkerDef:
    """One ``<marker>`` element, read."""

    node: etree._Element
    width: float               # markerWidth, in stroke widths or user units
    height: float
    stroke_units: bool         # markerUnits="strokeWidth" (the default)
    angle: Optional[float]     # fixed orientation in degrees; None for ``auto``
    reverse_start: bool        # orient="auto-start-reverse"
    clips: bool                # overflow hidden (the default for a marker)
    fit: Matrix                # content units -> viewport units
    reference: Point           # (refX, refY) in viewport units

    @property
    def drawn(self) -> bool:
        return self.width > 0 and self.height > 0 and self.fit[0] != 0 and self.fit[3] != 0

    def content_clip(self) -> Rect:
        """The viewport as a rectangle in content units."""
        (a, _, _, d, e, f) = self.fit
        xs, ys = sorted(((0 - e) / a, (self.width - e) / a)), sorted(((0 - f) / d, (self.height - f) / d))
        return xs[0], ys[0], xs[1], ys[1]


def _fit(node: etree._Element, width: float, height: float) -> Matrix:
    """The viewBox of a marker fitted into its viewport (``preserveAspectRatio``); the identity without a usable viewBox."""
    try:
        values = [float(part) for part in ITEM_SPLIT.split((node.get("viewBox") or "").strip()) if part]
    except ValueError:
        values = []
    if len(values) != 4:
        return IDENTITY
    x, y, w, h = values
    if w <= 0 or h <= 0:
        return (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)  # an empty viewBox disables the marker
    words = (node.get("preserveAspectRatio") or "xMidYMid meet").split()
    scale_x, scale_y = width / w, height / h
    align = words[0] if words else "xMidYMid"
    if align == "none" or len(align) != 8:
        return (scale_x, 0.0, 0.0, scale_y, -x * scale_x, -y * scale_y)
    scale = max(scale_x, scale_y) if "slice" in words[1:] else min(scale_x, scale_y)
    along_x, along_y = ALIGN.get(align[1:4].lower(), 0.5), ALIGN.get(align[5:8].lower(), 0.5)
    return (scale, 0.0, 0.0, scale, (width - w * scale) * along_x - x * scale, (height - h * scale) * along_y - y * scale)


def read_marker(node: etree._Element) -> MarkerDef:
    """Read a ``<marker>`` (attributes only: ``css`` has already written style rules as attributes)."""
    width = _number(node.get("markerWidth"), DEFAULT_SIZE)
    height = _number(node.get("markerHeight"), DEFAULT_SIZE)
    orient = (node.get("orient") or "0").strip()
    automatic = orient in ("auto", "auto-start-reverse")
    try:
        angle = None if automatic else float(orient.removesuffix("deg"))
    except ValueError:
        angle = 0.0
    fit = _fit(node, width, height)
    reference = apply(fit, _number(node.get("refX"), 0.0), _number(node.get("refY"), 0.0))
    return MarkerDef(node, width, height, (node.get("markerUnits") or "strokeWidth").strip() != "userSpaceOnUse", angle,
                     orient == "auto-start-reverse", (node.get("overflow") or "hidden").strip() not in ("visible", "auto"), fit, reference)


@dataclass(frozen=True)
class ContentShape:
    """A basic shape inside a marker with the transform that takes it to the marker's content units."""

    node: etree._Element
    matrix: Matrix
    _outline: List[Tuple[List[Point], bool]] = field(default_factory=list, compare=False, repr=False)  # worked out once: a marker is drawn many times

    def polylines(self) -> List[Tuple[List[Point], bool]]:
        """Its outline as polylines in content units, each with whether it is closed."""
        if not self._outline:
            self._outline.extend(([apply(self.matrix, x, y) for x, y in subpath.points()], subpath.closed) for subpath in outline_of(self.node))
        return self._outline


def content_shapes(marker: etree._Element) -> Tuple[List[ContentShape], bool]:
    """The basic shapes a marker draws, and whether that is all it draws (no text, image, use or nested viewport)."""
    found: List[ContentShape] = []
    simple = True
    stack: List[Tuple[etree._Element, Matrix]] = [(child, IDENTITY) for child in reversed(marker) if isinstance(child.tag, str)]
    while stack:
        node, above = stack.pop()
        name = local(node)
        if hidden(node) or name in ("title", "desc", "metadata", "style", "defs"):
            continue
        matrix = multiply(above, parse_transform(node.get("transform")))
        if name in SHAPES:
            found.append(ContentShape(node, matrix))
        elif name in CONTAINERS:
            stack.extend((child, matrix) for child in reversed(node) if isinstance(child.tag, str))
        else:
            simple = False
    return found, simple


def hidden(node: etree._Element) -> bool:
    """``display: none`` on the element itself."""
    return (node.get("display") or "").strip() == "none"


def bounds(shapes: Sequence[ContentShape], clip: Optional[Rect]) -> Optional[Rect]:
    """The box of the outlines in content units, cut to ``clip`` when given; None when nothing is left."""
    points = [point for shape in shapes for polyline, _ in shape.polylines() for point in polyline]
    if not points:
        return None
    box = (min(p[0] for p in points), min(p[1] for p in points), max(p[0] for p in points), max(p[1] for p in points))
    if clip is None:
        return box
    cut = (max(box[0], clip[0]), max(box[1], clip[1]), min(box[2], clip[2]), min(box[3], clip[3]))
    return cut if cut[0] <= cut[2] and cut[1] <= cut[3] else None


def outside(shape: ContentShape, clip: Rect, slack: float = 1e-6) -> bool:
    """Whether any point of a shape's outline lies outside the clip rectangle."""
    return any(not (clip[0] - slack <= x <= clip[2] + slack and clip[1] - slack <= y <= clip[3] + slack)
               for polyline, _ in shape.polylines() for x, y in polyline)


def clip_polygon(points: Sequence[Point], clip: Rect) -> List[Point]:
    """A polygon cut to a rectangle (Sutherland-Hodgman, one edge of the rectangle after the other)."""
    edges = ((0, clip[0], True), (0, clip[2], False), (1, clip[1], True), (1, clip[3], False))
    result = list(points)
    for axis, limit, keep_above in edges:
        if not result:
            break
        source, result = result, []
        for index, current in enumerate(source):
            previous = source[index - 1]
            inside_now = current[axis] >= limit if keep_above else current[axis] <= limit
            inside_before = previous[axis] >= limit if keep_above else previous[axis] <= limit
            if inside_now != inside_before:
                share = (limit - previous[axis]) / (current[axis] - previous[axis])
                result.append((previous[0] + (current[0] - previous[0]) * share, previous[1] + (current[1] - previous[1]) * share))
            if inside_now:
                result.append(current)
    return result


def clip_polyline(points: Sequence[Point], clip: Rect) -> List[List[Point]]:
    """An open polyline cut to a rectangle: the runs that stay inside (Liang-Barsky per segment)."""
    runs: List[List[Point]] = []
    for start, end in zip(points, points[1:], strict=False):
        low, high = 0.0, 1.0
        delta = (end[0] - start[0], end[1] - start[1])
        for axis in (0, 1):
            for limit, sign in ((clip[axis], -1.0), (clip[axis + 2], 1.0)):
                change, room = sign * delta[axis], sign * (limit - start[axis])
                if change == 0:
                    if room < 0:
                        low, high = 1.0, 0.0
                elif change < 0:
                    low = max(low, room / change)
                else:
                    high = min(high, room / change)
        if low > high:
            continue
        a = (start[0] + delta[0] * low, start[1] + delta[1] * low)
        b = (start[0] + delta[0] * high, start[1] + delta[1] * high)
        if runs and math.dist(runs[-1][-1], a) < 1e-9:
            runs[-1].append(b)
        else:
            runs.append([a, b])
    return runs



def _corners(points: Sequence[Point], tolerance: float) -> List[Point]:
    kept: List[Point] = []
    for point in points:
        if all(math.dist(point, other) > tolerance for other in kept):
            kept.append(point)
    return kept


def _convex(points: Sequence[Point]) -> bool:
    signs = set()
    for index, point in enumerate(points):
        following, after = points[(index + 1) % len(points)], points[(index + 2) % len(points)]
        cross = (following[0] - point[0]) * (after[1] - following[1]) - (following[1] - point[1]) * (after[0] - following[0])
        if abs(cross) > 1e-9:
            signs.add(cross > 0)
    return len(signs) <= 1


def native_kind(shape: ContentShape, fit: Matrix) -> Optional[str]:
    """The native line end a content shape is, as ``slide_fixes`` will read the outline svg2ooxml draws for it; None for no standard head.

    A triangle, a stealth head (four corners, one pointing inwards), a diamond (corners on the axis and on the waist),
    an open arrow (three corners, not filled) or an oval (curved, filled, nearly round). Anything else - a square, a
    bar, a star - would stay the converter's own drawing; ``marker_instances`` draws it itself instead.
    """
    node = shape.node
    name = node.tag.rpartition("}")[2]
    filled = (node.get("fill") or "#000000").strip() != "none"
    outlines = [([apply(fit, x, y) for x, y in points], closed) for points, closed in shape.polylines()]
    if len(outlines) != 1 or len(outlines[0][0]) < 3:
        return None
    points = outlines[0][0]
    width = max(p[0] for p in points) - min(p[0] for p in points)
    height = max(p[1] for p in points) - min(p[1] for p in points)
    if width <= 0 or height <= 0:
        return None
    if name in ("circle", "ellipse") or (name == "path" and CURVE_COMMANDS.search(node.get("d") or "")):
        return "oval" if filled and ROUND_ASPECT[0] < width / height < ROUND_ASPECT[1] else None
    if name not in ("path", "polygon", "polyline"):
        return None  # a rectangle or a line is written as a preset shape, which is no arrowhead outline
    corners = _corners(points, 0.02 * max(width, height))
    if not filled:
        return "arrow" if len(corners) == 3 else None
    if len(corners) == 3:
        return "triangle"
    if len(corners) != 4:
        return None
    if not _convex(corners):
        return "stealth"
    middle = ((max(p[0] for p in points) + min(p[0] for p in points)) / 2, (max(p[1] for p in points) + min(p[1] for p in points)) / 2)
    on_axis = sum(abs(p[1] - middle[1]) < NEAR * height for p in corners)
    on_waist = sum(abs(p[0] - middle[0]) < NEAR * width for p in corners)
    return "diamond" if on_axis == 2 and on_waist == 2 else None

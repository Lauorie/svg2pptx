"""The outline of a basic shape as subpaths of straight lines and cubic Béziers, in the shape's own user units.

Used wherever the geometry itself is needed and not just its box: the length of an outline (``pathLength``), the
vertices and directions markers are placed by, the box of a transformed shape, the winding of its contours.
Quadratic curves are raised to cubics exactly; an elliptical arc is cut into cubics of at most a quarter turn
(error below 0.03 % of the radius).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from lxml import etree

from .cost import local
from .lengths import to_user_units
from .path_data import Segment, parse_path, points_list

Point = Tuple[float, float]
FLATTEN_STEPS = 24  # straight pieces a curve is measured and boxed with


@dataclass(frozen=True)
class Piece:
    """One drawn segment: two points are a line, four a cubic Bézier."""

    points: Tuple[Point, ...]
    continues: bool = False  # part of the same path segment as the piece before it (an arc drawn as several cubics)

    @property
    def start(self) -> Point:
        return self.points[0]

    @property
    def end(self) -> Point:
        return self.points[-1]

    def at(self, t: float) -> Point:
        """The point at parameter ``t`` in 0..1."""
        if len(self.points) == 2:
            (x0, y0), (x1, y1) = self.points
            return x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
        u = 1.0 - t
        weights = (u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t)
        return (sum(w * p[0] for w, p in zip(weights, self.points, strict=True)),
                sum(w * p[1] for w, p in zip(weights, self.points, strict=True)))

    def flatten(self, steps: int = FLATTEN_STEPS) -> List[Point]:
        """Points along the piece after its start, the end included."""
        if len(self.points) == 2:
            return [self.end]
        return [self.at(step / steps) for step in range(1, steps)] + [self.end]

    def length(self) -> float:
        points = [self.start, *self.flatten()]
        return sum(math.dist(a, b) for a, b in zip(points, points[1:], strict=False))

    def direction(self, at_end: bool) -> Optional[Point]:
        """Unit tangent at the start (or end), from the nearest control point that differs; None for a piece of no length."""
        ordered = self.points[::-1] if at_end else self.points
        for other in ordered[1:]:
            distance = math.dist(ordered[0], other)
            if distance > 1e-9:
                sign = -1.0 if at_end else 1.0
                return sign * (other[0] - ordered[0][0]) / distance, sign * (other[1] - ordered[0][1]) / distance
        return None


@dataclass(frozen=True)
class Subpath:
    """A moveto and what follows it; ``closed`` when it ends with a closepath (the closing line is its last piece)."""

    start: Point
    pieces: Tuple[Piece, ...]
    closed: bool

    def points(self) -> List[Point]:
        """The subpath as a polyline."""
        return [self.start] + [point for piece in self.pieces for point in piece.flatten()]

    def length(self) -> float:
        return sum(piece.length() for piece in self.pieces)


def _arc_pieces(start: Point, rx: float, ry: float, rotation: float, large: bool, sweep: bool, end: Point) -> List[Piece]:
    """An elliptical arc as cubics (SVG implementation notes F.6.5 and F.6.6)."""
    rx, ry = abs(rx), abs(ry)
    if rx == 0 or ry == 0:
        return [Piece((start, end))]
    cos, sin = math.cos(math.radians(rotation)), math.sin(math.radians(rotation))
    dx, dy = (start[0] - end[0]) / 2, (start[1] - end[1]) / 2
    x1, y1 = cos * dx + sin * dy, -sin * dx + cos * dy
    scale = (x1 / rx) ** 2 + (y1 / ry) ** 2
    if scale > 1:
        rx, ry = rx * math.sqrt(scale), ry * math.sqrt(scale)
    numerator = max(0.0, rx * rx * ry * ry - rx * rx * y1 * y1 - ry * ry * x1 * x1)
    denominator = rx * rx * y1 * y1 + ry * ry * x1 * x1
    factor = (math.sqrt(numerator / denominator) if denominator else 0.0) * (-1 if large == sweep else 1)
    cxp, cyp = factor * rx * y1 / ry, -factor * ry * x1 / rx
    cx, cy = cos * cxp - sin * cyp + (start[0] + end[0]) / 2, sin * cxp + cos * cyp + (start[1] + end[1]) / 2
    theta = math.atan2((y1 - cyp) / ry, (x1 - cxp) / rx)
    delta = math.atan2((-y1 - cyp) / ry, (-x1 - cxp) / rx) - theta
    if sweep and delta < 0:
        delta += 2 * math.pi
    elif not sweep and delta > 0:
        delta -= 2 * math.pi
    count = max(1, math.ceil(abs(delta) / (math.pi / 2) - 1e-9))
    step = delta / count
    handle = 4 / 3 * math.tan(step / 4)

    def on(angle: float, tangent: float = 0.0) -> Point:
        x = rx * (math.cos(angle) - tangent * math.sin(angle))
        y = ry * (math.sin(angle) + tangent * math.cos(angle))
        return cx + cos * x - sin * y, cy + sin * x + cos * y

    pieces: List[Piece] = []
    for index in range(count):
        a, b = theta + index * step, theta + (index + 1) * step
        last = end if index == count - 1 else on(b)
        pieces.append(Piece((start if index == 0 else on(a), on(a, handle), on(b, -handle), last), index > 0))
    return pieces


def path_subpaths(segments: Sequence[Segment]) -> List[Subpath]:
    """The subpaths of parsed path data."""
    found: List[Subpath] = []
    pieces: List[Piece] = []
    current = start = (0.0, 0.0)
    control: Optional[Point] = None
    last_kind = ""
    open_subpath = False

    def finish(closed: bool) -> None:
        nonlocal pieces, open_subpath
        if open_subpath:
            found.append(Subpath(start, tuple(pieces), closed))
        pieces, open_subpath = [], False

    for segment in segments:
        kind, a, relative = segment.cmd.upper(), segment.args, segment.cmd.islower()
        ox, oy = current if relative else (0.0, 0.0)
        new_control: Optional[Point] = None
        if kind == "M":
            finish(False)
            current = start = (ox + a[0], oy + a[1])
            open_subpath = True
        elif kind == "Z":
            if open_subpath:
                pieces.append(Piece((current, start)))
            finish(True)
            current = start
        else:
            open_subpath = True  # a drawing command after a closepath starts a new subpath at the same point
            if kind == "H":
                end = (ox + a[0] if relative else a[0], current[1])
            elif kind == "V":
                end = (current[0], oy + a[0] if relative else a[0])
            else:
                end = (ox + a[-2], oy + a[-1])
            if kind in "LHV":
                pieces.append(Piece((current, end)))
            elif kind in "CS":
                first = (ox + a[0], oy + a[1]) if kind == "C" else _reflect(current, control if last_kind in "CS" else None)
                new_control = (ox + a[-4], oy + a[-3])
                pieces.append(Piece((current, first, new_control, end)))
            elif kind in "QT":
                new_control = (ox + a[0], oy + a[1]) if kind == "Q" else _reflect(current, control if last_kind in "QT" else None)
                pieces.append(Piece((current, _toward(current, new_control), _toward(end, new_control), end)))
            else:
                pieces.extend(_arc_pieces(current, a[0], a[1], a[2], bool(a[3]), bool(a[4]), end))
            current = end
        control, last_kind = new_control, kind
    finish(False)
    return found


def _reflect(current: Point, control: Optional[Point]) -> Point:
    return current if control is None else (2 * current[0] - control[0], 2 * current[1] - control[1])


def _toward(point: Point, control: Point) -> Point:
    """The cubic control point two thirds of the way from an end point to a quadratic control point."""
    return point[0] + 2 / 3 * (control[0] - point[0]), point[1] + 2 / 3 * (control[1] - point[1])


def _polyline(points: Sequence[Point], closed: bool) -> List[Subpath]:
    if not points:
        return []
    pieces = [Piece((a, b)) for a, b in zip(points, points[1:], strict=False)]
    if closed:
        pieces.append(Piece((points[-1], points[0])))
    return [Subpath(points[0], tuple(pieces), closed)]


def _ellipse(cx: float, cy: float, rx: float, ry: float) -> List[Subpath]:
    data = (Segment("M", (cx + rx, cy)), Segment("A", (rx, ry, 0, 0, 1, cx, cy + ry)), Segment("A", (rx, ry, 0, 0, 1, cx - rx, cy)),
            Segment("A", (rx, ry, 0, 0, 1, cx, cy - ry)), Segment("A", (rx, ry, 0, 0, 1, cx + rx, cy)), Segment("Z"))
    return path_subpaths(data)


def _rect(x: float, y: float, width: float, height: float, rx: float, ry: float) -> List[Subpath]:
    if rx <= 0 or ry <= 0:
        return _polyline([(x, y), (x + width, y), (x + width, y + height), (x, y + height)], True)
    arc = (rx, ry, 0, 0, 1)
    data = (Segment("M", (x + rx, y)), Segment("H", (x + width - rx,)), Segment("A", (*arc, x + width, y + ry)),
            Segment("V", (y + height - ry,)), Segment("A", (*arc, x + width - rx, y + height)), Segment("H", (x + rx,)),
            Segment("A", (*arc, x, y + height - ry)), Segment("V", (y + ry,)), Segment("A", (*arc, x + rx, y)), Segment("Z"))
    return path_subpaths(data)


def outline_of(node: etree._Element) -> List[Subpath]:
    """The outline of a basic shape element; empty when it has none (bad numbers, zero size)."""
    name = local(node)

    def number(key: str, axis: str = "x") -> float:
        return (to_user_units(node, node.get(key), axis) if node.get(key) is not None else 0.0) or 0.0

    if name == "path":
        return path_subpaths(parse_path(node.get("d") or "").segments)
    if name == "line":
        return _polyline([(number("x1"), number("y1", "y")), (number("x2"), number("y2", "y"))], False)
    if name in ("polyline", "polygon"):
        values = points_list(node.get("points") or "") or ()
        pairs = list(zip(values[0::2], values[1::2], strict=False))
        return _polyline(pairs, name == "polygon") if len(pairs) > 1 else []
    if name == "circle":
        radius = number("r", "xy")
        return _ellipse(number("cx"), number("cy", "y"), radius, radius) if radius > 0 else []
    if name == "ellipse":
        rx, ry = number("rx"), number("ry", "y")
        rx, ry = (rx or ry), (ry or rx)  # one radius alone (``auto``) makes a circle
        return _ellipse(number("cx"), number("cy", "y"), rx, ry) if rx > 0 and ry > 0 else []
    if name == "rect":
        width, height = number("width"), number("height", "y")
        if width <= 0 or height <= 0:
            return []
        given_x = number("rx") if node.get("rx") not in (None, "auto") else None
        given_y = number("ry", "y") if node.get("ry") not in (None, "auto") else None
        corner_x = given_x if given_x is not None else given_y or 0.0
        corner_y = given_y if given_y is not None else given_x or 0.0
        return _rect(number("x"), number("y", "y"), width, height, min(corner_x, width / 2), min(corner_y, height / 2))
    return []


def total_length(subpaths: Sequence[Subpath]) -> float:
    """The length of an outline."""
    return sum(subpath.length() for subpath in subpaths)


def box_of(points: Sequence[Point]) -> Optional[Tuple[float, float, float, float]]:
    """x, y, width, height of some points; None without any."""
    if not points:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)

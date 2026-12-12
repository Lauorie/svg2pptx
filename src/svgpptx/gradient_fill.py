"""Express an SVG gradient as the DrawingML gradient of one shape.

A DrawingML linear gradient (``a:lin ang scaled="0"``) knows only a direction: its first stop lies on the corner of
the shape's box the direction leaves from, its last on the opposite corner. A path gradient (``a:path
path="circle"``) knows only a focus point (``a:fillToRect`` shrunk to a point): its first stop lies there, its last
on the ellipse through the four corners of the shape's box, and the colours in between lie on that ellipse shrunk
towards the focus point (how PowerPoint draws it, as Microsoft describes its path gradients; LibreOffice draws a
circle instead, so its pictures of radial fills on boxes that are not square differ). In the box's own unit square
that is SVG's radial gradient with centre (0.5, 0.5), radius 0.7071 and the focus as focal point. Neither kind has
a vector, a radius, a transform or a spread method.

What SVG adds is put into the stops. An SVG gradient paints ``colour(t)``, where ``t`` grows linearly along a
direction (linear) or with the distance from a centre (radial); the box of the shape covers some range
``t0..t1`` of it, and the stops written are ``colour(t)`` sampled over exactly that range - cut where the vector
is longer than the box, padded, repeated or reflected where it is shorter. A linear gradient under any affine
transform (``gradientTransform``, a non-square box, the shape's own transform) is again a linear gradient, so it
is exact. A radial gradient is exact when, in the unit square of the box, it is a circle round the middle of the
box with its focal point at its centre (``objectBoundingBox`` units with cx = cy = 50 %, any radius, on any box).
Otherwise (``approximate``) the focus point is kept where SVG has it and the radius becomes that of the circle of
equal area: the colours are right at the focus and drift, towards the rim, by at most
``radial_drift`` of the gradient's length. A gradient whose focal point lies outside the box is drawn as the
linear gradient along the ray from that point to the middle of the box.
"""
from __future__ import annotations

import math
from typing import List, Optional, Sequence, Tuple

from .geometry import Matrix, apply, invert
from .gradient_defs import GradientStop

FULL = 100_000        # DrawingML percentages count thousandths of a per cent
TURN = 21_600_000     # and angles 60000ths of a degree
MAX_STOPS = 400       # more than this (a vector hundreds of times shorter than the shape) is drawn padded
SIMILARITY = 1e-3     # relative tolerance for "the transformed circle is a circle"
Sample = Tuple[float, str, float]  # t, #rrggbb, alpha
Box = Tuple[float, float, float, float]


def _mix(a: Sample, b: Sample, t: float) -> Sample:
    share = 0.0 if b[0] == a[0] else (t - a[0]) / (b[0] - a[0])
    channels = [round(int(a[1][i:i + 2], 16) + (int(b[1][i:i + 2], 16) - int(a[1][i:i + 2], 16)) * share) for i in (1, 3, 5)]
    return t, "#" + "".join(f"{c:02x}" for c in channels), a[2] + (b[2] - a[2]) * share


def _value(points: Sequence[Sample], t: float, from_right: bool) -> Sample:
    """The colour at ``t`` of the piecewise-linear function through ``points`` (constant outside); at a jump, the side asked for."""
    if from_right:
        below = [i for i, p in enumerate(points) if p[0] <= t]
        if not below:
            return (t, *points[0][1:])
        i = below[-1]
        return (t, *points[-1][1:]) if i == len(points) - 1 else _mix(points[i], points[i + 1], t)
    above = [i for i, p in enumerate(points) if p[0] >= t]
    if not above:
        return (t, *points[-1][1:])
    i = above[0]
    return (t, *points[0][1:]) if i == 0 else _mix(points[i - 1], points[i], t)


def _period(stops: Sequence[GradientStop]) -> List[Sample]:
    """The stops over 0..1, padded to both ends."""
    points: List[Sample] = [(stop.offset, stop.colour, stop.alpha) for stop in stops]
    if points[0][0] > 0:
        points.insert(0, (0.0, *points[0][1:]))
    if points[-1][0] < 1:
        points.append((1.0, *points[-1][1:]))
    return points


def _spread(stops: Sequence[GradientStop], spread: str, t0: float, t1: float) -> List[Sample]:
    """The colour function over at least ``t0..t1`` as ordered samples."""
    period = _period(stops)
    first, last = math.floor(t0), math.ceil(t1)
    if spread == "pad" or (last - first) * len(period) > MAX_STOPS:
        return period
    points: List[Sample] = []
    for index in range(first, last):
        if spread == "reflect" and index % 2:
            points.extend((index + 1 - t, colour, alpha) for t, colour, alpha in reversed(period))
        else:
            points.extend((index + t, colour, alpha) for t, colour, alpha in period)
    return points


def sample_stops(stops: Sequence[GradientStop], spread: str, t0: float, t1: float, alpha: float = 1.0) -> List[Tuple[int, str, float]]:
    """DrawingML stops (position in 1/1000 %, ``RRGGBB``, opacity) painting ``colour(t)`` for ``t`` from ``t0`` to ``t1``."""
    points = _spread(stops, spread, t0, t1)
    inside = [p for p in points if t0 < p[0] < t1]
    samples = [_value(points, t0, True), *inside, _value(points, t1, False)]
    span = t1 - t0
    found: List[Tuple[int, str, float]] = []
    for t, colour, opacity in samples:
        entry = (max(0, min(FULL, round((t - t0) / span * FULL))) if span > 0 else 0, colour[1:].upper(), opacity * alpha)
        if found and found[-1] == entry:
            continue  # the same stop twice says nothing; a hard edge is two colours at one position
        found.append(entry)
    return found if len(found) > 1 else found * 2


def _stops_xml(stops: Sequence[Tuple[int, str, float]]) -> str:
    def one(position: int, colour: str, alpha: float) -> str:
        inner = f'<a:alpha val="{round(max(0.0, min(1.0, alpha)) * FULL)}"/>' if alpha < 1.0 - 1e-9 else ""
        return f'<a:gs pos="{position}"><a:srgbClr val="{colour}">{inner}</a:srgbClr></a:gs>'
    return "<a:gsLst>" + "".join(one(*stop) for stop in stops) + "</a:gsLst>"


def solid_xml(colour: str, alpha: float) -> str:
    """A ``solidFill`` of one colour (what a gradient that does not vary over the shape comes to)."""
    inner = f'<a:alpha val="{round(max(0.0, min(1.0, alpha)) * FULL)}"/>' if alpha < 1.0 - 1e-9 else ""
    return f'<a:solidFill><a:srgbClr val="{colour.lstrip("#").upper()}">{inner}</a:srgbClr></a:solidFill>'


def _uniform(stops: Sequence[Tuple[int, str, float]]) -> bool:
    return all(stop[1:] == stops[0][1:] for stop in stops)


def linear_xml(geometry: Sequence[float], to_doc: Matrix, box: Box, stops: Sequence[GradientStop], spread: str, alpha: float) -> str:
    """The fill for a linear gradient with vector ``geometry`` (x1 y1 x2 y2 in gradient space, mapped by ``to_doc``) on a shape with ``box``."""
    x1, y1, x2, y2 = geometry
    vx, vy = x2 - x1, y2 - y1
    inverse = invert(to_doc)
    last = stops[-1]
    a, b, c, d = to_doc[:4]
    det = a * d - b * c
    norm = vx * vx + vy * vy
    if inverse is None or norm == 0 or det == 0 or not (math.isfinite(norm) and math.isfinite(det)):
        return solid_xml(last.colour, last.alpha * alpha)  # SVG: the area is painted with the last stop
    gx, gy = vx / norm, vy / norm
    nx, ny = (d * gx - b * gy) / det, (-c * gx + a * gy) / det  # the gradient of t in document space
    width, height = box[2], box[3]
    qx, qy = apply(inverse, box[0] + width / 2, box[1] + height / 2)
    centre = (qx - x1) * gx + (qy - y1) * gy
    if width <= 0 or height <= 0:  # a line: only the change along it shows
        nx, ny = (nx if width > 0 else 0.0), (ny if height > 0 else 0.0)
    slope = math.hypot(nx, ny)
    if slope == 0:
        sample = sample_stops(stops, spread, centre, centre, alpha)[0]
        return solid_xml(sample[1], sample[2])
    angle = math.atan2(ny, nx)
    reach = (abs(width * math.cos(angle)) + abs(height * math.sin(angle))) * slope / 2
    samples = sample_stops(stops, spread, centre - reach, centre + reach, alpha)
    if _uniform(samples):
        return solid_xml(samples[0][1], samples[0][2])
    turn = round(math.degrees(angle) % 360.0 * 60000) % TURN
    return f'<a:gradFill rotWithShape="1">{_stops_xml(samples)}<a:lin ang="{turn}" scaled="0"/></a:gradFill>'


EDGE = 0.02             # a focus point closer than this to the edge of the box (or outside) is not written
REACH = math.sqrt(0.5)  # radius, in the unit square of the box, of the circle through its corners


def radial_drift(centre: Tuple[float, float], focal: Tuple[float, float], radius: float) -> float:
    """How far, in gradient lengths, the written circles are off at the rim (0 = none).

    ``centre``, ``focal`` and ``radius`` are the SVG gradient in the unit square of the box. Written with the focus
    at ``focal``, the circle of gradient length t is centred ``t x radius / REACH`` of the way from the focus to the
    middle of the box, where SVG centres it ``t`` of the way from the focal point to the centre.
    """
    if radius <= 0:
        return 0.0
    share = radius / REACH
    return math.hypot(share * (0.5 - focal[0]) - (centre[0] - focal[0]), share * (0.5 - focal[1]) - (centre[1] - focal[1])) / radius


def _from_outside(geometry: Sequence[float], to_doc: Matrix, box: Box, stops: Sequence[GradientStop], spread: str, alpha: float) -> str:
    """A radial gradient whose focal point is not inside the box, as the linear gradient along the ray to the box's middle.

    A path gradient cannot start outside its shape. Seen from outside, the rings cross the shape as arcs; the
    straight bands drawn here are right along the ray through the middle of the box and curve away beside it.
    """
    cx, cy, radius, fx, fy, focal_radius = geometry
    scale = math.sqrt(abs(to_doc[0] * to_doc[3] - to_doc[1] * to_doc[2]))
    start = apply(to_doc, fx, fy)
    middle = (box[0] + box[2] / 2.0, box[1] + box[3] / 2.0)
    distance = math.hypot(middle[0] - start[0], middle[1] - start[1])
    if distance == 0 or scale == 0:
        return solid_xml(stops[-1].colour, stops[-1].alpha * alpha)
    ux, uy = (middle[0] - start[0]) / distance, (middle[1] - start[1]) / distance
    inner, outer = focal_radius * scale, radius * scale
    vector = (start[0] + ux * inner, start[1] + uy * inner, start[0] + ux * outer, start[1] + uy * outer)
    return linear_xml(vector, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), box, stops, spread, alpha)


def radial_xml(geometry: Sequence[float], to_doc: Matrix, box: Box, stops: Sequence[GradientStop], spread: str, alpha: float) -> Tuple[str, bool]:
    """The fill for a radial gradient (cx cy r fx fy fr in gradient space), and whether DrawingML draws it exactly."""
    cx, cy, radius, fx, fy, focal_radius = geometry
    last = stops[-1]
    width, height = (box[2] or box[3]), (box[3] or box[2])  # a line has no height: its box is taken as a square
    if width <= 0 or radius <= focal_radius:
        return solid_xml(last.colour, last.alpha * alpha), True  # r = 0: the last stop everywhere
    a, b, c, d = to_doc[0] / width, to_doc[1] / height, to_doc[2] / width, to_doc[3] / height  # into the unit square of the box
    scale = math.sqrt(abs(a * d - b * c))
    if scale == 0:
        return solid_xml(last.colour, last.alpha * alpha), True
    first, second = math.hypot(a, b), math.hypot(c, d)
    circular = abs(first - second) <= SIMILARITY * max(first, second) and abs(a * c + b * d) <= SIMILARITY * first * second
    (centre_x, centre_y), (focal_x, focal_y) = apply(to_doc, cx, cy), apply(to_doc, fx, fy)
    centre = ((centre_x - box[0]) / width, (centre_y - box[1]) / height)
    focal = ((focal_x - box[0]) / width, (focal_y - box[1]) / height)
    if not (EDGE <= focal[0] <= 1.0 - EDGE and EDGE <= focal[1] <= 1.0 - EDGE):
        return _from_outside(geometry, to_doc, box, stops, spread, alpha), False
    focus = focal
    outer, inner = radius * scale, focal_radius * scale
    exact = circular and radial_drift(centre, focal, outer) <= SIMILARITY
    samples = sample_stops(stops, spread, -inner / (outer - inner), (REACH - inner) / (outer - inner), alpha)
    if _uniform(samples):
        return solid_xml(samples[0][1], samples[0][2]), exact
    left, top = round(focus[0] * FULL), round(focus[1] * FULL)
    rect = f'<a:fillToRect l="{left}" t="{top}" r="{FULL - left}" b="{FULL - top}"/>'
    return f'<a:gradFill rotWithShape="1">{_stops_xml(samples)}<a:path path="circle">{rect}</a:path></a:gradFill>', exact


def stop_count(xml: Optional[str]) -> int:
    """How many stops a fill written here has."""
    return (xml or "").count("<a:gs ")

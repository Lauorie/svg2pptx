"""Give shapes filled by the nonzero rule an outline that the even-odd rule fills the same way.

DrawingML has no fill rule: a custom shape of several contours is filled even-odd, so a contour inside another one
is a hole and the middle of a pentagram stays empty. SVG's default is ``nonzero``: a point is inside when the
contours wind round it a number of times that is not zero - a contour wound the same way inside another one adds
nothing, and a contour that crosses itself has no hole where it winds round twice.

For every filled shape with ``fill-rule: nonzero`` whose contours nest or cross, the outline of the nonzero region
is computed and written in place of the contours:

1. crossings (of a contour with itself or with another) are taken out by reconnecting the two strands at each
   crossing so that they touch instead of crossing (each keeps its direction, so every winding number stays);
2. of the resulting loops, which only nest or touch, those are kept that separate a region wound zero times from
   one that is not. Filled even-odd, they give exactly the nonzero region.

Without crossings the curves of the kept contours are written as they were; with crossings the outline is a polygon
(curves in 24 steps). A stroked shape is split in two: the fill with the new outline, then the stroke with the
old one. Contours that touch in a vertex or run along each other are not resolved (``unresolved``; reported as
``fill.rule``), and neither is an outline whose analysis would take too long: the crossings of a contour grow with
the square of its points (a zigzag of 800 points crosses itself 240,000 times and took 100 s), so the segment
pairs looked at, the crossings found and the point-in-loop tests are counted (``_Work``) against a bound for the
shape and for the document. Splitting a stroked shape adds a shape; when the document has no room left under its
bound on drawn shapes (``room``), a stroked shape is left as it is and reported too, instead of the whole
document being refused for a shape this step added.
"""
from __future__ import annotations

import bisect
import copy
import logging
import math
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from lxml import etree

from .cost import local
from .geometry import tag
from .lengths import fmt_number
from .outline import Point, Subpath, outline_of

logger = logging.getLogger(__name__)
FILLED = ("path", "polygon", "polyline")
NOT_FILLED_HERE = frozenset(("clipPath", "mask", "pattern"))
MAX_POINTS = 4000       # outline points of one shape that are analysed
TIME_BUDGET = 2.0       # seconds per document
MAX_CROSSINGS = 4000    # crossings of one shape; a five-pointed star has 5, a zigzag of 100 points 3,700
SHAPE_WORK = 2_000_000  # segment pairs and point-in-loop steps spent on one shape (about 0.3 s)
DOCUMENT_WORK = 12_000_000  # the same for all shapes of a document (about 2 s)
NEAR = 1e-7             # as a share of a segment: closer to its end counts as "in the vertex"
Loop = List[Point]
Crossing = Tuple[int, int, float, int, int, float, Point]  # loop, segment, share along it - twice - and the point


@dataclass(frozen=True)
class FillRuleStats:
    """What ``resolve_fill_rules`` did."""

    resolved: int = 0     # shapes whose outline was rewritten
    unresolved: int = 0   # shapes whose contours touch or overlap in a way that is not analysed (drawn even-odd)


class _TooMuchWorkError(Exception):
    """The analysis of an outline is over its bound."""


class _Work:
    """Counts the steps of the analysis of one document; ``shape()`` starts the allowance of the next shape."""

    def __init__(self, document: int = DOCUMENT_WORK, shape: int = SHAPE_WORK) -> None:
        self.left, self._per_shape, self._shape_left = document, shape, shape

    def shape(self) -> None:
        self._shape_left = min(self._per_shape, self.left)

    def spend(self, steps: int) -> None:
        self.left -= steps
        self._shape_left -= steps
        if self._shape_left < 0:
            raise _TooMuchWorkError


def _cross(a: Point, b: Point) -> float:
    return a[0] * b[1] - a[1] * b[0]


def _meet(p: Point, p2: Point, q: Point, q2: Point) -> Optional[Tuple[float, float]]:
    """Where two segments meet, as shares along each; None when they do not; (-1, -1) when they meet in a way not analysed."""
    r, s, gap = (p2[0] - p[0], p2[1] - p[1]), (q2[0] - q[0], q2[1] - q[1]), (q[0] - p[0], q[1] - p[1])
    denominator = _cross(r, s)
    size = math.hypot(*r) * math.hypot(*s)
    if abs(denominator) <= 1e-12 * size:
        if abs(_cross(gap, r)) > 1e-9 * math.hypot(*r) * max(1.0, math.hypot(*gap)):
            return None  # parallel, apart
        along = r[0] * r[0] + r[1] * r[1]
        first, second = sorted((((gap[0]) * r[0] + gap[1] * r[1]) / along, ((gap[0] + s[0]) * r[0] + (gap[1] + s[1]) * r[1]) / along))
        return (-1.0, -1.0) if min(second, 1.0) - max(first, 0.0) > NEAR else None  # on one line: overlapping or not
    t, u = _cross(gap, s) / denominator, _cross(gap, r) / denominator
    if not (-NEAR <= t <= 1 + NEAR and -NEAR <= u <= 1 + NEAR):
        return None
    if NEAR < t < 1 - NEAR and NEAR < u < 1 - NEAR:
        return t, u
    return -1.0, -1.0  # through a vertex


def _crossings(loops: Sequence[Loop], work: Optional[_Work] = None) -> Optional[List[Crossing]]:
    """Every point where two segments cross; None when contours meet in a vertex or overlap (not analysed)."""
    work = work or _Work()
    segments = []
    for index, loop in enumerate(loops):
        for at, start in enumerate(loop):
            end = loop[(at + 1) % len(loop)]
            segments.append((min(start[0], end[0]), max(start[0], end[0]), min(start[1], end[1]), max(start[1], end[1]), index, at, start, end))
    segments.sort(key=lambda entry: entry[0])
    found: List[Crossing] = []
    for position, (_, right, low, high, loop_a, at_a, start_a, end_a) in enumerate(segments):
        ahead = bisect.bisect_right(segments, right, lo=position + 1, key=lambda entry: entry[0])
        work.spend(ahead - position)  # the segments whose span along x overlaps this one's
        for _left, _, low_b, high_b, loop_b, at_b, start_b, end_b in segments[position + 1:ahead]:
            if low_b > high or high_b < low:
                continue
            size = len(loops[loop_a])
            if loop_a == loop_b and (abs(at_a - at_b) in (1, size - 1)):
                continue  # neighbours share their vertex
            meeting = _meet(start_a, end_a, start_b, end_b)
            if meeting is None:
                continue
            if meeting[0] < 0:
                return None
            point = (start_a[0] + (end_a[0] - start_a[0]) * meeting[0], start_a[1] + (end_a[1] - start_a[1]) * meeting[0])
            found.append((loop_a, at_a, meeting[0], loop_b, at_b, meeting[1], point))
            if len(found) > MAX_CROSSINGS:
                raise _TooMuchWorkError
    return found


def _uncross(loops: Sequence[Loop], crossings: Sequence[Crossing]) -> List[Loop]:
    """The loops with every crossing replaced by a touch: each strand goes on along the other one."""
    on_segment: Dict[Tuple[int, int], List[Tuple[float, int, int]]] = {}
    for number, (loop_a, at_a, share_a, loop_b, at_b, share_b, _) in enumerate(crossings):
        on_segment.setdefault((loop_a, at_a), []).append((share_a, number, 0))
        on_segment.setdefault((loop_b, at_b), []).append((share_b, number, 1))
    points: List[Point] = []
    following: List[int] = []
    strands: Dict[Tuple[int, int], int] = {}
    for index, loop in enumerate(loops):
        first = len(points)
        for at, vertex in enumerate(loop):
            points.append(vertex)
            for _, number, strand in sorted(on_segment.get((index, at), ())):
                strands[(number, strand)] = len(points)
                points.append(crossings[number][6])
        following.extend(list(range(first + 1, len(points))) + [first])
    for number in range(len(crossings)):
        a, b = strands[(number, 0)], strands[(number, 1)]
        following[a], following[b] = following[b], following[a]
    seen = [False] * len(points)
    result: List[Loop] = []
    for start in range(len(points)):
        if seen[start]:
            continue
        loop, node = [], start
        while not seen[node]:
            seen[node] = True
            loop.append(points[node])
            node = following[node]
        result.append(loop)
    return result


def _area(loop: Loop) -> float:
    return sum(_cross(point, loop[(index + 1) % len(loop)]) for index, point in enumerate(loop)) / 2.0


def _inside(point: Point, loop: Loop) -> bool:
    x, y = point
    inside = False
    for index, (x1, y1) in enumerate(loop):
        x2, y2 = loop[(index + 1) % len(loop)]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _boundaries(loops: Sequence[Loop], work: Optional[_Work] = None) -> List[bool]:
    """For each loop of a family that only nests or touches: whether it separates winding zero from winding not zero."""
    work = work or _Work()
    points = sum(len(loop) for loop in loops)
    signs = [(1 if area > 0 else -1) if abs(area := _area(loop)) > 1e-12 else 0 for loop in loops]

    def winding(point: Point) -> int:
        return sum(sign for sign, loop in zip(signs, loops, strict=True) if sign and _inside(point, loop))

    kept = []
    for sign, loop in zip(signs, loops, strict=True):
        if not sign:
            kept.append(False)
            continue
        work.spend(2 * points)  # each side of the loop is tested against every loop
        at = max(range(len(loop)), key=lambda index: math.dist(loop[index], loop[(index + 1) % len(loop)]))
        (x1, y1), (x2, y2) = loop[at], loop[(at + 1) % len(loop)]
        step = 1e-4
        sides = [((x1 + x2) / 2 - (y2 - y1) * way * step, (y1 + y2) / 2 + (x2 - x1) * way * step) for way in (1.0, -1.0)]
        kept.append((winding(sides[0]) != 0) != (winding(sides[1]) != 0))
    return kept


def _polygon_data(loops: Sequence[Loop]) -> str:
    return " ".join("M" + " L".join(f"{fmt_number(round(x, 4))} {fmt_number(round(y, 4))}" for x, y in loop) + " Z" for loop in loops)


def _subpath_data(subpaths: Sequence[Subpath]) -> str:
    parts = []
    for subpath in subpaths:
        text = [f"M{fmt_number(subpath.start[0])} {fmt_number(subpath.start[1])}"]
        for piece in subpath.pieces:
            numbers = " ".join(f"{fmt_number(x)} {fmt_number(y)}" for x, y in piece.points[1:])
            text.append(("L" if len(piece.points) == 2 else "C") + numbers)
        parts.append(" ".join(text) + " Z")
    return " ".join(parts)


def nonzero_outline(subpaths: Sequence[Subpath], work: Optional[_Work] = None) -> Tuple[Optional[str], bool]:
    """Path data whose even-odd fill is the nonzero fill of ``subpaths``; (None, True) when they are fine as they are,
    (None, False) when they are not analysed (contours that touch or overlap, or more work than ``work`` allows)."""
    work = work or _Work()
    work.shape()
    try:
        return _nonzero_outline(subpaths, work)
    except _TooMuchWorkError:
        return None, False


def _nonzero_outline(subpaths: Sequence[Subpath], work: _Work) -> Tuple[Optional[str], bool]:
    loops: List[Loop] = []
    sources: List[Subpath] = []
    for subpath in subpaths:
        loop: Loop = []
        for point in subpath.points():
            if not loop or math.dist(point, loop[-1]) > 1e-9:
                loop.append(point)
        if len(loop) > 1 and math.dist(loop[0], loop[-1]) <= 1e-9:
            loop.pop()
        if len(loop) >= 3:
            loops.append(loop)
            sources.append(subpath)
    if not loops or (len(loops) == 1 and len(loops[0]) < 4):
        return None, True
    if sum(len(loop) for loop in loops) > MAX_POINTS:
        return None, len(loops) == 1
    crossings = _crossings(loops, work)
    if crossings is None:
        return None, False
    if not crossings:
        kept = _boundaries(loops, work)
        return (None, True) if all(kept) else (_subpath_data([source for source, keep in zip(sources, kept, strict=True) if keep]), True)
    separate = _uncross(loops, crossings)
    separate = [loop for loop in separate if len(loop) >= 3]
    kept = _boundaries(separate, work)
    if all(kept):
        return None, True  # no region is wound round twice: even-odd fills the same
    return _polygon_data([loop for loop, keep in zip(separate, kept, strict=True) if keep]), True


def _stroked(node: etree._Element) -> bool:
    """Whether a shape has an outline or markers that must keep the outline as written (it is split in two then)."""
    return (node.get("stroke") or "none") != "none" or any(node.get(name) for name in ("marker-start", "marker-mid", "marker-end"))


def _copies(node: etree._Element, uses: int) -> int:
    """How often a shape may be drawn: once, and for each ``<use>`` of the document when it (or what holds it) can be referred to."""
    return 1 + (uses if any(holder.get("id") for holder in (node, *node.iterancestors())) else 0)


def _rewrite(node: etree._Element, data: str) -> None:
    """Put the new outline on a shape; a stroked or marked shape keeps its own outline for the stroke."""
    stroked = _stroked(node)
    target = node
    if stroked:
        target = copy.deepcopy(node)
        target.tail = None
        for name in ("id", "stroke-width", "stroke-dasharray", "stroke-dashoffset", "stroke-linecap", "stroke-linejoin", "stroke-miterlimit",
                     "stroke-opacity", "marker-start", "marker-mid", "marker-end", "paint-order"):
            target.attrib.pop(name, None)
        target.set("stroke", "none")
        if (node.get("paint-order") or "").strip().startswith("stroke"):
            target.tail, node.tail = node.tail, None
            node.addnext(target)
        else:
            node.addprevious(target)
        node.set("fill", "none")
        node.attrib.pop("fill-opacity", None)
        node.attrib.pop("paint-order", None)
    target.tag = tag("path")
    target.attrib.pop("points", None)
    target.set("d", data)
    if not data:
        target.set("fill", "none")


def resolve_fill_rules(root: etree._Element, room: Optional[int] = None) -> FillRuleStats:
    """Rewrite the outline of every nonzero-filled shape whose contours nest or cross. See the module text.

    Args:
        root: The parsed document.
        room: How many shapes the document may still gain (its bound on drawn shapes less what it draws); None for no bound.
    """
    resolved = unresolved = 0
    uses = sum(1 for _ in root.iter(tag("use")))
    deadline = time.monotonic() + TIME_BUDGET
    work = _Work()
    for node in list(root.iter(*(tag(name) for name in FILLED))):
        if (node.get("fill") or "#000").strip() == "none" or (node.get("fill-rule") or "nonzero").strip() == "evenodd":
            continue
        if any(local(ancestor) in NOT_FILLED_HERE for ancestor in node.iterancestors()):
            continue
        if time.monotonic() > deadline:
            logger.warning("fill rules: time budget used up; the remaining shapes are left as they are")
            break
        data, analysed = nonzero_outline(outline_of(node), work)
        if not analysed:
            unresolved += 1
        elif data is not None:
            added = _copies(node, uses) if _stroked(node) else 0
            if room is not None and added > room:
                unresolved += 1   # no room for the second shape: drawn even-odd, as before this step existed
                continue
            room = None if room is None else room - added
            _rewrite(node, data)
            resolved += 1
    if unresolved:
        logger.warning("%d shape(s) with contours that touch or overlap are filled even-odd, not nonzero", unresolved)
    return FillRuleStats(resolved, unresolved)

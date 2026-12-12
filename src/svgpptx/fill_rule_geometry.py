"""The geometry of the nonzero fill rule on polygons: crossings, winding numbers, the loops that bound the filled region.

Everything here costs *steps* (one per pair of segments looked at, per crossing handled, per segment met by a scan
line), and a ``Budget`` of steps is spent inside the loops: when it runs out the work stops with ``OverBudget``, after
an amount of work that is the same on every machine. A deadline on the clock is only a second line of defence.

The winding number - how often the contours wind round a point - is counted the usual way: a ray to the right of
the point meets segments; one going down the page (y growing) counts +1, one going up -1. A point just left of a
directed segment (``cross(direction, point - start) > 0``) is wound once more than the point opposite it on the right.
"""
from __future__ import annotations

import math
import time
from typing import Dict, List, Optional, Sequence, Tuple

Point = Tuple[float, float]
Loop = List[Point]
Crossing = Tuple[int, int, float, int, int, float, Point]  # loop, segment, share along it - twice - and the point
NEAR = 1e-7             # as a share of a segment: closer to its end counts as "in the vertex"
CLOCK_EVERY = 2048      # steps between two looks at the clock
SCAN_STEPS = 150_000    # steps ``rules_differ`` may take: it looks at fewer scan lines on a larger outline
SCAN_LINES = (16, 256)  # the fewest and the most scan lines
EXACT_SLABS = 96        # up to this many vertices every band between two vertex heights gets a scan line of its own
SLIVER = 1e-6           # a strip narrower than this share of the outline's size is not a difference


class OverBudget(Exception):
    """The work allowed for the fill rules is used up."""


class Budget:
    """Steps left for one piece of work, taken from a pool shared by the document; and a deadline on the clock."""

    def __init__(self, steps: int, deadline: float, pool: Optional["Budget"] = None) -> None:
        self.left = steps
        self.deadline = deadline
        self.pool = pool
        self._until_clock = CLOCK_EVERY

    def spend(self, steps: int = 1) -> None:
        """Take ``steps``; raises ``OverBudget`` when there are not that many left, here or in the pool, or the deadline has passed."""
        self.left -= steps
        self._until_clock -= steps
        if self.pool is not None:
            self.pool.left -= steps
            if self.pool.left < 0:
                raise OverBudget("document")
        if self.left < 0:
            raise OverBudget("shape")
        if self._until_clock <= 0:
            self._until_clock = CLOCK_EVERY
            if time.monotonic() > self.deadline:
                raise OverBudget("clock")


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
        if along == 0:
            return None
        first, second = sorted((((gap[0]) * r[0] + gap[1] * r[1]) / along, ((gap[0] + s[0]) * r[0] + (gap[1] + s[1]) * r[1]) / along))
        return (-1.0, -1.0) if min(second, 1.0) - max(first, 0.0) > NEAR else None  # on one line: overlapping or not
    t, u = _cross(gap, s) / denominator, _cross(gap, r) / denominator
    if not (-NEAR <= t <= 1 + NEAR and -NEAR <= u <= 1 + NEAR):
        return None
    if NEAR < t < 1 - NEAR and NEAR < u < 1 - NEAR:
        return t, u
    return -1.0, -1.0  # through a vertex


def crossings(loops: Sequence[Loop], budget: Budget) -> Optional[List[Crossing]]:
    """Every point where two segments cross; None when contours meet in a vertex or overlap (not analysed)."""
    segments = []
    for index, loop in enumerate(loops):
        for at, start in enumerate(loop):
            end = loop[(at + 1) % len(loop)]
            segments.append((min(start[0], end[0]), max(start[0], end[0]), min(start[1], end[1]), max(start[1], end[1]), index, at, start, end))
    segments.sort(key=lambda entry: entry[0])
    budget.spend(len(segments))
    found: List[Crossing] = []
    for position, (_, right, low, high, loop_a, at_a, start_a, end_a) in enumerate(segments):
        size = len(loops[loop_a])
        looked = 0
        for left, _, low_b, high_b, loop_b, at_b, start_b, end_b in segments[position + 1:]:
            if left > right:
                break
            looked += 1
            if low_b > high or high_b < low:
                continue
            if loop_a == loop_b and (abs(at_a - at_b) in (1, size - 1)):
                continue  # neighbours share their vertex
            meeting = _meet(start_a, end_a, start_b, end_b)
            if meeting is None:
                continue
            if meeting[0] < 0:
                return None
            point = (start_a[0] + (end_a[0] - start_a[0]) * meeting[0], start_a[1] + (end_a[1] - start_a[1]) * meeting[0])
            found.append((loop_a, at_a, meeting[0], loop_b, at_b, meeting[1], point))
        budget.spend(looked + 1)
    return found


def _wound_at(point: Point, loops: Sequence[Loop], skip: Tuple[int, int]) -> int:
    """The winding number at ``point``, the segment ``skip`` (loop, index) left out."""
    x, y = point
    total = 0
    for index, loop in enumerate(loops):
        x1, y1 = loop[-1]
        for at, (x2, y2) in enumerate(loop):
            if (y1 <= y) != (y2 <= y) and (index, (at - 1) % len(loop)) != skip and x1 + (y - y1) * (x2 - x1) / (y2 - y1) > x:
                total += 1 if y2 > y1 else -1
            x1, y1 = x2, y2
    return total


def boundary_loops(loops: Sequence[Loop], found: Sequence[Crossing], budget: Budget) -> Tuple[List[Loop], List[bool]]:
    """The loops with every crossing replaced by a touch, and for each whether it bounds the region wound round.

    At a crossing each strand goes on along the other one: the same directed segments, so every winding number stays,
    but the loops now only touch. Along such a loop the winding number on its left is the same everywhere; it is
    worked out once per contour with a ray (``_wound_at``) and carried along the contour, where it changes by one at
    every crossing. A loop bounds the filled region when it has winding zero on exactly one side.
    """
    on_segment: Dict[Tuple[int, int], List[Tuple[float, int, int]]] = {}
    for number, (loop_a, at_a, share_a, loop_b, at_b, share_b, _) in enumerate(found):
        on_segment.setdefault((loop_a, at_a), []).append((share_a, number, 0))
        on_segment.setdefault((loop_b, at_b), []).append((share_b, number, 1))
    points: List[Point] = []
    following: List[int] = []
    change: List[int] = []           # of the winding on the left when the contour passes this node
    source: List[Tuple[int, int]] = []  # the original segment a node's piece lies on
    strands: Dict[Tuple[int, int], int] = {}
    spans: List[Tuple[int, int]] = []
    for index, loop in enumerate(loops):
        first = len(points)
        for at, vertex in enumerate(loop):
            points.append(vertex)
            change.append(0)
            source.append((index, at))
            for _, number, strand in sorted(on_segment.get((index, at), ())):
                strands[(number, strand)] = len(points)
                crossing = found[number]
                points.append(crossing[6])
                source.append((index, at))
                (la, aa, _, lb, ab, _, _) = crossing
                r = (loops[la][(aa + 1) % len(loops[la])][0] - loops[la][aa][0], loops[la][(aa + 1) % len(loops[la])][1] - loops[la][aa][1])
                s = (loops[lb][(ab + 1) % len(loops[lb])][0] - loops[lb][ab][0], loops[lb][(ab + 1) % len(loops[lb])][1] - loops[lb][ab][1])
                turn = -1 if _cross(r, s) > 0 else 1  # strand 0 passes from the left of strand 1 to its right, or back
                change.append(turn if strand == 0 else -turn)
        following.extend(list(range(first + 1, len(points))) + [first])
        spans.append((first, len(points)))
    budget.spend(len(points))
    left: List[int] = [0] * len(points)   # winding on the left of the piece that starts at each node, on its own contour
    for first, last in spans:
        seed = max(range(first, last), key=lambda node: abs(points[following[node]][1] - points[node][1]))
        (x1, y1), (x2, y2) = points[seed], points[following[seed]]
        budget.spend(sum(len(loop) for loop in loops))
        wound = _wound_at(((x1 + x2) / 2.0, (y1 + y2) / 2.0), loops, source[seed]) + (1 if y2 > y1 else 0)
        left[seed] = wound
        node = seed
        for _ in range(last - first - 1):
            node = following[node]
            wound += change[node]
            left[node] = wound
    leaving = list(range(len(points)))  # the node whose piece leaves each node once the strands are swapped
    for number in range(len(found)):
        a, b = strands[(number, 0)], strands[(number, 1)]
        following[a], following[b] = following[b], following[a]
        leaving[a], leaving[b] = b, a
    seen = [False] * len(points)
    result: List[Loop] = []
    bounds: List[bool] = []
    for start in range(len(points)):
        if seen[start]:
            continue
        loop, node = [], start
        while not seen[node]:
            seen[node] = True
            loop.append(points[node])
            node = following[node]
        result.append(loop)
        bounds.append(left[leaving[start]] in (0, 1) and len(loop) >= 3 and abs(area(loop)) > 1e-12)
    return result, bounds


def area(loop: Loop) -> float:
    """The signed area of a polygon."""
    return sum(_cross(point, loop[(index + 1) % len(loop)]) for index, point in enumerate(loop)) / 2.0


def rules_differ(loops: Sequence[Loop], deadline: float = math.inf) -> bool:
    """Whether the nonzero and the even-odd rule fill different areas of the loops, judged on scan lines.

    On a scan line the two rules differ exactly where the winding number is even and not zero. Up to ``EXACT_SLABS``
    vertices, one line runs through every band between two neighbouring vertex heights (exact for contours that do not
    cross); beyond that the lines are spread evenly, the fewer the more segments there are (``SCAN_STEPS``). A strip
    narrower than ``SLIVER`` of the outline is not counted. Past ``deadline`` (on the clock) the answer is True: it might.
    """
    edges = [(a, b) for loop in loops for a, b in zip(loop, [*loop[1:], loop[0]], strict=True) if a[1] != b[1]]
    if not edges:
        return False
    heights = sorted({point[1] for loop in loops for point in loop})
    xs = [point[0] for loop in loops for point in loop]
    low, high = heights[0], heights[-1]
    sliver = SLIVER * max(high - low, max(xs) - min(xs))
    count = max(SCAN_LINES[0], min(SCAN_LINES[1], SCAN_STEPS // len(edges)))
    lines = [low + (high - low) * (index + 0.5 + 0.1234567 * (index % 3 - 1)) / count for index in range(count)]
    if len(heights) <= EXACT_SLABS:
        lines.extend((above + below) / 2.0 for below, above in zip(heights, heights[1:], strict=False))
    for y in lines:
        if time.monotonic() > deadline:
            return True
        met = sorted((x1 + (y - y1) * (x2 - x1) / (y2 - y1), 1 if y2 > y1 else -1) for (x1, y1), (x2, y2) in edges if (y1 <= y) != (y2 <= y))
        wound = 0
        for (x, way), (after, _) in zip(met, met[1:], strict=False):
            wound += way
            if wound and wound % 2 == 0 and after - x > sliver:
                return True
    return False

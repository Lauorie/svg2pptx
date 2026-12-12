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
old one.

The work is bounded (``fill_rule_geometry.Budget``): a shape with more than ``MAX_POINTS`` points, or one that costs
more than ``SHAPE_STEPS`` (a star with hundreds of thousands of crossings), keeps the contours it has, and so does
every shape once the document has used ``DOCUMENT_STEPS``. Such a shape is drawn even-odd. It is counted as
``unresolved`` (reported as ``fill.rule``) only when the two rules really fill different areas of it
(``rules_differ``, which is cheap and stops only at the deadline on the clock; a shape not looked at is counted too).
Contours that touch in a vertex or run along each other are not resolved either, and are judged the same way: two
squares that share an edge are filled alike by both rules and are not reported; overlapping ones are.

Splitting a stroked shape adds a shape. When the document has no room left under its bound on drawn shapes
(``room``), a stroked shape is left as it is and reported too, instead of the whole document being refused for
shapes this step added.
"""
from __future__ import annotations

import copy
import logging
import math
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence, Tuple

from lxml import etree

from .cost import local
from .geometry import tag
from .lengths import fmt_number
from .fill_rule_geometry import Budget, Loop, OverBudget, boundary_loops, crossings, rules_differ
from .outline import Subpath, outline_of

logger = logging.getLogger(__name__)
FILLED = ("path", "polygon", "polyline")
NOT_FILLED_HERE = frozenset(("clipPath", "mask", "pattern"))
MAX_POINTS = 4000         # outline points of one shape that are analysed
SHAPE_STEPS = 150_000     # steps (``fill_rule_geometry``) one shape may cost: about a third of a second
DOCUMENT_STEPS = 1_500_000  # and all shapes of a document together
TIME_BUDGET = 4.0         # seconds per document on the clock: only a second line of defence, the steps decide


@dataclass(frozen=True)
class FillRuleStats:
    """What ``resolve_fill_rules`` did."""

    resolved: int = 0     # shapes whose outline was rewritten
    unresolved: int = 0   # shapes left with their contours (drawn even-odd) although nonzero fills them differently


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


def _loops(subpaths: Sequence[Subpath]) -> Tuple[List[Loop], List[Subpath]]:
    """The contours as polygons without repeated points, and the subpath each came from."""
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
    return loops, sources


def _unanalysed(loops: Sequence[Loop], pool: Budget) -> Tuple[Optional[str], bool]:
    """The verdict on contours that are not analysed: fine as they are unless the two rules fill them differently."""
    return None, not rules_differ(loops, pool.deadline)  # past the deadline it is not looked at: it might differ, so it is reported


def nonzero_outline(subpaths: Sequence[Subpath], pool: Optional[Budget] = None) -> Tuple[Optional[str], bool]:
    """Path data whose even-odd fill is the nonzero fill of ``subpaths``; (None, True) when they are fine as they are,
    (None, False) when they are not analysed and the two rules fill them differently."""
    pool = pool or Budget(DOCUMENT_STEPS, time.monotonic() + TIME_BUDGET)
    loops, sources = _loops(subpaths)
    if not loops or (len(loops) == 1 and len(loops[0]) < 4):
        return None, True
    if sum(len(loop) for loop in loops) > MAX_POINTS:
        return _unanalysed(loops, pool)
    budget = Budget(SHAPE_STEPS, pool.deadline, pool)
    try:
        found = crossings(loops, budget)
        if found is None:
            return _unanalysed(loops, pool)  # contours that touch or overlap: not resolved
        separate, kept = boundary_loops(loops, found, budget)
    except OverBudget as stopped:
        logger.info("fill rule: a shape of %d points is left as it is (%s budget used up)", sum(len(loop) for loop in loops), stopped)
        return _unanalysed(loops, pool)
    if not found:
        return (None, True) if all(kept) else (_subpath_data([source for source, keep in zip(sources, kept, strict=True) if keep]), True)
    if all(keep or len(loop) < 3 for loop, keep in zip(separate, kept, strict=True)):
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


def resolve_fill_rules(root: etree._Element, room: Optional[Callable[[], int]] = None) -> FillRuleStats:
    """Rewrite the outline of every nonzero-filled shape whose contours nest or cross. See the module text.

    Args:
        root: The parsed document.
        room: Tells how many shapes the document may still gain (its bound on drawn shapes less what it draws); None
            for no bound. Asked once, when the first stroked shape is about to be split.
    """
    resolved = unresolved = 0
    left: Optional[int] = None
    uses = sum(1 for _ in root.iter(tag("use")))
    pool = Budget(DOCUMENT_STEPS, time.monotonic() + TIME_BUDGET)
    for node in list(root.iter(*(tag(name) for name in FILLED))):
        if (node.get("fill") or "#000").strip() == "none" or (node.get("fill-rule") or "nonzero").strip() == "evenodd":
            continue
        if any(local(ancestor) in NOT_FILLED_HERE for ancestor in node.iterancestors()):
            continue
        data, analysed = nonzero_outline(outline_of(node), pool)
        if not analysed:
            unresolved += 1
        elif data is not None:
            added = _copies(node, uses) if _stroked(node) else 0
            if added and room is not None:
                left = room() if left is None else left
                if added > left:
                    unresolved += 1   # no room for the second shape: drawn even-odd, as before this step existed
                    continue
                left -= added
            _rewrite(node, data)
            resolved += 1
    if unresolved:
        logger.warning("%d shape(s) whose contours touch, overlap or cost too much to resolve are filled even-odd, not nonzero", unresolved)
    return FillRuleStats(resolved, unresolved)

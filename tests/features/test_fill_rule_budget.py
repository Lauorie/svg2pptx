"""The nonzero fill rule on outlines that cost a lot: the work is bounded inside the algorithm, and the outcome is honest.

A star of a thousand points that winds round its middle hundreds of times has half a million crossings. Resolving it is
given up after a fixed amount of work (counted in steps, so the outcome does not depend on the machine); the shape then
keeps its contours, and ``fill.rule`` is reported only when the nonzero and the even-odd rule really fill different areas
of it. ``raster`` below fills polygons by either rule on a grid of sample points, independently of the product.
"""
from __future__ import annotations

import math
import random
import time
from pathlib import Path
from typing import Callable, List, Sequence, Tuple

import numpy as np
import pytest
from lxml import etree

from conftest import Converted, shapes, svg_document
from features.paintkit import outline_points
from svgpptx import ConversionWarning
from svgpptx.fill_rule import FillRuleStats, resolve_fill_rules
from svgpptx.outline import outline_of

Convert = Callable[..., Converted]
Point = Tuple[float, float]
GRID = 600


def star(points: int, step: int, radius: float = 140.0, centre: Point = (200.0, 150.0)) -> List[Point]:
    """The star polygon {points/step}: every ``step``-th of ``points`` points on a circle."""
    return [(centre[0] + radius * math.cos(2 * math.pi * step * index / points), centre[1] + radius * math.sin(2 * math.pi * step * index / points))
            for index in range(points)]


def polygon(points: Sequence[Point], attributes: str = 'fill="#c00"') -> str:
    return f'<polygon points="{" ".join(f"{x:.4f},{y:.4f}" for x, y in points)}" {attributes}/>'


def raster(loops: Sequence[Sequence[Point]], rule: str) -> np.ndarray:
    """Which sample points of a ``GRID`` x ``GRID`` grid over the 400 x 300 page the loops fill, by ``nonzero`` or ``evenodd``."""
    xs = (np.arange(GRID) + 0.5) * 400.0 / GRID
    ys = (np.arange(GRID) + 0.5) * 300.0 / GRID
    winding = np.zeros((GRID, GRID), dtype=np.int32)
    for loop in loops:
        for (x1, y1), (x2, y2) in zip(loop, [*loop[1:], loop[0]], strict=True):
            if y1 == y2:
                continue
            rows = np.nonzero((y1 <= ys) != (y2 <= ys))[0]
            if not len(rows):
                continue
            crossing = x1 + (ys[rows] - y1) * (x2 - x1) / (y2 - y1)
            winding[rows[:, None], np.arange(GRID)[None, :]] += np.where(xs[None, :] < crossing[:, None], 1 if y2 > y1 else -1, 0)
    return winding != 0 if rule == "nonzero" else winding % 2 == 1


def prepared(body: str) -> Tuple[etree._Element, FillRuleStats, float]:
    """The document after ``resolve_fill_rules``, what it reports and the processor seconds it took."""
    root = etree.fromstring(svg_document(body).encode())
    started = time.process_time()
    stats = resolve_fill_rules(root)
    return root, stats, time.process_time() - started


def filled_loops(root: etree._Element) -> List[List[Point]]:
    """The contours of every filled shape of a prepared document."""
    found = []
    for node in root.iter("{*}path", "{*}polygon"):
        if (node.get("fill") or "#000") != "none":
            found.extend(subpath.points() for subpath in outline_of(node))
    return found


def area_error(original: Sequence[Sequence[Point]], written: Sequence[Sequence[Point]]) -> float:
    """How far the even-odd fill of ``written`` is from the nonzero fill of ``original``, as a share of the latter's area."""
    wanted, got = raster(original, "nonzero"), raster(written, "evenodd")
    return float((wanted != got).sum()) / max(1, int(wanted.sum()))


@pytest.mark.parametrize(("points", "step"), [(301, 149), (1001, 499), (4000, 1999), (2001, 2), (1500, 7)])
def test_a_star_of_many_points_is_decided_within_a_second(points: int, step: int) -> None:
    """The reviewer's star {1001/499} took over 30 s. Now: resolved exactly, or given up within the budget and reported."""
    outline = star(points, step)
    root, stats, seconds = prepared(polygon(outline))
    assert seconds < 1.0
    assert (stats.resolved, stats.unresolved) in ((1, 0), (0, 1))
    if stats.resolved:
        assert area_error([outline], filled_loops(root)) <= 0.005
    else:
        assert root.find("{*}polygon") is not None, "the shape keeps its contour"


def test_a_star_within_the_budget_becomes_its_outline(convert: Convert) -> None:
    """{301/149}: 44 700 crossings, resolved (3.6 s before); the outline has the 301 tips and the 301 notches between them."""
    outline = star(301, 149)
    root, stats, _ = prepared(polygon(outline))
    assert (stats.resolved, stats.unresolved) == (1, 0)
    (loop,) = [loop for loop in filled_loops(root) if len(loop) > 2]
    assert len(set(loop)) == 602
    result, slide = convert(polygon(outline))
    assert result.stats["fill_rules_resolved"] == 1 and "fill.rule" not in result.stats["unsupported"]
    corners = outline_points(shapes(slide)[0])
    assert len(corners) in (602, 603), "the 602 corners (and the closing point)"
    assert max(math.dist(corner, (200.0, 150.0)) for corner in corners) == pytest.approx(140.0, abs=0.01)
    notches = min(math.dist(corner, (200.0, 150.0)) for corner in corners)
    assert notches == pytest.approx(140.0 * math.cos(math.pi * 149 / 301) / math.cos(math.pi * 148 / 301), abs=0.01), "where neighbouring sides cross"


@pytest.mark.parametrize(("points", "step", "native"), [(799, 399, True), (1001, 499, False), (4000, 1999, False)])
def test_a_star_over_the_budget_keeps_what_the_converter_draws_and_is_reported(points: int, step: int, native: bool, convert: Convert) -> None:
    """Up to some 800 segments the converter writes the contour as a shape (filled even-odd); beyond, svg2ooxml writes a metafile
    picture (filled by the winding rule, but no shape to edit): reported all the same."""
    started = time.monotonic()
    result, slide = convert(polygon(star(points, step)))
    assert time.monotonic() - started < 10.0, "the whole conversion; it timed out at 30 s"
    assert "fill.rule" in result.stats["unsupported"] and ConversionWarning.UNSUPPORTED_FEATURE in result.warnings
    assert result.stats["fill_rules_resolved"] == 0 and result.stats["shapes"] == 1
    assert len(shapes(slide)) == int(native) and result.stats["pictures"] == int(not native)
    if native:
        assert len(outline_points(shapes(slide)[0])) in (points, points + 1)


def ring(points: int, radius: float, clockwise: bool) -> List[Point]:
    found = star(points, 1, radius)
    return found[::-1] if clockwise else found


@pytest.mark.parametrize(("inner_clockwise", "reported"), [(True, False), (False, True)])
def test_over_the_budget_only_a_real_difference_between_the_rules_is_reported(inner_clockwise: bool, reported: bool) -> None:
    """6000 points are not analysed. A hole wound the other way is filled alike by both rules; one wound the same way is not."""
    outer, inner = ring(5000, 140.0, False), ring(1000, 60.0, inner_clockwise)
    data = " ".join("M" + " L".join(f"{x:.3f} {y:.3f}" for x, y in loop) + " Z" for loop in (outer, inner))
    root, stats, seconds = prepared(f'<path d="{data}" fill="#c00"/>')
    assert seconds < 1.0 and stats.resolved == 0 and stats.unresolved == int(reported)


def test_a_simple_outline_of_many_points_is_left_alone_without_a_report() -> None:
    wavy = [(200 + (140 + 6 * math.sin(40 * angle)) * math.cos(angle), 150 + (140 + 6 * math.sin(40 * angle)) * math.sin(angle))
            for angle in (2 * math.pi * index / 3900 for index in range(3900))]
    root, stats, seconds = prepared(polygon(wavy))
    assert seconds < 1.0 and stats == FillRuleStats(0, 0)


def test_many_costly_shapes_share_one_budget_and_none_is_passed_over_silently() -> None:
    """120 stars of 151 points took 0.37 s each. All are decided: resolved, or reported; and the document is done in seconds."""
    body = "".join(polygon(star(151, 74, 12.0, (20.0 + 30 * (index % 12), 20.0 + 28 * (index // 12)))) for index in range(120))
    root, stats, seconds = prepared(body)
    assert stats.resolved + stats.unresolved == 120 and seconds < 6.0
    assert stats.resolved >= 20


@pytest.mark.parametrize("seed", range(40))
def test_the_outline_written_for_a_random_polygon_fills_what_nonzero_fills(seed: int) -> None:
    """A random polygon that crosses itself: the even-odd area of what is written is the nonzero area of the original, within 0.5 %."""
    rng = random.Random(seed)
    count = rng.choice((5, 7, 9, 12, 16, 24, 40))
    outline = [(rng.uniform(20, 380), rng.uniform(20, 280)) for _ in range(count)]
    root, stats, _ = prepared(polygon(outline))
    assert stats.unresolved == 0
    assert area_error([outline], filled_loops(root)) <= 0.005


@pytest.mark.parametrize("seed", range(12))
def test_the_same_for_several_random_contours_in_one_path(seed: int) -> None:
    rng = random.Random(1000 + seed)
    loops = [[(rng.uniform(20, 380), rng.uniform(20, 280)) for _ in range(rng.choice((3, 4, 6, 9)))] for _ in range(rng.choice((2, 3, 5)))]
    data = " ".join("M" + " L".join(f"{x:.4f} {y:.4f}" for x, y in loop) + " Z" for loop in loops)
    root, stats, _ = prepared(f'<path d="{data}" fill="#c00"/>')
    assert stats.unresolved == 0
    assert area_error([[(round(x, 4), round(y, 4)) for x, y in loop] for loop in loops], filled_loops(root)) <= 0.005


# --- contours that touch: reported only when the two rules fill different areas (review P6) ---------------------------

SAME_FILL = {
    "the reviewer's figure of eight through its own vertex": "M100 150 C100 50 300 250 300 150 C300 50 100 250 100 150 Z",
    "two squares side by side that share an edge": "M10 10 H110 V110 H10 Z M110 10 H210 V110 H110 Z",
    "two squares that meet in a corner": "M10 10 H110 V110 H10 Z M110 110 H200 V200 H110 Z",
    "a hole wound the other way that touches the rim in a vertex": "M10 10 H210 V210 H10 Z M10 110 L110 160 L110 60 Z",
    "a bow tie through a vertex": "M40 40 L160 160 L280 40 L280 280 L160 160 L40 280 Z",
    "a contour drawn twice, there and back": "M10 10 H110 V110 H10 Z M10 10 V110 H110 V10 Z M150 10 H250 V110 H150 Z",
}
DIFFERENT_FILL = {
    "a square over two that meet in a corner": "M10 10 H110 V110 H10 Z M110 110 H200 V200 H110 Z M60 60 H160 V160 H60 Z",
    "two overlapping squares whose edges lie on one line": "M10 10 H110 V110 H10 Z M60 10 H160 V110 H60 Z",
    "the same contour twice, wound the same way": "M10 10 H110 V110 H10 Z M10 10 H110 V110 H10 Z",
    "a square inside that touches the rim in a vertex, wound the same way": "M10 10 H210 V210 H10 Z M10 110 L110 60 L110 160 Z",
}


@pytest.mark.parametrize("name", sorted(SAME_FILL))
def test_touching_contours_that_both_rules_fill_alike_are_not_reported(name: str, convert: Convert, browser: object, tmp_path: Path) -> None:
    """Chromium paints the same picture for either rule; the slide keeps the contours and nothing is reported."""
    from features.paintkit import render  # noqa: PLC0415

    body = f'<path d="{SAME_FILL[name]}" fill="#c00"/>'
    nonzero = np.asarray(render(browser, body, tmp_path)).astype(int)
    evenodd = np.asarray(render(browser, body.replace("/>", ' fill-rule="evenodd"/>'), tmp_path)).astype(int)
    assert int((np.abs(nonzero - evenodd).max(axis=2) > 85).sum()) == 0
    result, _ = convert(body)
    assert "fill.rule" not in result.stats["unsupported"] and result.stats["fill_rules_resolved"] == 0


@pytest.mark.parametrize("name", sorted(DIFFERENT_FILL))
def test_touching_contours_that_the_rules_fill_differently_are_reported(name: str, convert: Convert, browser: object, tmp_path: Path) -> None:
    from features.paintkit import render  # noqa: PLC0415

    body = f'<path d="{DIFFERENT_FILL[name]}" fill="#c00"/>'
    nonzero = np.asarray(render(browser, body, tmp_path)).astype(int)
    evenodd = np.asarray(render(browser, body.replace("/>", ' fill-rule="evenodd"/>'), tmp_path)).astype(int)
    assert int((np.abs(nonzero - evenodd).max(axis=2) > 85).sum()) > 500
    result, _ = convert(body)
    assert "fill.rule" in result.stats["unsupported"] and ConversionWarning.UNSUPPORTED_FEATURE in result.warnings


@pytest.mark.parametrize("name", ["banana3_images__image10.svg", "banana3_images__image12.svg"])
def test_the_two_development_files_the_review_names_are_not_reported(name: str, converter, tmp_path: Path) -> None:
    source = Path(__file__).resolve().parents[2] / "corpora" / "dev_unofficial" / "svg" / name
    result = converter.convert_file(source, tmp_path / "out.pptx")
    assert result.ok and "fill.rule" not in result.stats["unsupported"]

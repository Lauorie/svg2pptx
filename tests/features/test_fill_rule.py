"""``fill-rule: nonzero`` is drawn by an outline that the even-odd rule (all DrawingML has) fills the same way.

``test_even_odd_of_the_written_outline_is_nonzero_of_the_original`` lets headless Chromium draw the SVG as written and
again after ``resolve_fill_rules`` with every fill forced to ``evenodd`` - what PowerPoint does with the contours of a
custom shape: the two pictures must be the same. The other tests read the slide.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import numpy as np
import pytest
from lxml import etree
from PIL import Image

from conftest import Converted, shapes, svg_document
from features.paintkit import fill_kind, outline, outline_points, render, solid
from svgpptx.css import inline_css
from svgpptx.fill_rule import resolve_fill_rules
from svgpptx.paint_cascade import resolve_paint

Convert = Callable[..., Converted]
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
NESTED = "M10 10 H110 V110 H10 Z M30 30 H90 V90 H30 Z"
HOLE = "M10 10 H110 V110 H10 Z M30 30 V90 H90 V30 Z"
PENTAGRAM = "M50 10 L90 140 L10 60 L90 60 L10 140 Z"

CASES = {
    "a contour inside another, wound the same way": f'<path d="{NESTED}" fill="#f00"/>',
    "a hole wound the other way": f'<path d="{HOLE}" fill="#f00"/>',
    "a pentagram": f'<path d="{PENTAGRAM}" fill="#f00" transform="scale(1.8)"/>',
    "a pentagram as a polygon": '<polygon points="150,20 230,280 30,120 270,120 70,280" fill="#080"/>',
    "a seven pointed star that winds three times": '<polygon points="200,20 260,270 60,90 350,150 80,240 310,60 140,280" fill="#00f"/>',
    "a bow tie": '<path d="M40 40 L300 240 L300 40 L40 240 Z" fill="#f00"/>',
    "two squares that overlap, wound the same way": '<path d="M20 20 H180 V180 H20 Z M100 100 H300 V280 H100 Z" fill="#f00"/>',
    "two squares that overlap, wound against each other": '<path d="M20 20 H180 V180 H20 Z M100 100 V280 H300 V100 Z" fill="#f00"/>',
    "three rings: island in a hole in a square": '<path d="M20 20 H280 V280 H20 Z M60 60 V240 H240 V60 Z M110 110 H190 V190 H110 Z" fill="#f00"/>',
    "three nested, all wound the same way": '<path d="M20 20 H280 V280 H20 Z M60 60 H240 V240 H60 Z M110 110 H190 V190 H110 Z" fill="#f00"/>',
    "curves: two circles of arcs that overlap": ('<path d="M40 150 A80 80 0 1 1 200 150 A80 80 0 1 1 40 150 Z M140 150 A80 80 0 1 1 300 150 A80 80 0 1 1 140 150 Z" '
                                               'fill="#f00"/>'),
    "curves: a loop that crosses itself": '<path d="M40 250 C300 250 300 30 180 30 C60 30 60 250 360 250 Z" fill="#f00"/>',
    "a circle inside a circle, same way": ('<path d="M40 150 A110 110 0 1 1 260 150 A110 110 0 1 1 40 150 Z M100 150 A50 50 0 1 1 200 150 A50 50 0 1 1 100 150 Z" '
                                           'fill="#f00"/>'),
    "an open subpath is closed for the fill": '<path d="M40 40 L300 240 L300 40 L40 240" fill="#f00"/>',
    "with a stroke": f'<path d="{PENTAGRAM}" fill="#fc0" stroke="#000" stroke-width="3" transform="scale(1.8)"/>',
    "with a stroke drawn first": f'<path d="{PENTAGRAM}" fill="#fc0" stroke="#000" stroke-width="6" paint-order="stroke" transform="scale(1.8)"/>',
    "inherited fill and a class": f'<style>.s{{fill:#080}}</style><g fill-rule="nonzero"><path class="s" d="{NESTED}" transform="translate(30 20) scale(2)"/></g>',
    "evenodd next to nonzero": f'<path d="{NESTED}" fill="#f00" fill-rule="evenodd"/><path d="{NESTED}" fill="#00f" transform="translate(150 100)"/>',
}


def changed_pixels(browser, tmp_path: Path, body: str) -> int:
    before = render(browser, body, tmp_path)
    root = etree.fromstring(svg_document(body).encode())
    inline_css(root)
    resolve_paint(root)
    resolve_fill_rules(root)
    for node in root.iter("{*}path", "{*}polygon", "{*}polyline"):
        if (node.get("fill") or "none") != "none":
            node.set("fill-rule", "evenodd")
    path = tmp_path / "after.svg"
    path.write_bytes(etree.tostring(root))
    from acceptance.render_chromium import render_svg  # noqa: PLC0415
    render_svg(path, tmp_path / "after.png", 400, browser)
    after = Image.open(tmp_path / "after.png").convert("RGB")
    return int((np.abs(np.asarray(before).astype(int) - np.asarray(after).astype(int)).max(axis=2) > 85).sum())


@pytest.mark.parametrize("name", sorted(CASES))
def test_even_odd_of_the_written_outline_is_nonzero_of_the_original(browser, tmp_path: Path, name: str) -> None:
    assert changed_pixels(browser, tmp_path, CASES[name]) <= 12, "only the odd pixel on an edge where curves became 24 straight pieces"


def subpaths(shape) -> int:
    return len(shape.findall(f".//{A}path/{A}moveTo"))


@pytest.mark.parametrize("shape", [f'<path d="{NESTED}" fill="#f00"/>', f'<g fill="#f00"><path d="{NESTED}"/></g>', f'<path d="{NESTED}" style="fill:#f00;fill-rule:nonzero"/>',
                                   f'<use href="#p"/><defs><path id="p" d="{NESTED}" fill="#f00"/></defs>'])
def test_a_contour_inside_another_wound_the_same_way_is_not_a_hole(convert: Convert, shape: str) -> None:
    result, root = convert(shape)
    (found,) = shapes(root)
    assert subpaths(found) <= 1 and solid(found)[0] == (255, 0, 0) and result.stats["fill_rules_resolved"] == 1
    assert "fill.rule" not in result.stats["unsupported"]


def test_a_pentagram_is_its_ten_cornered_outline(convert: Convert) -> None:
    result, root = convert(f'<path d="{PENTAGRAM}" fill="#f00"/>')
    (found,) = shapes(root)
    corners = {(round(x, 1), round(y, 1)) for x, y in outline_points(found)}
    assert corners == {(50, 10), (65.4, 60), (90, 60), (71.2, 78.8), (90, 140), (50, 100), (10, 140), (28.8, 78.8), (10, 60), (34.6, 60)}
    assert result.stats["fill_rules_resolved"] == 1


@pytest.mark.parametrize("attributes, count", [('fill-rule="evenodd"', 2), ('style="fill-rule:evenodd"', 2)])
def test_even_odd_keeps_the_nested_contours_as_subpaths_of_one_path(convert: Convert, attributes: str, count: int) -> None:
    """DrawingML fills a path with several contours even-odd, which is exactly fill-rule evenodd."""
    result, root = convert(f'<path d="{NESTED}" fill="#f00" {attributes}/>')
    (shape,) = shapes(root)
    assert subpaths(shape) == count and len(shape.findall(f".//{A}path")) == 1 and result.stats["fill_rules_resolved"] == 0


@pytest.mark.parametrize("body", [f'<path d="{HOLE}" fill="#f00"/>', '<path d="M40 40 L300 240 L300 40 L40 240 Z" fill="#f00"/>',
                                  '<path d="M10 10 H110 V110 H10 Z M150 30 H250 V90 H150 Z" fill="#f00"/>',
                                  '<path d="M10 10 C80 -20 150 60 110 110 S-20 80 10 10 Z" fill="#f00"/>'])
def test_what_even_odd_fills_alike_is_left_as_written(convert: Convert, body: str) -> None:
    """A hole wound the other way, a bow tie, contours side by side and a simple curved outline keep their contours (and curves)."""
    result, root = convert(body)
    (shape,) = shapes(root)
    assert result.stats["fill_rules_resolved"] == 0 and subpaths(shape) == body.count("M")
    assert bool(shape.findall(f".//{A}cubicBezTo")) == (" C" in body)


def test_a_stroked_shape_keeps_its_own_outline_for_the_stroke(convert: Convert) -> None:
    """Fill: the ten-cornered outline without a line. Stroke: the five lines of the pentagram, crossing in the middle, without a fill."""
    _, root = convert(f'<path d="{PENTAGRAM}" fill="#fc0" stroke="#000" stroke-width="3"/>')
    fill, stroke = shapes(root)
    assert solid(fill)[0] == (255, 204, 0) and outline(fill).kind == "none" and len({(round(x), round(y)) for x, y in outline_points(fill)}) == 10
    assert fill_kind(stroke) == "none" and outline(stroke).width == pytest.approx(3.0) and len({(round(x), round(y)) for x, y in outline_points(stroke)}) == 5


def test_curves_survive_when_only_whole_contours_are_dropped(convert: Convert) -> None:
    body = '<path d="M40 150 A110 110 0 1 1 260 150 A110 110 0 1 1 40 150 Z M100 150 A50 50 0 1 1 200 150 A50 50 0 1 1 100 150 Z" fill="#f00"/>'
    _, root = convert(body)
    (shape,) = shapes(root)
    assert subpaths(shape) == 1 and shape.findall(f".//{A}cubicBezTo"), "the outer circle, still made of curves"


@pytest.mark.parametrize("d", ["M10 10 H110 V110 H10 Z M110 110 H200 V200 H110 Z M60 60 H160 V160 H60 Z", "M10 10 H110 V110 H10 Z M60 10 H160 V110 H60 Z"])
def test_contours_that_meet_in_a_vertex_or_share_an_edge_are_reported(convert: Convert, d: str) -> None:
    """Not analysed (the crossing rule needs contours in general position): drawn even-odd and reported as fill.rule."""
    result, _ = convert(f'<path d="{d}" fill="#f00"/>')
    assert "fill.rule" in result.stats["unsupported"] and result.stats["fill_rules_resolved"] == 0

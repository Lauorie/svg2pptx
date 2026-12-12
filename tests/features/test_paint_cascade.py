"""The paint of a shape is what the CSS cascade computes: inherited from groups, through ``<use>``, own values winning one by one.

Expected values are read off the SVG by the cascade rules (every case was also looked at in Chromium: the stroke is drawn in the
stated colour and width). Before ``paint_cascade`` a stroke inherited from a group was lost as soon as the child set a stroke
property of its own (three of the official images).
"""
from __future__ import annotations

from typing import Callable

import pytest

from conftest import Converted, shapes
from features.paintkit import dash_disagreement, outline, solid

Convert = Callable[..., Converted]
D = 'd="M10 10 L100 10 L100 60"'
SHAPES = {
    "path": f"<path {D} fill=\"none\" {{0}}/>", "line": '<line x1="10" y1="10" x2="100" y2="60" {0}/>',
    "polyline": '<polyline points="10,10 100,10 100,60" fill="none" {0}/>', "rect": '<rect x="10" y="10" width="90" height="50" fill="none" {0}/>',
    "circle": '<circle cx="50" cy="50" r="30" fill="none" {0}/>', "ellipse": '<ellipse cx="50" cy="50" rx="30" ry="20" fill="none" {0}/>',
    "polygon": '<polygon points="10,10 100,10 100,60" fill="none" {0}/>',
}


@pytest.mark.parametrize("kind", sorted(SHAPES))
@pytest.mark.parametrize("child", ['stroke-width="3"', 'style="stroke-width:3"', 'class="w"'], ids=["attribute", "style", "class"])
def test_a_group_stroke_reaches_a_child_that_sets_its_own_width(convert: Convert, kind: str, child: str) -> None:
    _, root = convert(f'<style>.w{{stroke-width:3px}}</style><g stroke="#333">{SHAPES[kind].format(child)}</g>')
    line = outline(shapes(root)[0])
    assert (line.kind, line.colour, line.width) == ("solid", (0x33, 0x33, 0x33), 3.0)


@pytest.mark.parametrize("body, colour, width, cap, join", [
    (f'<g stroke="#f00"><g stroke-width="4"><path {D} fill="none" stroke-linecap="round"/></g></g>', (255, 0, 0), 4.0, "rnd", "miter"),
    (f'<g stroke="#f00" stroke-width="4" stroke-linejoin="bevel"><path {D} fill="none" stroke="#00f"/></g>', (0, 0, 255), 4.0, "flat", "bevel"),
    (f'<g stroke="#f00" stroke-width="4"><path {D} fill="none" stroke-width="inherit" stroke="inherit" stroke-linecap="square"/></g>', (255, 0, 0), 4.0, "sq", "miter"),
    (f'<style>g{{stroke:#0a0}} path{{stroke-linejoin:round}}</style><g><path {D} fill="none" stroke-width="2"/></g>', (0, 170, 0), 2.0, "flat", "round"),
    (f'<g stroke="#f00" stroke-width="2" transform="scale(2)"><path {D} fill="none" stroke-linecap="round"/></g>', (255, 0, 0), 4.0, "rnd", "miter"),
    (f'<g stroke="#f00" stroke-width="bogus" stroke-linecap="bogus"><path {D} fill="none" stroke-width="-1"/></g>', (255, 0, 0), 1.0, "flat", "miter"),
    (f'<svg stroke="#f00" stroke-width="5"><path {D} fill="none" stroke-linecap="round"/></svg>', (255, 0, 0), 5.0, "rnd", "miter"),
])
def test_each_stroke_property_is_inherited_on_its_own(convert: Convert, body: str, colour, width: float, cap: str, join: str) -> None:
    line = outline(shapes(convert(body)[1])[0])
    assert (line.colour, line.width, line.cap, line.join) == (colour, width, cap, join)


def test_dashes_offset_limit_and_opacity_are_inherited_one_by_one(convert: Convert) -> None:
    body = (f'<g stroke="#000" stroke-width="2" stroke-dasharray="8 4" stroke-opacity="0.5" stroke-miterlimit="7">'
            f'<path {D} fill="none" stroke-dashoffset="3"/><path {D} fill="none" stroke-dasharray="none" stroke-opacity="1"/>'
            f'<path {D} fill="none" stroke="none"/></g>')
    first, second, third = (outline(shape) for shape in shapes(convert(body)[1]))
    assert dash_disagreement(first.dashes, [8, 4], 3) == [] and first.alpha == pytest.approx(0.5) and first.miter_limit == 700000
    assert second.dashes == () and second.alpha == 1.0 and second.width == 2.0
    assert third.kind == "none"


@pytest.mark.parametrize("use, target, colour, width", [
    ('<use href="#t" stroke="#00f"/>', f'<path id="t" {D} fill="none" stroke-width="3"/>', (0, 0, 255), 3.0),
    ('<g stroke="#00f"><use href="#t" x="5" y="5"/></g>', f'<path id="t" {D} fill="none" stroke-width="3"/>', (0, 0, 255), 3.0),
    ('<use href="#t"/>', f'<g id="t" stroke="#333"><path {D} fill="none" stroke-width="2"/></g>', (0x33, 0x33, 0x33), 2.0),
    ('<use href="#t"/>', f'<g id="t" stroke="#333" stroke-width="5"><path {D} fill="none" stroke="#f00" stroke-width="2"/></g>', (255, 0, 0), 2.0),
    ('<use xlink:href="#t" stroke-width="6"/>', f'<symbol id="t"><path {D} fill="none" stroke="#0a0"/></symbol>', (0, 170, 0), 6.0),
    ('<use href="#u" stroke="#00f"/>', f'<path id="t" {D} fill="none" stroke-width="3"/><g id="u"><use href="#t"/></g>', (0, 0, 255), 3.0),
])
def test_the_cascade_runs_through_use(convert: Convert, use: str, target: str, colour, width: float) -> None:
    line = outline(shapes(convert(use, defs=target)[1])[0])
    assert (line.kind, line.colour, line.width) == ("solid", colour, width)


def test_one_target_used_in_two_differently_styled_places_is_painted_for_each(convert: Convert) -> None:
    """The second use inherits another stroke and fill: the target is copied for it (``targets`` stay editable shapes)."""
    body = ('<use href="#t" stroke="#f00" fill="#ff0"/><g stroke="#00f" stroke-width="5" fill="currentColor" color="#0a0">'
            '<use href="#t" y="100"/></g><use href="#t" y="200" stroke="#f00" fill="#ff0"/>')
    result, root = convert(body, defs='<rect id="t" x="10" y="10" width="50" height="50" stroke-width="2"/>')
    found = [(solid(s)[0], outline(s).colour, outline(s).width) for s in shapes(root)]
    assert found == [((255, 255, 0), (255, 0, 0), 2.0), ((0, 170, 0), (0, 0, 255), 2.0), ((255, 255, 0), (255, 0, 0), 2.0)]


@pytest.mark.parametrize("body, fill, alpha", [
    ('<g fill="#f00" fill-opacity="0.5"><rect x="10" y="10" width="50" height="50" fill-opacity="inherit"/></g>', (255, 0, 0), 0.5),
    ('<g fill="none"><g fill="#00f"><rect x="10" y="10" width="50" height="50" fill="inherit"/></g></g>', (0, 0, 255), 1.0),
    ('<g fill="#f00"><rect x="10" y="10" width="50" height="50" fill="bogus"/></g>', (255, 0, 0), 1.0),
    ('<g color="#0a0"><g fill="currentColor"><g color="#00f"><rect x="10" y="10" width="50" height="50"/></g></g></g>', (0, 0, 255), 1.0),
    ('<g color="#0a0" fill="currentColor"><rect x="10" y="10" width="50" height="50" color="inherit"/></g>', (0, 170, 0), 1.0),
    ('<style>.c{color:#00f}</style><g fill="currentColor" color="#0a0"><rect class="c" x="10" y="10" width="50" height="50"/></g>', (0, 0, 255), 1.0),
    ('<g fill="#f00" opacity="0.5"><rect x="10" y="10" width="50" height="50" fill-opacity="0.5"/></g>', (255, 0, 0), 0.25),
])
def test_fill_inheritance_keywords_and_current_color(convert: Convert, body: str, fill, alpha: float) -> None:
    assert solid(shapes(convert(body)[1])[0]) == (fill, pytest.approx(alpha))


@pytest.mark.parametrize("stroke", ['stroke="currentColor"', 'style="stroke:currentColor"', 'stroke="CURRENTCOLOR"'])
def test_a_current_color_stroke_takes_the_color_of_the_element_that_uses_it(convert: Convert, stroke: str) -> None:
    body = f'<g color="#0a0" {stroke} stroke-width="3"><path {D} fill="none" color="#00f"/><path {D} fill="none"/></g>'
    assert [outline(s).colour for s in shapes(convert(body)[1])] == [(0, 0, 255), (0, 170, 0)]


def _run_properties(root) -> list:
    return [(p.find("{*}ln") is not None, p.find("{*}solidFill/{*}srgbClr").get("val"), p.get("b")) for p in root.iter("{*}rPr")]


@pytest.mark.parametrize("body, expected", [
    ('<text x="20" y="60" font-size="40" fill="#f00" stroke-width="3">Hi</text>', [(False, "FF0000", None)]),
    ('<g stroke-width="2"><text x="20" y="60" font-size="40" fill="#00f">Hi</text></g>', [(False, "0000FF", None)]),
    ('<text x="20" y="60" font-size="40" fill="#00f" style="stroke-width:2px">Hi</text>', [(False, "0000FF", None)]),
    ('<text x="20" y="60" font-size="40" fill="#00f" stroke="#f00" stroke-width="2">Hi</text>', [(True, "0000FF", None)]),
    ('<g stroke="#f00"><text x="20" y="60" font-size="40" fill="#00f" stroke-width="2">Hi</text></g>', [(True, "0000FF", None)]),
    ('<g fill="none"><g fill="#f00"><text x="20" y="60" font-size="40" fill="inherit">Hi</text></g></g>', [(False, "FF0000", None)]),
    ('<g color="#0a0" fill="currentColor"><text x="20" y="60" font-size="40" color="#00f">Hi</text></g>', [(False, "0000FF", None)]),
    ('<g font-weight="bolder" fill="#000"><text x="20" y="60" font-size="40" font-weight="inherit">Hi</text></g>', [(False, "000000", "1")]),
])
def test_text_is_outlined_only_when_it_has_a_stroke_and_inherits_by_the_same_rules(convert: Convert, body: str, expected) -> None:
    """svg2ooxml outlined a text in its fill colour whenever a ``stroke-width`` applied to it (Chromium draws no outline)."""
    assert _run_properties(convert(body)[1]) == expected

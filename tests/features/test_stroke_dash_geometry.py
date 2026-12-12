"""Dashes keep the lengths a browser gives them: under transforms, a scaling viewBox, ``pathLength`` and through ``<use>``.

``Outline.dashes`` are (dash, gap) in slide pixels; ``dash_disagreement`` walks along a line and compares on/off with the
SVG pattern, so a pattern written with other numbers but the same picture passes.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Callable

import pytest

from conftest import Converted, frame, shapes, slide_root
from features.paintkit import dash_disagreement, gradient, outline
from svgpptx import Converter

Convert = Callable[..., Converted]
PATH = 'd="M20 50 L200 50 L200 120" fill="none"'   # 250 user units long
DASHED = f'<path {PATH} stroke="#000" stroke-width="2" stroke-dasharray="6 3"/>'


@pytest.mark.parametrize("body, width, array", [
    (f'<g transform="scale(2)">{DASHED}</g>', 4.0, [12, 6]),
    (f'<g transform="scale(0.5)">{DASHED}</g>', 1.0, [3, 1.5]),
    (f'<g transform="translate(5 5) rotate(20)"><g transform="scale(1.5)">{DASHED}</g></g>', 3.0, [9, 4.5]),
    (f'<g transform="matrix(0 2 -2 0 300 0)">{DASHED}</g>', 4.0, [12, 6]),
    (DASHED.replace("<path ", '<path transform="scale(2)" '), 4.0, [12, 6]),
    (f'<g transform="scale(2)" stroke-dasharray="6 3" stroke="#000" stroke-width="2"><path {PATH}/></g>', 4.0, [12, 6]),
    ('<g transform="scale(2)"><line x1="10" y1="10" x2="150" y2="10" stroke="#000" stroke-width="2" style="stroke-dasharray:6 3"/></g>', 4.0, [12, 6]),
    ('<g transform="scale(2)"><rect x="10" y="10" width="100" height="50" fill="none" stroke="#000" stroke-width="2" stroke-dasharray="6 3"/></g>', 4.0, [12, 6]),
    ('<g transform="scale(2)"><polyline points="10,10 150,10 150,60" fill="none" stroke="#000" stroke-width="2" stroke-dasharray="6,3"/></g>', 4.0, [12, 6]),
])
def test_dashes_scale_with_the_transform(convert: Convert, body: str, width: float, array) -> None:
    line = outline(shapes(convert(body)[1])[0])
    assert line.width == pytest.approx(width) and dash_disagreement(line.dashes, array, 0) == []


def test_the_offset_scales_with_the_dashes(convert: Convert) -> None:
    body = f'<g transform="scale(2)"><path {PATH} stroke="#000" stroke-width="2" stroke-dasharray="6 3" stroke-dashoffset="4"/></g>'
    assert dash_disagreement(outline(shapes(convert(body)[1])[0]).dashes, [12, 6], 8) == []


def test_non_scaling_stroke_keeps_its_dashes_in_page_pixels(convert: Convert) -> None:
    body = f'<g transform="scale(2)"><path {PATH} stroke="#000" stroke-width="2" stroke-dasharray="6 3" vector-effect="non-scaling-stroke"/></g>'
    result, root = convert(body)
    line = outline(shapes(root)[0])
    assert line.width == pytest.approx(2.0) and dash_disagreement(line.dashes, [6, 3], 0) == [] and result.stats["dashes_scaled"] == 0


@pytest.mark.parametrize("size, scale", [('width="800" height="600"', 2.0), ('width="200" height="150"', 0.5), ('width="6in" height="4.5in"', 1.44)])
def test_dashes_scale_with_the_view_box(converter: Converter, tmp_path: Path, size: str, scale: float) -> None:
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300" {size}>{DASHED}</svg>'
    result = converter.convert_text(svg, tmp_path / "out.pptx")
    line = outline(shapes(slide_root(tmp_path / "out.pptx"))[0])
    assert result.ok and line.width == pytest.approx(2 * scale, rel=0.01)
    assert dash_disagreement(line.dashes, [6 * scale, 3 * scale], 0, length=120 * scale) == []


@pytest.mark.parametrize("use, width, array", [
    ('<use href="#p" transform="scale(2)"/>', 4.0, [12, 6]),
    ('<use href="#p" x="10" y="5" transform="scale(2)" stroke-dasharray="4 4"/>', 4.0, [12, 6]),   # the target's own value wins
    ('<g transform="scale(3)"><use xlink:href="#grp"/></g>', 6.0, [18, 9]),
    ('<use href="#sym" transform="scale(2)"/>', 4.0, [12, 6]),
    ('<use href="#again" transform="scale(2)"/>', 4.0, [12, 6]),
])
def test_dashes_through_use(convert: Convert, use: str, width: float, array) -> None:
    defs = f'<path id="p" {PATH} stroke="#000" stroke-width="2" stroke-dasharray="6 3"/><g id="grp">{DASHED}</g><symbol id="sym">{DASHED}</symbol><g id="again"><use href="#p"/></g>'
    result, root = convert(use, defs=defs)
    line = outline(shapes(root)[0])
    assert line.width == pytest.approx(width) and dash_disagreement(line.dashes, array, 0) == []
    assert result.stats["uses_inlined"] >= 1 and result.stats["dashes_scaled"] == 1


@pytest.mark.parametrize("shape, length, array, offset", [
    (f'<path {PATH} pathLength="100" stroke-dasharray="10 5"', 250, [25, 12.5], 0),
    (f'<path {PATH} pathLength="100" stroke-dasharray="10 5" stroke-dashoffset="4"', 250, [25, 12.5], 10),
    (f'<path {PATH} pathLength="500" stroke-dasharray="10 5"', 250, [5, 2.5], 0),
    ('<line x1="20" y1="20" x2="220" y2="20" pathLength="10" stroke-dasharray="1 1"', 200, [20, 20], 0),
    ('<rect x="20" y="20" width="150" height="50" fill="none" pathLength="40" stroke-dasharray="2 1"', 400, [20, 10], 0),
    ('<circle cx="100" cy="100" r="50" fill="none" pathLength="20" stroke-dasharray="1"', 100 * math.pi, [5 * math.pi, 5 * math.pi], 0),
    ('<polyline points="20,20 120,20 120,120" fill="none" pathLength="50" stroke-dasharray="5 5"', 200, [20, 20], 0),
    ('<path d="M20 100 C20 20 180 20 180 100" fill="none" pathLength="10" stroke-dasharray="1 1"', 223.145, [22.3145, 22.3145], 0),
])
def test_path_length_is_the_measure_of_the_dashes(convert: Convert, shape: str, length: float, array, offset: float) -> None:
    """``pathLength`` says how long the author takes the outline to be; dashes and offset are in that measure."""
    line = outline(shapes(convert(f'{shape} stroke="#000" stroke-width="4"/>')[1])[0])
    assert dash_disagreement(line.dashes, array, offset, length=min(120.0, length / 2)) == []


@pytest.mark.parametrize("value", ["0", "-5", "abc", ""])
def test_a_path_length_that_is_not_a_positive_number_is_ignored(convert: Convert, value: str) -> None:
    line = outline(shapes(convert(f'<path {PATH} pathLength="{value}" stroke="#000" stroke-width="4" stroke-dasharray="10 5"/>')[1])[0])
    assert dash_disagreement(line.dashes, [10, 5], 0) == []


def test_path_length_and_a_transform_multiply(convert: Convert) -> None:
    body = f'<g transform="scale(2)"><path {PATH} pathLength="100" stroke="#000" stroke-width="2" stroke-dasharray="10 5"/></g>'
    assert dash_disagreement(outline(shapes(convert(body)[1])[0]).dashes, [50, 25], 0) == []


# --- shapes reached through <use> are written out where their paint needs a real element ------------------------

GRADIENT = '<linearGradient id="g" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="50" y2="0"><stop offset="0" stop-color="#f00"/><stop offset="1" stop-color="#00f"/></linearGradient>'


@pytest.mark.parametrize("use", ['<use href="#r" x="40" y="30"/>', '<use xlink:href="#r" transform="translate(40 30)"/>', '<g transform="translate(40 30)"><use href="#grp"/></g>',
                                 '<use href="#sym" x="40" y="30"/>', '<use href="#again" x="20" y="10"/>'])
def test_a_gradient_on_a_shape_drawn_through_use_is_planned_like_any_other(convert: Convert, use: str) -> None:
    """The 100 px rectangle is half covered by the 50 px vector: red to blue over its left half, then blue."""
    defs = (GRADIENT + '<rect id="r" width="100" height="40" fill="url(#g)"/><g id="grp"><rect width="100" height="40" fill="url(#g)"/></g>'
            '<symbol id="sym"><rect width="100" height="40" fill="url(#g)"/></symbol><g id="again"><use href="#r" x="20" y="20"/></g>')
    result, root = convert(use, defs=defs)
    grad = gradient(shapes(root)[0])
    assert [(s.pos, s.rgb) for s in grad.stops] == [(0.0, (255, 0, 0)), (0.5, (0, 0, 255)), (1.0, (0, 0, 255))] and result.stats["uses_inlined"] >= 1


def test_a_use_of_plain_shapes_or_of_a_symbol_with_a_viewport_stays_a_use(convert: Convert) -> None:
    defs = (GRADIENT + '<rect id="plain" width="30" height="20" fill="#080"/>'
            '<symbol id="view" viewBox="0 0 100 40"><rect width="100" height="40" fill="url(#g)"/></symbol>')
    result, root = convert('<use href="#plain" x="10" y="10"/><use href="#view" x="10" y="50" width="200" height="80"/>', defs=defs)
    assert result.stats["uses_inlined"] == 0 and len(shapes(root)) == 2


def test_one_target_used_twice_keeps_both_places_and_the_unused_original_is_dropped(convert: Convert) -> None:
    defs = GRADIENT + '<rect id="r" width="100" height="40" fill="url(#g)"/>'
    result, root = convert('<use href="#r" x="10" y="10"/><use href="#r" x="150" y="100" transform="scale(1.5)"/>', defs=defs)
    def left(shape) -> int:  # a use written out as a group may become a group shape: its offset counts
        groups = [g.find("{*}grpSpPr/{*}xfrm/{*}off") for g in shape.iterancestors("{*}grpSp")]
        return frame(shape)[0] + sum(int(off.get("x")) for off in groups if off is not None)
    frames = [(round(left(s) / 9525), round(frame(s)[2] / 9525)) for s in shapes(root)]
    assert frames == [(10, 100), (225, 150)] and result.stats["uses_inlined"] == 2

"""Gradients are drawn where SVG puts them: vector, units, gradientTransform, spreadMethod, the shape's own transform; radial too.

Every picture test compares the DrawingML gradient written into the slide - evaluated by the rule a renderer applies to
``a:lin`` / ``a:path`` (``paintkit.linear_parameter`` / ``radial_parameter``) - with what headless Chromium paints, at points of
the shape away from hard colour edges. Exact cases agree within 8/255 (anti-aliasing and rounding of stop positions).
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Callable, List, Tuple

import pytest

from conftest import Converted, shapes
from features.paintkit import disagreement, fill_kind, gradient, grid, line_gradient, outline, render, solid

Convert = Callable[..., Converted]
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
STOPS = '<stop offset="0" stop-color="#ff0000"/><stop offset="1" stop-color="#0000ff"/>'
THREE = '<stop offset="0" stop-color="#ff0000"/><stop offset="0.4" stop-color="#ffff00" stop-opacity="0.5"/><stop offset="1" stop-color="#0000ff"/>'
WIDE = (10, 10, 200, 100)
WIDE_RECT = '<rect x="10" y="10" width="200" height="100" fill="url(#g)"/>'
SQUARE = (10, 10, 100, 100)
SQUARE_RECT = '<rect x="10" y="10" width="100" height="100" fill="url(#g)"/>'
EXACT = 8


def lg(attributes: str, stops: str = STOPS) -> str:
    return f'<linearGradient id="g" {attributes}>{stops}</linearGradient>'


def rg(attributes: str, stops: str = STOPS) -> str:
    return f'<radialGradient id="g" {attributes}>{stops}</radialGradient>'


def measured(convert: Convert, browser, tmp_path: Path, defs: str, body: str, box, points=None, stroke: bool = False) -> int:
    """Largest difference between the written gradient of the first shape (frame ``box``) and Chromium, over ``points``."""
    _, root = convert(body, defs=defs)
    shape = shapes(root)[0]
    grad = line_gradient(shape) if stroke else gradient(shape)
    return disagreement(grad, box, render(browser, body, tmp_path, defs), points or grid(*box))


LINEAR = {
    "bounding box, diagonal on a 2:1 box": 'x1="0" y1="0" x2="1" y2="1"',
    "bounding box, short vector pads": 'x1="0.3" x2="0.6"',
    "bounding box, vector longer than the box": 'x1="-0.5" x2="1.5" y2="0.5"',
    "user space, shorter than the shape": 'gradientUnits="userSpaceOnUse" x1="10" y1="10" x2="110" y2="10"',
    "user space, inside the shape": 'gradientUnits="userSpaceOnUse" x1="60" y1="10" x2="160" y2="10"',
    "user space, vertical and short": 'gradientUnits="userSpaceOnUse" x1="10" y1="40" x2="10" y2="80"',
    "user space, diagonal": 'gradientUnits="userSpaceOnUse" x1="40" y1="20" x2="150" y2="90"',
    "user space, percentages of the viewport": 'gradientUnits="userSpaceOnUse" x1="10%" y1="0" x2="40%" y2="20%"',
    "user space, reaching past the shape": 'gradientUnits="userSpaceOnUse" x1="-100" y1="0" x2="400" y2="0"',
    "gradientTransform rotate(90)": 'gradientTransform="rotate(90 0.5 0.5)"',
    "gradientTransform rotate(45)": 'gradientTransform="rotate(45 0.5 0.5)"',
    "gradientTransform translate": 'gradientTransform="translate(0.5,0)"',
    "gradientTransform scale": 'gradientTransform="scale(0.5 1)"',
    "gradientTransform skew and scale": 'gradientTransform="skewX(30) scale(0.5 1)"',
    "gradientTransform matrix in user space": 'gradientUnits="userSpaceOnUse" x1="0" x2="100" gradientTransform="matrix(0.8 0.6 -0.6 0.8 60 20)"',
    "reflect": 'gradientUnits="userSpaceOnUse" x1="10" y1="10" x2="60" y2="10" spreadMethod="reflect"',
    "repeat": 'gradientUnits="userSpaceOnUse" x1="10" y1="10" x2="54" y2="10" spreadMethod="repeat"',
    "reflect, diagonal, bounding box": 'x1="0.1" y1="0.1" x2="0.37" y2="0.3" spreadMethod="reflect"',
    "reflect with a transform": 'x1="0" x2="0.3" spreadMethod="reflect" gradientTransform="rotate(20)"',
}


@pytest.mark.parametrize("name", sorted(LINEAR))
@pytest.mark.parametrize("stops", [STOPS, THREE], ids=["two stops", "three stops with opacity"])
def test_a_linear_gradient_is_painted_as_in_chromium(convert: Convert, browser, tmp_path: Path, name: str, stops: str) -> None:
    assert measured(convert, browser, tmp_path, lg(LINEAR[name], stops), WIDE_RECT, WIDE) <= EXACT


def test_what_the_stops_say_for_a_short_vector_and_for_repeat(convert: Convert) -> None:
    """Positions are computed from the SVG: the vector 10..110 covers the first half of the 200 px box, then the last colour pads."""
    _, root = convert(WIDE_RECT, defs=lg('gradientUnits="userSpaceOnUse" x1="10" y1="10" x2="110" y2="10"'))
    grad = gradient(shapes(root)[0])
    assert [(s.pos, s.rgb) for s in grad.stops] == [(0.0, (255, 0, 0)), (0.5, (0, 0, 255)), (1.0, (0, 0, 255))] and grad.angle == 0
    _, root = convert(WIDE_RECT, defs=lg('gradientUnits="userSpaceOnUse" x1="10" y1="10" x2="110" y2="10" spreadMethod="repeat"'))
    assert [(s.pos, s.rgb) for s in gradient(shapes(root)[0]).stops] == [(0.0, (255, 0, 0)), (0.5, (0, 0, 255)), (0.5, (255, 0, 0)), (1.0, (0, 0, 255))]
    _, root = convert(WIDE_RECT, defs=lg('gradientUnits="userSpaceOnUse" x1="10" y1="10" x2="110" y2="10" spreadMethod="reflect"'))
    assert [(s.pos, s.rgb) for s in gradient(shapes(root)[0]).stops] == [(0.0, (255, 0, 0)), (0.5, (0, 0, 255)), (1.0, (255, 0, 0))]


def inside_rotated(centre: Tuple[float, float], width: float, height: float, degrees: float) -> List[Tuple[int, int]]:
    """Points well inside a rectangle turned about its centre."""
    cos, sin = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return [(round(centre[0] + u * width * cos - v * height * sin), round(centre[1] + u * width * sin + v * height * cos))
            for u in (-0.4, -0.2, 0.0, 0.2, 0.4) for v in (-0.35, 0.0, 0.35)]


@pytest.mark.parametrize("attributes", ["", 'gradientUnits="userSpaceOnUse" x1="80" y1="0" x2="200" y2="40"', 'x2="0.5" spreadMethod="reflect"'])
@pytest.mark.parametrize("wrap", ['<rect x="60" y="60" width="200" height="100" fill="url(#g)" transform="rotate(30 160 110)"/>',
                                  '<g transform="rotate(30 160 110)"><rect x="60" y="60" width="200" height="100" fill="url(#g)"/></g>',
                                  '<g transform="translate(160 110)"><g transform="rotate(30)"><use href="#r" x="-100" y="-50"/></g></g>'],
                         ids=["own transform", "group", "use"])
def test_a_gradient_turns_with_its_shape(convert: Convert, browser, tmp_path: Path, attributes: str, wrap: str) -> None:
    """The frame of the turned 200 x 100 rectangle is its bounding box, 223.2 x 186.6 round (160, 110)."""
    defs = lg(attributes) + '<rect id="r" width="200" height="100" fill="url(#g)"/>'
    w, h = 200 * math.cos(math.pi / 6) + 100 * math.sin(math.pi / 6), 200 * math.sin(math.pi / 6) + 100 * math.cos(math.pi / 6)
    box = (160 - w / 2, 110 - h / 2, w, h)
    assert measured(convert, browser, tmp_path, defs, wrap, box, inside_rotated((160, 110), 200, 100, 30)) <= EXACT


@pytest.mark.parametrize("transform, box", [("scale(2 1)", (20, 10, 200, 100)), ("matrix(1 0 0.5 1 0 0)", (15, 10, 150, 100)),
                                           ("scale(-1 1) translate(-220 0)", (110, 10, 100, 100))])
def test_a_gradient_under_a_stretching_skewing_or_mirroring_transform(convert: Convert, browser, tmp_path: Path, transform: str, box) -> None:
    body = f'<rect x="10" y="10" width="100" height="100" fill="url(#g)" transform="{transform}"/>'
    points = [(box[0] + round(box[2] * fx), box[1] + round(box[3] * 0.5)) for fx in (0.3, 0.4, 0.5, 0.6, 0.7)]
    assert measured(convert, browser, tmp_path, lg('x1="0" y1="0" x2="1" y2="1"'), body, box, points) <= EXACT


@pytest.mark.parametrize("attributes", ['gradientUnits="userSpaceOnUse" x1="10" y1="0" x2="110" y2="0"', 'x1="0" y1="0" x2="1" y2="1"',
                                        'x2="0.25" spreadMethod="repeat"'])
def test_a_gradient_stroke_follows_the_same_rules(convert: Convert, browser, tmp_path: Path, attributes: str) -> None:
    """Sampled on the 30 px outline of the rectangle (top and bottom edges)."""
    body = '<rect x="30" y="30" width="200" height="100" fill="none" stroke-width="30" stroke="url(#g)"/>'
    points = [(x, y) for x in (40, 75, 110, 150, 185, 220) for y in (30, 130)]
    assert measured(convert, browser, tmp_path, lg(attributes), body, (30, 30, 200, 100), points, stroke=True) <= EXACT


RADIAL_EXACT = {  # the gradient is, in the unit square of the box, a circle round the middle with its focal point there
    "bounding box of a square": ("", SQUARE_RECT, SQUARE),
    "bounding box of a wide rectangle (an ellipse)": ("", WIDE_RECT, WIDE),
    "small radius pads": ('r="0.2"', SQUARE_RECT, SQUARE),
    "radius in per cent on a wide rectangle": ('cx="50%" cy="50%" r="30%"', WIDE_RECT, WIDE),
    "radius beyond the corners": ('r="0.9"', WIDE_RECT, WIDE),
    "focal radius": ('r="0.9" fr="0.2"', WIDE_RECT, WIDE),
    "reflect": ('r="0.25" spreadMethod="reflect"', WIDE_RECT, WIDE),
    "repeat in user space on a square": ('gradientUnits="userSpaceOnUse" cx="60" cy="60" r="33" spreadMethod="repeat"', SQUARE_RECT, SQUARE),
    "gradientTransform scaling about the middle": ('gradientTransform="translate(0.5 0.5) scale(0.6) translate(-0.5 -0.5)"', WIDE_RECT, WIDE),
    "gradientTransform rotate on a square": ('gradientTransform="rotate(30 0.5 0.5)" r="0.4"', SQUARE_RECT, SQUARE),
    "on an ellipse": ('r="0.5"', '<ellipse cx="120" cy="80" rx="100" ry="50" fill="url(#g)"/>', (20, 30, 200, 100)),
    "on a circle": ('r="0.4"', '<circle cx="80" cy="80" r="60" fill="url(#g)"/>', (20, 20, 120, 120)),
    "under a stretching transform": ('', '<g transform="translate(20 10) scale(1.5 0.8)"><rect x="10" y="10" width="100" height="100" fill="url(#g)"/></g>',
                                     (35, 18, 150, 80)),
    "a focal point with the radius of the corner ellipse": ('fx="0.3" fy="0.4" r="0.70710678"', WIDE_RECT, WIDE),
}


@pytest.mark.parametrize("name", sorted(RADIAL_EXACT))
def test_a_radial_gradient_round_the_middle_of_the_box_is_painted_as_in_chromium(convert: Convert, browser, tmp_path: Path, name: str) -> None:
    attributes, body, box = RADIAL_EXACT[name]
    inner = (box[0] + box[2] // 5, box[1] + box[3] // 5, box[2] * 3 // 5, box[3] * 3 // 5)  # inside an ellipse too
    result, root = convert(body, defs=rg(attributes))
    assert result.stats["gradients_approximate"] == 0
    assert measured(convert, browser, tmp_path, rg(attributes), body, box, grid(*inner)) <= EXACT


@pytest.mark.parametrize("attributes, focus, end", [
    ('r="0.5"', (0.5, 0.5, 0.5, 0.5), 0.70711), ('r="0.25"', (0.5, 0.5, 0.5, 0.5), 0.35355), ('cx="40%" cy="35%" r="65%"', (0.4, 0.35, 0.6, 0.65), 0.91924),
    ('cx="0.2" cy="0.2" r="0.5"', (0.2, 0.2, 0.8, 0.8), 0.70711), ('fx="0.3" fy="0.5"', (0.3, 0.5, 0.7, 0.5), 0.70711),
])
def test_the_focal_point_is_the_focus_point_and_the_radius_is_in_the_stops(convert: Convert, attributes: str, focus, end: float) -> None:
    """``fillToRect`` shrinks to the focal point; the stop at r lies at r / 0.7071 (the last stop of a path gradient lies on the corners)."""
    _, root = convert(WIDE_RECT, defs=rg(attributes))
    grad = gradient(shapes(root)[0])
    assert grad.path == "circle" and grad.focus == pytest.approx(focus, abs=0.00002)
    assert [s.pos for s in grad.stops] == pytest.approx([0.0, end, 1.0], abs=0.00002)
    assert shapes(root)[0].find(f".//{A}gradFill/{A}tileRect") is None


APPROXIMATE = {  # name: (attributes, body, box, largest difference found /255, bound asserted)
    "centre off the middle (45% 40%, r 60%)": ('cx="45%" cy="40%" r="60%"', WIDE_RECT, WIDE, 37, 45),
    "a highlight (35% 30%, r 65%)": ('cx="35%" cy="30%" r="65%"', SQUARE_RECT, SQUARE, 69, 80),
    "focal point 0.2 r from the centre": ('fx="0.4" fy="0.5"', SQUARE_RECT, SQUARE, 11, 20),
    "focal point 0.57 r from the centre": ('fx="0.3" fy="0.3"', SQUARE_RECT, SQUARE, 40, 50),
    "a circle in user space on a 2:1 box": ('gradientUnits="userSpaceOnUse" cx="110" cy="60" r="60"', WIDE_RECT, WIDE, 72, 85),
    "a circle in user space on a 4:3 box": ('gradientUnits="userSpaceOnUse" cx="110" cy="85" r="80"', '<rect x="10" y="10" width="200" height="150" fill="url(#g)"/>',
                                            (10, 10, 200, 150), 34, 45),
    "centre outside the shape": ('gradientUnits="userSpaceOnUse" cx="0" cy="0" r="150"', WIDE_RECT, WIDE, 53, 65),
    "centre far outside the shape": ('gradientUnits="userSpaceOnUse" cx="-300" cy="60" r="520"', WIDE_RECT, WIDE, 2, 8),
}


@pytest.mark.parametrize("name", sorted(APPROXIMATE))
def test_a_radial_gradient_a_path_gradient_cannot_draw_is_counted_and_its_error_is_bounded(convert: Convert, browser, tmp_path: Path, name: str) -> None:
    """A path gradient has one outline (the ellipse through the corners of the box) and one focus point: other centres and other
    shapes of ring are drawn with the focus in the right place and the nearest rings."""
    attributes, body, box, _, bound = APPROXIMATE[name]
    result, _ = convert(body, defs=rg(attributes))
    assert result.stats["gradients_approximate"] == 1
    assert measured(convert, browser, tmp_path, rg(attributes), body, box) <= bound


def test_a_radial_gradient_seen_from_outside_is_a_linear_gradient_along_the_ray_to_the_middle(convert: Convert) -> None:
    _, root = convert(WIDE_RECT, defs=rg('gradientUnits="userSpaceOnUse" cx="-300" cy="60" r="520"'))
    grad = gradient(shapes(root)[0])
    assert grad.path is None and grad.angle == pytest.approx(0)
    assert [(s.pos, s.rgb) for s in grad.stops] == [(0.0, (103, 0, 152)), (1.0, (5, 0, 250))], "310/520 and 510/520 of the way from red to blue"


@pytest.mark.parametrize("defs, expected", [
    (rg('r="0"'), ((0, 0, 255), 1.0)), (lg('x1="0.5" x2="0.5"'), ((0, 0, 255), 1.0)), (lg('gradientUnits="userSpaceOnUse" x1="5" y1="5" x2="5" y2="5"'), ((0, 0, 255), 1.0)),
    (lg("", '<stop offset="0.3" stop-color="#0a0" stop-opacity="0.5"/>'), ((0, 170, 0), 0.5)), (rg('fr="0.6"'), ((0, 0, 255), 1.0)),
    (lg('gradientUnits="userSpaceOnUse" x1="300" x2="350"'), ((255, 0, 0), 1.0)),
    (lg("", '<stop offset="0" stop-color="#00f"/><stop offset="1" stop-color="#00f"/>'), ((0, 0, 255), 1.0)),
])
def test_a_gradient_that_does_not_vary_over_the_shape_is_a_plain_colour(convert: Convert, defs: str, expected) -> None:
    """r = 0 and a zero-length vector paint the last stop (SVG); one stop paints that stop; a vector wholly beside the shape pads."""
    result, root = convert(WIDE_RECT, defs=defs)
    assert solid(shapes(root)[0]) == (expected[0], pytest.approx(expected[1])) and result.stats["gradients_flattened"] == 1


@pytest.mark.parametrize("defs, body", [
    (lg("", ""), WIDE_RECT), (rg("", ""), WIDE_RECT),
    (lg(""), '<line x1="10" y1="50" x2="200" y2="50" stroke="url(#g)" stroke-width="10"/>'),
    (lg(""), '<path d="M50 10 V200" fill="none" stroke="url(#g)" stroke-width="10"/>'),
])
def test_a_gradient_without_stops_or_a_box_gradient_on_a_shape_without_area_paints_nothing(convert: Convert, browser, tmp_path: Path, defs: str, body: str) -> None:
    """Chromium paints nothing either (the picture stays white)."""
    _, root = convert(body + '<rect x="300" y="250" width="5" height="5"/>', defs=defs)
    shape = shapes(root)[0]
    assert outline(shape).kind == "none" and (fill_kind(shape) == "none" or "<line" in body), "a line has no area: its (black) fill shows nothing"
    assert render(browser, body, tmp_path, defs).getextrema() == ((255, 255), (255, 255), (255, 255))


def test_a_user_space_gradient_on_a_line_varies_along_it(convert: Convert, browser, tmp_path: Path) -> None:
    body = '<line x1="10" y1="50" x2="210" y2="50" stroke="url(#g)" stroke-width="20"/>'
    defs = lg('gradientUnits="userSpaceOnUse" x1="10" y1="0" x2="110" y2="0"')
    points = [(x, 50) for x in (20, 50, 80, 120, 160, 200)]
    assert measured(convert, browser, tmp_path, defs, body, (10, 50, 200, 0), points, stroke=True) <= EXACT


def test_stops_are_read_as_svg_defines_them(convert: Convert) -> None:
    """An offset below its predecessor is raised to it; ``currentColor`` is the stop's inherited ``color``; a colour's alpha counts."""
    stops = ('<stop offset="0" stop-color="red"/><stop offset="0.5" stop-color="green"/><stop offset="0.3" stop-color="blue"/>'
             '<stop offset="1" stop-color="#fff"/>')
    _, root = convert(WIDE_RECT, defs=lg("", stops))
    assert [(s.pos, s.rgb) for s in gradient(shapes(root)[0]).stops] == [(0.0, (255, 0, 0)), (0.5, (0, 128, 0)), (0.5, (0, 0, 255)), (1.0, (255, 255, 255))]
    defs = ('<linearGradient id="g" color="#0a0"><stop offset="0" stop-color="currentColor"/><stop offset="0.5" stop-color="currentColor" color="#f0f"/>'
            '<stop offset="1" stop-color="rgba(0,0,255,0.5)" stop-opacity="0.5"/></linearGradient>')
    _, root = convert(WIDE_RECT, defs=defs)
    assert [(s.rgb, s.alpha) for s in gradient(shapes(root)[0]).stops] == [((0, 170, 0), 1.0), ((255, 0, 255), 1.0), ((0, 0, 255), 0.25)]


def test_the_opacity_of_the_shape_multiplies_every_planned_stop(convert: Convert) -> None:
    body = '<g opacity="0.5"><rect x="10" y="10" width="200" height="100" fill="url(#g)" fill-opacity="0.5" stroke="url(#g)" stroke-width="8" stroke-opacity="0.8"/></g>'
    _, root = convert(body, defs=lg('x1="0.2" x2="0.8"', THREE))
    shape = shapes(root)[0]
    assert [s.alpha for s in gradient(shape).stops] == pytest.approx([0.25, 0.25, 0.125, 0.25, 0.25])
    assert [s.alpha for s in line_gradient(shape).stops] == pytest.approx([0.4, 0.4, 0.2, 0.4, 0.4])


def test_href_templates_give_geometry_only_to_the_same_kind_and_stops_to_any(convert: Convert, browser, tmp_path: Path) -> None:
    defs = (f'<linearGradient id="base" x1="0.2" x2="0.6" gradientTransform="rotate(30)" spreadMethod="reflect">{THREE}</linearGradient>'
            '<radialGradient id="mid" href="#base" r="0.3"/><linearGradient id="g" xlink:href="#mid" y2="0.2"/>')
    assert measured(convert, browser, tmp_path, defs, WIDE_RECT, WIDE) <= EXACT
    radial = defs.replace('<linearGradient id="g" xlink:href="#mid" y2="0.2"/>', '').replace('id="mid"', 'id="g"')
    _, root = convert(SQUARE_RECT, defs=radial)
    grad = gradient(shapes(root)[0])
    assert grad.path == "circle" and len(grad.stops) > 4, "the radial gradient takes the stops, the transform and reflect, not the vector"


@pytest.mark.parametrize("stops, expected", [
    ('<stop offset="-1" stop-color="red"/><stop offset="2" stop-color="blue"/>', [(0.0, (255, 0, 0)), (1.0, (0, 0, 255))]),
    ('<stop offset="25%" stop-color="red"/><stop offset="0.75" stop-color="blue"/>', [(0.0, (255, 0, 0)), (0.25, (255, 0, 0)), (0.75, (0, 0, 255)), (1.0, (0, 0, 255))]),
    ('<stop stop-color="red"/><stop offset="1" stop-color="blue"/>', [(0.0, (255, 0, 0)), (1.0, (0, 0, 255))]),
    ('<stop offset="0.5" stop-color="red"/><stop offset="0.5" stop-color="blue"/>', [(0.0, (255, 0, 0)), (0.5, (255, 0, 0)), (0.5, (0, 0, 255)), (1.0, (0, 0, 255))]),
    ('<stop offset="0" style="stop-color:#f00"/><stop offset="bogus" stop-color="lime"/><stop offset="1" style="stop-color:rgb(0,0,255)"/>',
     [(0.0, (0, 255, 0)), (1.0, (0, 0, 255))]),  # an invalid offset is 0: red is covered at once
])
def test_stop_offsets_are_clamped_and_the_ends_are_padded(convert: Convert, stops: str, expected) -> None:
    """The colour before the first stop is the first stop's, after the last the last's: written as stops at 0 and 1."""
    _, root = convert(WIDE_RECT, defs=lg("", stops))
    assert [(s.pos, s.rgb) for s in gradient(shapes(root)[0]).stops] == expected


def test_stop_opacity_from_attribute_style_and_class(convert: Convert) -> None:
    defs = ('<style>.s{stop-color:#ff0;stop-opacity:0.25}</style><linearGradient id="g"><stop offset="0" stop-color="#f00" stop-opacity="0.5"/>'
            '<stop offset="0.5" style="stop-color:#0f0;stop-opacity:.75"/><stop offset="1" class="s"/></linearGradient>')
    _, root = convert(WIDE_RECT, defs=defs)
    assert [(s.rgb, s.alpha) for s in gradient(shapes(root)[0]).stops] == [((255, 0, 0), 0.5), ((0, 255, 0), 0.75), ((255, 255, 0), 0.25)]

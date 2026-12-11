"""Rows of group ``shapes`` that stay pending: ellipse, degenerate, geometry-properties, and unit edges of rect/circle.

Passing tests record what works; ``D-candidate`` xfails state the correct behaviour (strict: they flip loudly once fixed).
"""
from __future__ import annotations

from typing import Callable

import pytest

from conftest import Converted, shapes
from features.shapegeom import adjust, commands, corners, draws_something, frame_px, only, preset

TOL = 0.01
Convert = Callable[..., Converted]


def _d(reason: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(strict=True, reason=f"D-candidate: {reason}")


# --- shapes.ellipse ---------------------------------------------------------------------------

@pytest.mark.parametrize("cx, cy, rx, ry", [(100, 80, 40, 20), (50, 50, 10, 30), (0.5, 0.5, 0.25, 0.75)])
def test_ellipse_is_a_preset_ellipse_on_its_bounding_box(convert: Convert, cx: float, cy: float, rx: float, ry: float) -> None:
    _, root = convert(f'<ellipse cx="{cx}" cy="{cy}" rx="{rx}" ry="{ry}" fill="red"/>')
    shape = only(root)
    assert preset(shape) == "ellipse"
    assert frame_px(shape) == pytest.approx((cx - rx, cy - ry, 2 * rx, 2 * ry), abs=TOL)


@_d("SVG 2 rx/ry auto: a missing radius takes the other one, so rx=40 alone is a circle of radius 40 (converter draws a flat 1 EMU line)")
@pytest.mark.parametrize("attributes, r", [('rx="40"', 40), ('ry="20"', 20), ('rx="40" ry="auto"', 40), ('rx="auto" ry="20"', 20)])
def test_ellipse_with_one_radius_is_a_circle(convert: Convert, attributes: str, r: float) -> None:
    _, root = convert(f'<ellipse cx="100" cy="80" {attributes} fill="red"/>')
    shape = only(root)
    assert frame_px(shape) == pytest.approx((100 - r, 80 - r, 2 * r, 2 * r), abs=TOL)


# --- shapes.degenerate ------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    '<rect x="10" y="10" width="0" height="50" fill="red"/>',
    '<rect x="10" y="10" width="50" height="0" fill="red"/>',
    '<rect x="10" y="10" width="50" fill="red"/>',
    '<circle cx="50" cy="50" r="0" fill="red"/>',
    '<ellipse cx="50" cy="50" rx="0" ry="10" fill="red"/>',
    '<polygon points="10,20" fill="red"/>',
])
def test_zero_sized_shapes_without_a_stroke_cover_no_area(convert: Convert, body: str) -> None:
    """Whatever the converter emits for them paints nothing."""
    _, root = convert(f'<rect width="5" height="5" fill="green"/>{body}')
    assert [s for s in shapes(root) if draws_something(s)] == [only_visible(root)]


def only_visible(root):  # the companion square
    return next(s for s in shapes(root) if frame_px(s)[2] == pytest.approx(5, abs=TOL))


@_d("zero-sized shapes must draw nothing, even with a stroke (SVG 1.1 9.2: a zero width/height disables the rect); the converter draws the stroked edge")
@pytest.mark.parametrize("body", [
    '<rect x="10" y="10" width="0" height="50" stroke="blue" stroke-width="4"/>',
    '<rect x="10" y="10" width="50" height="0" stroke="blue" stroke-width="4"/>',
    '<rect x="10" y="10" width="50" stroke="blue" stroke-width="4"/>',
    '<ellipse cx="50" cy="50" rx="30" ry="0" stroke="blue" stroke-width="4"/>',
])
def test_zero_sized_shapes_with_a_stroke_draw_nothing(convert: Convert, body: str) -> None:
    _, root = convert(f'<rect width="5" height="5" fill="green"/>{body}')
    assert len([s for s in shapes(root) if draws_something(s)]) == 1


@_d("a negative width/height is an error and the rect is not rendered; the converter draws it with the absolute value, moved")
@pytest.mark.parametrize("attributes", ['width="-5" height="50"', 'width="50" height="-5"', 'width="-50" height="-50"'])
def test_negative_rect_size_draws_nothing(convert: Convert, attributes: str) -> None:
    _, root = convert(f'<rect width="5" height="5" fill="green"/><rect x="10" y="10" {attributes} fill="red"/>')
    assert len([s for s in shapes(root) if draws_something(s)]) == 1


@_d("a negative circle r is an error and the circle is not rendered")
def test_negative_radius_draws_nothing(convert: Convert) -> None:
    _, root = convert('<rect width="5" height="5" fill="green"/><circle cx="50" cy="50" r="-3" stroke="blue" fill="red"/>')
    assert len([s for s in shapes(root) if draws_something(s)]) == 1


def test_negative_corner_radius_is_ignored(convert: Convert) -> None:
    """A negative rx is invalid and treated as auto, so the rect has square corners."""
    _, root = convert('<rect x="10" y="10" width="50" height="50" rx="-5"/>')
    assert preset(only(root)) == "rect"


def test_zero_corner_radii_give_a_plain_rect(convert: Convert) -> None:
    _, root = convert('<rect x="10" y="10" width="50" height="50" rx="0" ry="0"/>')
    assert preset(only(root)) == "rect"


@_d("rx=10 with an explicit ry=0 means no rounding (a zero radius disables the corners); the converter rounds with rx for both")
@pytest.mark.parametrize("attributes", ['rx="10" ry="0"', 'rx="0" ry="10"'])
def test_one_zero_corner_radius_disables_rounding(convert: Convert, attributes: str) -> None:
    _, root = convert(f'<rect x="10" y="10" width="50" height="50" {attributes}/>')
    assert preset(only(root)) == "rect"


@pytest.mark.parametrize("tag", ["polyline", "polygon"])
def test_trailing_odd_coordinate_is_dropped(convert: Convert, tag: str) -> None:
    """``10 20 60 70 110 30 40``: the lone 40 has no partner and is ignored."""
    _, root = convert(f'<{tag} points="10 20 60 70 110 30 40" fill="red" stroke="blue"/>')
    (listing,) = commands(only(root))
    assert corners(listing)[:3] == [pytest.approx(p, abs=TOL) for p in [(10, 20), (60, 70), (110, 30)]]
    assert all(c == pytest.approx((10, 20), abs=TOL) for c in corners(listing)[3:])


@_d("a bad token in points ends the list (SVG 1.1 F.2: render up to the error): 10,20 60,70 abc 5,5 7,7 is the segment (10,20)-(60,70); the converter skips 'abc' and keeps the later points")
def test_points_stop_at_the_first_bad_token(convert: Convert) -> None:
    _, root = convert('<polyline points="10,20 60,70 abc 5,5 7,7" fill="none" stroke="blue"/>')
    (listing,) = commands(only(root))
    assert corners(listing) == [pytest.approx((10, 20), abs=TOL), pytest.approx((60, 70), abs=TOL)]


# --- shapes.geometry-properties ---------------------------------------------------------------

@_d("SVG 2 geometry properties given in CSS are ignored: the rect below is expected at (10,20,100,50) but vanishes into a 1 EMU shape at the origin")
def test_rect_geometry_from_the_style_attribute(convert: Convert) -> None:
    _, root = convert('<rect style="x:10px;y:20px;width:100px;height:50px" fill="red"/>')
    assert frame_px(only(root)) == pytest.approx((10, 20, 100, 50), abs=TOL)


@_d("circle cx/cy/r from a style sheet are ignored")
def test_circle_geometry_from_a_style_sheet(convert: Convert) -> None:
    _, root = convert('<style>circle{cx:100px;cy:80px;r:30px}</style><circle fill="red"/>')
    assert frame_px(only(root)) == pytest.approx((70, 50, 60, 60), abs=TOL)


@_d("ellipse cx/cy/rx/ry from the style attribute are ignored")
def test_ellipse_geometry_from_the_style_attribute(convert: Convert) -> None:
    _, root = convert('<ellipse style="cx:100px;cy:80px;rx:40px;ry:20px" fill="red"/>')
    assert frame_px(only(root)) == pytest.approx((60, 60, 80, 40), abs=TOL)


@_d("rx/ry from a style sheet are ignored (the rect stays square-cornered)")
def test_rounded_corners_from_a_style_sheet(convert: Convert) -> None:
    _, root = convert('<style>rect{rx:10px}</style><rect x="10" y="20" width="100" height="50" fill="red"/>')
    shape = only(root)
    assert (preset(shape), adjust(shape)) == ("roundRect", 20000)


@_d("width in the style attribute must override the width attribute (CSS beats presentation attributes); it is ignored")
def test_style_width_overrides_the_attribute(convert: Convert) -> None:
    _, root = convert('<rect x="10" y="20" width="100" height="50" style="width:200px" fill="red"/>')
    assert frame_px(only(root)) == pytest.approx((10, 20, 200, 50), abs=TOL)


@_d("the d property (style=\"d:path('...')\") is ignored; the path is expected to draw the triangle")
def test_path_data_from_the_d_property(convert: Convert) -> None:
    _, root = convert('<rect width="5" height="5" fill="green"/><path style="d:path(\'M10 10 L50 10 L50 50 Z\')" fill="red"/>')
    triangle = [s for s in shapes(root) if frame_px(s)[2] > 6]
    assert len(triangle) == 1 and frame_px(triangle[0]) == pytest.approx((10, 10, 40, 40), abs=TOL)


# --- length units outside the rows' notes -----------------------------------------------------

@_d("em must resolve against the element's font-size (20px here, so 2em = 40 px); the converter uses a fixed 12 px em")
def test_em_follows_the_font_size(convert: Convert) -> None:
    _, root = convert('<rect width="2em" height="1em" font-size="20px" fill="red"/>')
    assert frame_px(only(root)) == pytest.approx((0, 0, 40, 20), abs=TOL)


@_d("a percentage r refers to the normalised diagonal sqrt((w^2+h^2)/2) = 353.55 px of the viewport, so 10% = 35.36 px; the converter uses the width (40 px)")
def test_circle_radius_percentage_uses_the_normalised_diagonal(convert: Convert) -> None:
    _, root = convert('<circle cx="100" cy="100" r="10%" fill="red"/>')
    assert frame_px(only(root))[2] == pytest.approx(2 * 35.3553, abs=0.05)

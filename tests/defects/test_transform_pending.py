"""Rows of group ``transform`` that stay pending: css-transform and origin; plus a scale defect outside the scale note.

``D-candidate`` xfails state the correct behaviour (strict: they flip loudly once fixed).
"""
from __future__ import annotations

import math
from typing import Callable

import pytest

from conftest import Converted
from features.shapegeom import adjust, frame_px, only, preset
from features.transform_math import Matrix, apply, assert_outline, compose, rect_corners, rotate, scale, skew_x, translate

Convert = Callable[..., Converted]
TOL = 0.01
BODY = 'x="20" y="10" width="100" height="40" fill="#ff0000"'


def _d(reason: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(strict=True, reason=f"D-candidate: {reason}")


# --- transform.css-transform ------------------------------------------------------------------

CSS_CASES = {
    "translate": ("translate(30px, 40px)", translate(30, 40)),
    "translateX-translateY": ("translateX(30px) translateY(40px)", translate(30, 40)),
    "rotate-deg": ("rotate(30deg)", rotate(30)),
    "rotate-rad": ("rotate(1rad)", rotate(math.degrees(1))),
    "rotate-turn": ("rotate(0.25turn)", rotate(90)),
    "scale": ("scale(2)", scale(2)),
    "scale-two": ("scale(2, 0.5)", scale(2, 0.5)),
    "skewX": ("skewX(30deg)", skew_x(30)),
    "list": ("translate(10px, 20px) scale(2)", compose(translate(10, 20), scale(2))),
    "matrix": ("matrix(1.2, 0.3, -0.4, 0.9, 15, -7)", (1.2, 0.3, -0.4, 0.9, 15, -7)),
}


@_d("the CSS transform property (style attribute) is ignored: the rect stays where it is, with no warning")
@pytest.mark.parametrize("name", sorted(CSS_CASES))
def test_css_transform_in_the_style_attribute(convert: Convert, name: str) -> None:
    text, matrix = CSS_CASES[name]
    _, root = convert(f'<rect {BODY} style="transform:{text}"/>')
    assert_outline(only(root), apply(matrix, rect_corners()))


@_d("the CSS transform property from a style sheet is ignored")
@pytest.mark.parametrize("name", ["translate", "rotate-deg", "scale"])
def test_css_transform_from_a_style_sheet(convert: Convert, name: str) -> None:
    text, matrix = CSS_CASES[name]
    _, root = convert(f'<style>rect.t{{transform:{text}}}</style><rect class="t" {BODY}/>')
    assert_outline(only(root), apply(matrix, rect_corners()))


@pytest.mark.parametrize("text, matrix", [("rotate(30deg)", rotate(30)), ("skewX(30deg)", skew_x(30)), ("rotate(30)", rotate(30))])
def test_deg_unit_in_the_transform_attribute(convert: Convert, text: str, matrix: Matrix) -> None:
    """CSS-syntax angles with deg are accepted in the transform attribute."""
    _, root = convert(f'<rect {BODY} transform="{text}"/>')
    assert_outline(only(root), apply(matrix, rect_corners()))


@_d("rad and turn angle units in the transform attribute are read as degrees (rotate(0.25turn) turns by 0.25 degrees)")
@pytest.mark.parametrize("text, matrix", [("rotate(1rad)", rotate(math.degrees(1))), ("rotate(0.25turn)", rotate(90)), ("rotate(100grad)", rotate(90))])
def test_other_angle_units_in_the_transform_attribute(convert: Convert, text: str, matrix: Matrix) -> None:
    _, root = convert(f'<rect {BODY} transform="{text}"/>')
    assert_outline(only(root), apply(matrix, rect_corners()))


# --- transform.origin -------------------------------------------------------------------------


@_d("transform-origin is ignored: rotate(90) with transform-origin 70px 30px turns about (0,0) instead of (70,30)")
@pytest.mark.parametrize("carrier", ['style="transform-origin:70px 30px"', 'transform-origin="70px 30px"', 'transform-origin="70 30"'])
def test_transform_origin_shifts_the_centre_of_a_transform_attribute(convert: Convert, carrier: str) -> None:
    _, root = convert(f'<rect {BODY} transform="rotate(90)" {carrier}/>')
    assert_outline(only(root), apply(rotate(90, 70, 30), rect_corners()))


@_d("CSS transform together with transform-origin is ignored (see css-transform)")
def test_css_transform_about_an_origin(convert: Convert) -> None:
    _, root = convert(f'<rect {BODY} style="transform:rotate(90deg);transform-origin:70px 30px"/>')
    assert_outline(only(root), apply(rotate(90, 70, 30), rect_corners()))


@_d("transform-box:fill-box with transform-origin:center rotates about the element's own centre (70,30)")
def test_transform_box_fill_box_centre(convert: Convert) -> None:
    _, root = convert(f'<rect {BODY} transform="rotate(90)" style="transform-box:fill-box;transform-origin:center"/>')
    assert_outline(only(root), apply(rotate(90, 70, 30), rect_corners()))


# --- a scale defect outside the scale note -----------------------------------------------------

@_d("a rounded rect under a non-uniform scale keeps circular corners (roundRect with adj 25000: radius 10 px) instead of the 20 x 10 px elliptical corners the scale gives")
def test_non_uniform_scale_of_a_rounded_rect_makes_elliptical_corners(convert: Convert) -> None:
    _, root = convert('<rect x="20" y="10" width="100" height="40" rx="10" fill="red" transform="scale(2 1)"/>')
    shape = only(root)
    assert frame_px(shape) == pytest.approx((40, 10, 200, 40), abs=TOL)
    assert preset(shape) != "roundRect" or adjust(shape) == 0, "circular corners"

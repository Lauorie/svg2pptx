"""Gradients no renderer can take at face value: vectors and transforms that underflow, overflow or are not numbers; opacity 0.

Chromium (the reference) reads gradient numbers as single-precision floats: a vector of ``1e-200`` is a vector of zero
length (the last stop everywhere), a ``gradientTransform`` that is not invertible - also once rounded to floats -
paints nothing, and one that breaks the attribute grammar (a unit, an unknown function, a number too large for a float)
is ignored as a whole. None of them may end a conversion. Every case is compared with Chromium's picture.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional, Tuple

import pytest
from lxml import etree

from conftest import Converted, shapes
from features.paintkit import (
    Colour,
    fill_kind,
    gradient,
    linear_parameter,
    max_difference,
    over_white,
    radial_parameter,
    render,
    solid,
    stop_colour,
)

Convert = Callable[..., Converted]
STOPS = '<stop offset="0" stop-color="#ff0000"/><stop offset="1" stop-color="#0000ff"/>'
BOX = (10, 10, 100, 50)
RECT = '<rect x="10" y="10" width="100" height="50" fill="url(#g)"/>'
POINTS = ((15, 35), (60, 35), (105, 35), (60, 13), (35, 50))
WHITE = (255, 255, 255)
EXACT = 8


def painted(shape: etree._Element, box: Tuple[int, int, int, int], point: Tuple[int, int]) -> Colour:
    """The colour the written fill of ``shape`` (frame ``box``) has at the middle of a pixel, over a white page."""
    kind = fill_kind(shape)
    if kind == "none":
        return WHITE
    if kind == "solid":
        return over_white(*solid(shape))
    grad = gradient(shape)
    parameter = linear_parameter if grad.path is None else radial_parameter
    return over_white(*stop_colour(grad.stops, parameter(grad, box[2], box[3], point[0] + 0.5 - box[0], point[1] + 0.5 - box[1])))


def worst(convert: Convert, browser: object, tmp_path: Path, defs: str, body: str = RECT, box: Tuple[int, int, int, int] = BOX) -> int:
    """Largest channel difference between the fill written for the first shape and Chromium's picture over ``POINTS``."""
    _, root = convert(body, defs=defs)
    picture = render(browser, body, tmp_path, defs)
    found = shapes(root)
    if not found:
        return max(max_difference(WHITE, picture.getpixel(point)) for point in POINTS)
    return max(max_difference(painted(found[0], box, point), picture.getpixel(point)) for point in POINTS)


def gradient_def(kind: str, attributes: str) -> str:
    return f'<{kind}Gradient id="g" {attributes}>{STOPS}</{kind}Gradient>'


VECTORS = {
    "the reviewer's case: x2 underflows to nothing when squared": ("linear", 'x2="1e-200"'),
    "the same in user space": ("linear", 'gradientUnits="userSpaceOnUse" x2="1e-200"'),
    "a vector too short for a float": ("linear", 'x1="0.5" x2="0.5" y2="1e-60"'),
    "a tiny but real vector pads": ("linear", 'x2="1e-30"'),
    "x2 that is not a number is the default": ("linear", 'x2="NaN"'),
    "x2 infinite is the default": ("linear", 'x2="Infinity"'),
    "a huge vector shows its first colour": ("linear", 'x2="1e300"'),
    "both ends huge": ("linear", 'gradientUnits="userSpaceOnUse" x1="1e30" x2="2e30"'),
    "radius underflows": ("radial", 'r="1e-200"'),
    "tiny radius": ("radial", 'r="1e-30"'),
    "huge radius": ("radial", 'r="1e300"'),
    "radius that is not a number": ("radial", 'r="NaN"'),
    "huge centre": ("radial", 'cx="1e300"'),
    "huge focal radius": ("radial", 'fr="1e300"'),
    "huge focal point": ("radial", 'fx="1e30"'),
}


@pytest.mark.parametrize("name", sorted(VECTORS))
def test_a_degenerate_gradient_vector_is_painted_as_chromium_paints_it(name: str, convert: Convert, browser: object, tmp_path: Path) -> None:
    assert worst(convert, browser, tmp_path, gradient_def(*VECTORS[name])) <= EXACT


TRANSFORMS = {
    "scale(1e-200)": "nothing: the transform is not invertible as floats",
    "scale(1e-46)": "nothing",
    "scale(0)": "nothing",
    "matrix(1 0 0 0 0 0)": "nothing",
    "scale(1e-38)": "padded",
    "scale(1e-22)": "padded",
    "matrix(1e-30 0 0 1e-30 0 0)": "padded",
    "scale(1e38)": "first colour",
    "scale(1e200)": "ignored: the number does not fit a float",
    "scale(1e39)": "ignored",
    "translate(1e39)": "ignored",
    "rotate(90 .5 .5) scale(1e200)": "ignored as a whole",
    "rotate(90deg .5 .5)": "ignored: a unit breaks the grammar",
    "bogus(1)": "ignored",
    "scale(2) bogus": "ignored as a whole",
    "rotate(90 .5 .5)": "applied",
}


@pytest.mark.parametrize("kind", ["linear", "radial"])
@pytest.mark.parametrize("transform", sorted(TRANSFORMS))
def test_a_degenerate_gradient_transform_is_painted_as_chromium_paints_it(kind: str, transform: str, convert: Convert, browser: object,
                                                                          tmp_path: Path) -> None:
    assert worst(convert, browser, tmp_path, gradient_def(kind, f'gradientTransform="{transform}"')) <= EXACT


@pytest.mark.parametrize("transform", ["scale(1e-200)", "scale(0)", "matrix(1 0 0 0 0 0)", "scale(1e-46)"])
def test_a_gradient_whose_transform_is_not_invertible_paints_nothing(transform: str, convert: Convert) -> None:
    body = RECT + '<rect x="200" y="10" width="20" height="20" fill="#00ff00"/>'
    _, root = convert(body, defs=gradient_def("linear", f'gradientTransform="{transform}"'))
    assert [fill_kind(shape) for shape in shapes(root)][-1] == "solid"
    assert all(fill_kind(shape) in ("none", "absent") for shape in shapes(root)[:-1])


@pytest.mark.parametrize("shape", [
    '<circle cx="60" cy="35" r="1e-200" fill="url(#g)" stroke="#000"/>',
    '<rect x="10" y="10" width="1e-300" height="50" fill="url(#g)" stroke="url(#g)"/>',
    '<path d="M10 10 L10.0000000000001 10 L10 10.0000000000001 Z" fill="url(#g)" stroke="url(#g)"/>',
    '<g transform="scale(1e-150)"><rect x="10" y="10" width="100" height="50" fill="url(#g)"/></g>',
    '<g transform="matrix(1e150 0 0 1e-150 0 0)"><rect x="10" y="10" width="100" height="50" fill="url(#g)"/></g>',
    '<line x1="10" y1="10" x2="10" y2="10" stroke="url(#g)" stroke-width="4"/>',
])
@pytest.mark.parametrize("definition", [
    gradient_def("linear", 'x2="1e-200"'), gradient_def("radial", 'r="1e-200" fx="1e30"'),
    gradient_def("radial", 'gradientUnits="userSpaceOnUse" cx="1e9" cy="-1e9" r="1e-9" gradientTransform="scale(1e30 1e-30)"'),
    gradient_def("linear", 'gradientUnits="userSpaceOnUse" x1="1e9" x2="-1e9" spreadMethod="repeat" gradientTransform="skewX(89.9999999)"'),
])
def test_no_degenerate_gradient_on_a_degenerate_shape_ends_the_conversion(shape: str, definition: str, converter, tmp_path: Path) -> None:
    from conftest import svg_document  # noqa: PLC0415

    body = shape + '<rect x="200" y="10" width="20" height="20" fill="#00ff00"/>'
    result = converter.convert_text(svg_document(body, defs=definition), tmp_path / "out.pptx")
    assert result.ok, result.error_message


# --- opacity 0 is 0 (it used to be read as "not set") ----------------------------------------------------------------

OPACITY_ZERO = {
    "fill-opacity 0": '<rect x="10" y="10" width="100" height="50" fill="url(#g)" fill-opacity="0"/>',
    "fill-opacity 0%": '<rect x="10" y="10" width="100" height="50" fill="url(#g)" fill-opacity="0%"/>',
    "opacity 0 on the shape": '<rect x="10" y="10" width="100" height="50" fill="url(#g)" opacity="0"/>',
    "opacity 0 on a group": '<g opacity="0"><rect x="10" y="10" width="100" height="50" fill="url(#g)"/></g>',
    "fill-opacity 0 from a style": '<rect x="10" y="10" width="100" height="50" fill="url(#g)" style="fill-opacity:0"/>',
    "fill-opacity 0 inherited": '<g fill-opacity="0"><rect x="10" y="10" width="100" height="50" fill="url(#g)"/></g>',
}


def alphas(shape: etree._Element) -> Tuple[float, ...]:
    return tuple(stop.alpha for stop in gradient(shape).stops)


@pytest.mark.parametrize("name", sorted(OPACITY_ZERO))
@pytest.mark.parametrize("kind", ["linear", "radial"])
def test_a_gradient_fill_with_opacity_zero_paints_nothing(name: str, kind: str, convert: Convert, browser: object, tmp_path: Path) -> None:
    body = OPACITY_ZERO[name]
    defs = gradient_def(kind, "")
    _, root = convert(body + '<rect x="200" y="10" width="20" height="20" fill="#00ff00"/>', defs=defs)
    picture = render(browser, body, tmp_path, defs)
    assert all(picture.getpixel(point) == WHITE for point in POINTS)  # Chromium paints nothing
    for shape in shapes(root)[:-1]:
        assert fill_kind(shape) in ("none", "absent") or set(alphas(shape)) == {0.0}, etree.tostring(shape)[:400]


def test_a_gradient_outline_with_stroke_opacity_zero_paints_nothing_and_the_fill_stays(convert: Convert) -> None:
    body = '<rect x="10" y="10" width="100" height="50" fill="url(#g)" stroke="url(#g)" stroke-width="8" stroke-opacity="0"/>'
    _, root = convert(body, defs=gradient_def("linear", ""))
    shape = shapes(root)[0]
    assert alphas(shape) == (1.0, 1.0)
    line = shape.find("{http://schemas.openxmlformats.org/presentationml/2006/main}spPr/{http://schemas.openxmlformats.org/drawingml/2006/main}ln")
    values = [int(node.get("val")) for node in line.iter("{http://schemas.openxmlformats.org/drawingml/2006/main}alpha")]
    assert line.find("{http://schemas.openxmlformats.org/drawingml/2006/main}noFill") is not None or (values and set(values) == {0})


@pytest.mark.parametrize(("opacity", "expected"), [("0.5", 0.5), ("0.001", 0.001), ("1", 1.0), ("25%", 0.25), ("-3", 0.0), ("7", 1.0)])
def test_small_and_clamped_opacities_of_a_gradient_fill(opacity: str, expected: float, convert: Convert) -> None:
    _, root = convert(f'<rect x="10" y="10" width="100" height="50" fill="url(#g)" fill-opacity="{opacity}"/>'
                      '<rect x="200" y="10" width="20" height="20" fill="#00ff00"/>', defs=gradient_def("linear", ""))
    shape = shapes(root)[0]
    if fill_kind(shape) in ("none", "absent"):
        assert expected == 0.0
    else:
        assert alphas(shape) == pytest.approx((expected, expected), abs=1e-5)


def test_a_flat_gradient_with_opacity_zero_paints_nothing(convert: Convert) -> None:
    one_stop = '<linearGradient id="g"><stop offset="0" stop-color="#ff0000"/></linearGradient>'
    _, root = convert('<rect x="10" y="10" width="100" height="50" fill="url(#g)" fill-opacity="0"/>'
                      '<rect x="200" y="10" width="20" height="20" fill="#00ff00"/>', defs=one_stop)
    for shape in shapes(root)[:-1]:
        assert fill_kind(shape) in ("none", "absent") or solid(shape)[1] == 0.0

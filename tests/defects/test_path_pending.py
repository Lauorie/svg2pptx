"""Rows of group ``path`` that stay pending: number-syntax and error-recovery.

Passing tests record what works; ``D-candidate`` xfails state the correct behaviour (strict: they flip loudly once fixed).
"""
from __future__ import annotations

from typing import Callable, List

import pytest

from conftest import Converted, shapes
from features.shapegeom import Point, arc_points, commands, corners, frame_px, max_deviation, only, polyline

TOL = 0.01
Convert = Callable[..., Converted]
SQUARE = '<rect width="5" height="5" fill="#008000"/>'  # companion so a document whose path draws nothing still converts


def _d(reason: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(strict=True, reason=f"D-candidate: {reason}")


def _corners(convert: Convert, d: str) -> List[Point]:
    _, root = convert(f'{SQUARE}<path d="{d}" fill="#ff0000" stroke="#0000ff"/>')
    drawn = [s for s in shapes(root) if frame_px(s)[2] != pytest.approx(5, abs=TOL) or frame_px(s)[3] != pytest.approx(5, abs=TOL)]
    assert len(drawn) == 1
    (listing,) = commands(drawn[0])
    return corners(listing)


def _near(points: List[Point]) -> list:
    return [pytest.approx(p, abs=TOL) for p in points]


# --- path.number-syntax -----------------------------------------------------------------------

@pytest.mark.parametrize("d, expected", [
    ("M0-1.5.5.5", [(0, -1.5), (0.5, 0.5)]),                       # sign and second dot start a new number
    ("M10-5L20-5", [(10, -5), (20, -5)]),
    ("M.5.5.5.5", [(0.5, 0.5), (0.5, 0.5)]),
    ("M1e1,2E+1 l.5.5", [(10, 20), (10.5, 20.5)]),                  # exponents, comma separator, relative implicit
    ("M10 10 l1e-1 1e1", [(10, 10), (10.1, 20)]),
    ("M 10,10 L 20,20, 30,10", [(10, 10), (20, 20), (30, 10)]),    # trailing comma before a repeated pair
    ("M10 10\n\tL20\n20", [(10, 10), (20, 20)]),                    # any white space separates
    ("M10,10h5.5.5", [(10, 10), (15.5, 10), (16, 10)]),
    ("M-10-10L-3-2", [(-10, -10), (-3, -2)]),
    ("M+10+10L+20+20", [(10, 10), (20, 20)]),
])
def test_compact_numbers_and_separators(convert: Convert, d: str, expected: List[Point]) -> None:
    assert _corners(convert, d)[:len(expected)] == _near(expected)


def test_repeated_implicit_commands_of_every_kind(convert: Convert) -> None:
    """One letter, many argument sets: M (then lineto), L, H, V, C, Q all repeat."""
    assert _corners(convert, "M10 10 20 20 30 10 H40 50 V20 30")[:6] == _near(
        [(10, 10), (20, 20), (30, 10), (40, 10), (50, 10), (50, 20)])


@_d("arc flags written without separators (a40 40 0 01 80 0 means flags 0 and 1, then 80 0) are an error for the converter: the whole path is dropped and the document fails with empty_svg")
@pytest.mark.parametrize("d, arc", [
    ("M10 50a40 40 0 01 80 0", ((10, 50), 40, 40, 0, 0, 1, (90, 50))),
    ("M10 50A40 40 0 0190 50", ((10, 50), 40, 40, 0, 0, 1, (90, 50))),
    ("M10 50a40 40 0 11 40-40", ((10, 50), 40, 40, 0, 1, 1, (50, 10))),
    ("M10 50a40 40 0 10 40-40", ((10, 50), 40, 40, 0, 1, 0, (50, 10))),
])
def test_arc_flags_without_separators(convert: Convert, d: str, arc: tuple) -> None:
    _, root = convert(f'{SQUARE}<path d="{d}" fill="none" stroke="#0000ff"/>')
    (target,) = [s for s in shapes(root) if frame_px(s)[2] > 6]
    (ring,) = polyline(commands(target)[0])
    assert max_deviation(ring, arc_points(*arc)) <= 0.03


def test_arc_with_separated_flags_and_a_compact_end_point(convert: Convert) -> None:
    """``a40,40,0,1,1,40-40``: commas between the flags, and ``40-40`` as the pair (40, -40)."""
    _, root = convert(f'{SQUARE}<path d="M10 50a40,40,0,1,1,40-40" fill="none" stroke="#0000ff"/>')
    (target,) = [s for s in shapes(root) if frame_px(s)[2] > 6]
    (ring,) = polyline(commands(target)[0])
    assert max_deviation(ring, arc_points((10, 50), 40, 40, 0, 1, 1, (50, 10))) <= 0.03


# --- path.error-recovery ----------------------------------------------------------------------

@pytest.mark.parametrize("d, expected", [
    ("M10 10 L50 10 L60", [(10, 10), (50, 10)]),             # an incomplete pair ends the data
    ("M10 10 L50 10 50", [(10, 10), (50, 10)]),
    ("M10 10 L50 10 L50 50 z q", [(10, 10), (50, 10), (50, 50), (10, 10)]),  # a command letter without arguments
])
def test_data_up_to_an_incomplete_argument_list_is_drawn(convert: Convert, d: str, expected: List[Point]) -> None:
    assert _corners(convert, d)[:len(expected)] == _near(expected)


@_d("a path with an error must render up to it (SVG 1.1 F.2); for a bad number or unknown command letter the converter drops the whole path (and fails the document if it was the only content)")
@pytest.mark.parametrize("d, expected", [
    ("M10 10 L50 10 L abc 50", [(10, 10), (50, 10)]),
    ("M10 10 L50 10 X 50 50", [(10, 10), (50, 10)]),
    ("M10 10 L50 10 L50 50 1e L1 1", [(10, 10), (50, 10), (50, 50)]),
])
def test_data_up_to_a_bad_token_is_drawn(convert: Convert, d: str, expected: List[Point]) -> None:
    assert _corners(convert, d)[:len(expected)] == _near(expected)


@_d("path data that does not start with a moveto is an error and draws nothing; the converter draws it from the origin")
def test_path_not_starting_with_moveto_draws_nothing(convert: Convert) -> None:
    _, root = convert(f'{SQUARE}<path d="L10 10 L50 50" fill="none" stroke="#0000ff"/>')
    assert len(shapes(root)) == 1


@_d("an arc flag other than 0 or 1 is an error: the path must stop before the arc; the converter draws an arc")
def test_invalid_arc_flag_ends_the_data(convert: Convert) -> None:
    _, root = convert(f'{SQUARE}<path d="M10 10 L50 10 A 10 10 0 2 1 60 60" fill="none" stroke="#0000ff"/>')
    (target,) = [s for s in shapes(root) if frame_px(s)[2] > 6]
    assert [c.name for c in commands(target)[0]] == ["moveTo", "lnTo"]


@pytest.mark.parametrize("attrs", ['d=""', 'd="   "', '', 'd="M10 10"', 'd="Z"'])
def test_empty_or_missing_data_draws_nothing(convert: Convert, attrs: str) -> None:
    """Only the companion square is on the slide."""
    _, root = convert(f'{SQUARE}<path {attrs} fill="#ff0000" stroke="#0000ff"/>')
    assert len(shapes(root)) == 1
    assert only(root) is not None


# --- an arc edge outside the path.arc note ------------------------------------------------------

@_d("an arc whose end point equals its start point is omitted (SVG 1.1 F.6.2); the converter draws a half circle that starts 40 px away from the current point")
def test_arc_with_equal_end_points_draws_nothing(convert: Convert) -> None:
    _, root = convert(f'{SQUARE}<path d="M10 50 A40 40 0 0 1 10 50" fill="red" stroke="#0000ff"/>')
    assert len(shapes(root)) == 1

"""Run properties after review round 1: nested baseline-shift (T3), opacity (T7), decoration colour (T11), capitals (T13), complex scripts (T14).

Chromium's values are in ``chromium_fix1_probes`` (reproduced by ``test_chromium_probes``).
"""
from __future__ import annotations

from typing import Callable, List

import pytest

from conftest import Converted
from features.chromium_fix1_probes import NESTED_SHIFTS, T
from features.textkit import ASCENT, Box, only_box

Convert = Callable[..., Converted]


def rises_px(box: Box) -> List[float]:
    """How far each run is raised above the frame's baseline, in px (``baseline`` is a share of the written size)."""
    return [round((run.baseline or 0) / 100_000 * run.size_pt / 0.75, 2) for run in box.runs]


# --- T3 -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("inner,ys", NESTED_SHIFTS)
def test_a_shift_inside_a_shifted_tspan_adds_up(convert: Convert, inner: str, ys: List[float]) -> None:
    """Chromium's y of every character (probes 'nested baseline-shift'): the rise of its run is 50 - y."""
    box = only_box(convert(f'<text x="10" {T}>A{inner}</text>')[1])
    assert box.text == "ABCD" and box.y + ASCENT * 20 == pytest.approx(50, abs=0.06)
    assert rises_px(box) == pytest.approx([50 - y for y in ys], abs=0.02)


@pytest.mark.parametrize("outer", ['baseline-shift="5"', 'style="baseline-shift:5px"', 'class="up"'])
@pytest.mark.parametrize("inner", ['baseline-shift="5"', 'style="baseline-shift:5px"', 'class="up"'])
@pytest.mark.parametrize("anchor,algn", [("start", "l"), ("middle", "ctr"), ("end", "r")])
def test_nested_shifts_however_declared_and_anchored(convert: Convert, outer: str, inner: str, anchor: str, algn: str) -> None:
    body = f'<style>.up{{baseline-shift:5px}}</style><g transform="translate(20 10)"><text x="100" {T} text-anchor="{anchor}">A<tspan {outer}>B<tspan {inner}>C</tspan></tspan></text></g>'
    box = only_box(convert(body)[1])
    assert (box.algn, rises_px(box)) == (algn, pytest.approx([0, 5, 10], abs=0.02))
    assert box.y + ASCENT * 20 == pytest.approx(60, abs=0.06)


def test_a_shift_on_the_text_moves_the_line_and_a_tspan_adds_to_it(convert: Convert) -> None:
    """Chromium: A at y = 45, B at y = 40."""
    box = only_box(convert(f'<text x="10" {T} baseline-shift="5">A<tspan baseline-shift="5">B</tspan></text>')[1])
    assert box.y + ASCENT * 20 == pytest.approx(45, abs=0.06) and rises_px(box) == pytest.approx([0, 5], abs=0.02)
    stacked = only_box(convert(f'<text {T}><tspan x="10" baseline-shift="4">A<tspan baseline-shift="3">B</tspan></tspan></text>')[1])
    assert stacked.y + ASCENT * 20 == pytest.approx(46, abs=0.06) and rises_px(stacked) == pytest.approx([0, 3], abs=0.02)

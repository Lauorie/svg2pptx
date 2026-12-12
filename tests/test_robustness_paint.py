"""The paint steps (cascade, ``<use>`` written out, markers drawn, fill rule) under the bounds of the robustness steps.

Found when the two were merged: the paint steps copy subtrees before the bitmap pass has processed the pictures, and
the analysis of a self-crossing outline grows with the square of its points.
"""
from __future__ import annotations

import math
import random
import time
from dataclasses import replace
from pathlib import Path
from typing import Tuple

import pytest
from lxml import etree
from PIL import Image

from conftest import data_uri, pictures, shapes, slide_root
from svgpptx import ConversionResult, Converter, ErrorCode
from svgpptx.bitmaps import BitmapConfig
from svgpptx.copy_allowance import BitmapAllowance
from svgpptx.fill_rule import DOCUMENT_WORK, nonzero_outline, resolve_fill_rules
from svgpptx.lenient import parse_svg
from svgpptx.limits import Limits
from svgpptx.outline import outline_of
from svgpptx.prepare import prepare_svg

NS = 'xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'
QUICK = 5.0
GRADIENT = '<linearGradient id="g"><stop offset="0" stop-color="red"/><stop offset="1" stop-color="blue"/></linearGradient>'
DOT = '<marker id="m" markerWidth="4" markerHeight="4" refX="2" refY="2">{content}</marker>'


def doc(body: str, defs: str = "") -> str:
    return f'<svg {NS} width="800" height="800" viewBox="0 0 800 800"><defs>{defs}</defs>{body}</svg>'


def timed(converter: Converter, tmp_path: Path, svg: str) -> Tuple[ConversionResult, float]:
    started = time.monotonic()
    result = converter.convert_text(svg, tmp_path / "out.pptx")
    return result, time.monotonic() - started


@pytest.fixture(scope="module")
def photo() -> str:
    """A bitmap that does not compress: 13 MB of ``data:`` URI, as a photograph of a few megapixels is."""
    side = 1800
    return data_uri(Image.frombytes("RGB", (side, side), random.Random(1).randbytes(side * side * 3)))


def zigzag(points: int, turn: float = 2.4) -> str:
    """A closed outline that crosses itself about ``points`` squared over three times."""
    return "M400 10 " + " ".join(f"L{400 + 390 * math.sin(i * turn):.2f} {400 - 390 * math.cos(i * turn):.2f}" for i in range(1, points)) + " Z"


# --- copies of pictures made before the bitmap pass -----------------------------------------------------------------

@pytest.mark.parametrize("extra", ['<line x1="0" y1="25" x2="20" y2="25" stroke="black" stroke-dasharray="2 1"/>',
                                   '<rect y="22" width="20" height="5" fill="url(#g)"/>',
                                   '<line x1="0" y1="25" x2="20" y2="25" stroke="black" marker-end="url(#m)"/>'],
                         ids=["dashed", "gradient", "marker"])
def test_a_group_with_a_photograph_used_200_times_converts_as_it_does_without_the_paint_steps(extra: str, photo: str, converter: Converter,
                                                                                               tmp_path: Path) -> None:
    uses = "".join(f'<use href="#t" x="{i % 20 * 30}" y="{i // 20 * 30}"/>' for i in range(200))
    target = f'<g id="t"><image width="20" height="20" href="{photo}"/>{extra}</g>'
    result, seconds = timed(converter, tmp_path, doc(uses, GRADIENT + DOT.format(content='<circle cx="2" cy="2" r="2" fill="red" stroke="blue"/>') + target))
    assert result.ok and seconds < QUICK, (result.error_code, result.error_message, seconds)
    slide = slide_root(tmp_path / "out.pptx")
    assert len(pictures(slide)) == 200 and len(shapes(slide)) >= 200


def test_a_group_with_a_photograph_used_in_differently_styled_places_converts(photo: str, converter: Converter, tmp_path: Path) -> None:
    uses = "".join(f'<use href="#t" x="{i % 20 * 30}" y="{i // 20 * 30}" stroke="#{i * 6:02x}0000"/>' for i in range(40))
    target = f'<g id="t"><image width="20" height="20" href="{photo}"/><rect y="22" width="20" height="5" fill="url(#g)"/></g>'
    result, seconds = timed(converter, tmp_path, doc(uses, GRADIENT + target))
    assert result.ok and seconds < QUICK, (result.error_code, result.error_message, seconds)
    assert len(pictures(slide_root(tmp_path / "out.pptx"))) == 40


def test_a_marker_holding_a_photograph_drawn_at_every_vertex_converts(photo: str, converter: Converter, tmp_path: Path) -> None:
    path = "M0 0 " + " ".join(f"L{i % 20 * 40} {i // 20 * 40 + i % 2 * 20}" for i in range(1, 300))
    marker = DOT.format(content=f'<image width="4" height="4" href="{photo}"/>')
    result, seconds = timed(converter, tmp_path, doc(f'<path d="{path}" fill="none" stroke="black" marker-mid="url(#m)"/>', marker))
    assert seconds < QUICK and (result.ok or result.error_code is ErrorCode.TOO_COMPLEX), (result.error_code, result.error_message, seconds)


def test_small_pictures_are_copied_with_their_group_as_before(converter: Converter, tmp_path: Path) -> None:
    """Within the allowance nothing changes: the dashes of every use are scaled with the use (the reason it is written out)."""
    icon = data_uri(Image.new("RGB", (16, 16), "green"))
    target = f'<g id="t"><image width="20" height="20" href="{icon}"/><line x1="0" y1="25" x2="20" y2="25" stroke="black" stroke-dasharray="2 1"/></g>'
    result, _ = timed(converter, tmp_path, doc('<use href="#t"/><use href="#t" transform="translate(100,0) scale(3)"/>', target))
    assert result.ok and result.stats["uses_inlined"] == 2 and result.stats["dashes_scaled"] >= 1
    assert len(pictures(slide_root(tmp_path / "out.pptx"))) == 2


def test_the_allowance_counts_bytes_and_pixels_and_refuses_what_is_over() -> None:
    small, large = data_uri(Image.new("RGB", (10, 10))), data_uri(Image.new("RGB", (3000, 2000)))
    root, _ = parse_svg(doc(f'<g id="a"><image href="{small}"/><rect/></g><g id="b"><image href="{large}"/></g><g id="c"><rect/></g>'))
    a, b, c = (root.find(f".//*[@id='{name}']") for name in "abc")
    allowance = BitmapAllowance(max_bytes=3 * len(small), max_pixels=10_000_000)
    assert allowance.take(c, 1000) and allowance.take(a) and allowance.take(a, 2), "what holds no bitmap is free"
    assert not allowance.take(a), "over the bytes"
    assert not BitmapAllowance(max_bytes=10 ** 9, max_pixels=10_000_000).take(b, 2), "two copies of six megapixels are over ten"
    assert BitmapAllowance(max_bytes=10 ** 9, max_pixels=10_000_000).take(b) and allowance.refused == 1


# --- the fill rule ---------------------------------------------------------------------------------------------------

def test_an_outline_that_crosses_itself_a_few_times_is_still_resolved() -> None:
    root, _ = parse_svg(doc(f'<path d="{zigzag(40)}" fill="black"/>'))
    assert resolve_fill_rules(root).resolved == 1


@pytest.mark.parametrize("points", [800, 3900])
def test_an_outline_that_crosses_itself_100000_times_is_not_analysed(points: int) -> None:
    node = etree.fromstring(f'<path xmlns="http://www.w3.org/2000/svg" d="{zigzag(points)}"/>')
    started = time.monotonic()
    assert nonzero_outline(outline_of(node)) == (None, False)
    assert time.monotonic() - started < 1.0   # was 100 s for 800 points


def test_such_an_outline_converts_at_once_and_is_reported(converter: Converter, tmp_path: Path) -> None:
    result, seconds = timed(converter, tmp_path, doc(f'<path d="{zigzag(3900)}" fill="black"/>'))
    assert result.ok and seconds < QUICK and "fill.rule" in result.stats["unsupported"], (result.error_code, seconds)


def test_many_outlines_that_each_stay_inside_the_bound_stop_at_the_document_bound() -> None:
    """Sixty outlines of 0.06 s each: the work of a document is bounded too, the rest is reported."""
    root, _ = parse_svg(doc("".join(f'<path d="{zigzag(100)}" fill="black"/>' for _ in range(60))))
    started = time.monotonic()
    stats = resolve_fill_rules(root)
    assert time.monotonic() - started < QUICK
    assert stats.resolved >= 1 and stats.unresolved >= 1 and stats.resolved + stats.unresolved <= 60
    assert DOCUMENT_WORK < 20_000_000


def test_a_stroked_outline_is_split_only_while_the_document_has_room_for_another_shape() -> None:
    star = '<path d="M30 0 L50 60 L0 20 L60 20 L10 60 Z" fill="black" stroke="red"/>'
    root, _ = parse_svg(doc(star * 5))
    stats = resolve_fill_rules(root, room=2)
    assert (stats.resolved, stats.unresolved) == (2, 3) and len(root.findall(".//{*}path")) == 7
    root, _ = parse_svg(doc('<use href="#s"/><use href="#s" x="70"/><use href="#s" x="140"/>', star.replace("<path", '<path id="s"')))
    assert resolve_fill_rules(root, room=3).resolved == 0, "drawn once where it stands and once for each use: four more shapes"
    root, _ = parse_svg(doc(star.replace(' stroke="red"', "") * 5))
    assert resolve_fill_rules(root, room=0).resolved == 5, "a shape without a stroke is rewritten in place"


def test_a_document_at_the_bound_on_shapes_is_not_refused_for_the_shapes_the_fill_rule_would_add() -> None:
    """Every stroked pentagram would become two shapes: 30 of them under a bound of 40 were refused as 60 where they convert without the fill rule."""
    stars = "".join(f'<path fill="black" stroke="red" transform="translate({i * 8},0)" d="M3 0 L5 6 L0 2 L6 2 L1 6 Z"/>' for i in range(30))
    text, stats = prepare_svg(doc(stars), BitmapConfig(), replace(Limits(), max_drawn=40))
    assert stats.fill_rules_resolved == 10 and "fill.rule" in stats.unsupported and text.count("<path") == 40


# --- shapes added by the paint steps are counted -------------------------------------------------------------------

def test_markers_drawn_as_shapes_count_as_shapes_and_an_excess_is_refused_at_once(converter: Converter, tmp_path: Path) -> None:
    lines = "".join(f'<line x1="{i % 80 * 10}" y1="{i // 80 * 10}" x2="{i % 80 * 10 + 8}" y2="{i // 80 * 10 + 5}" stroke="black" marker-end="url(#m)"/>'
                    for i in range(1500))
    marker = DOT.format(content='<circle cx="2" cy="2" r="2" fill="red" stroke="blue"/>' * 10)
    result, seconds = timed(converter, tmp_path, doc(lines, marker))
    assert result.error_code is ErrorCode.TOO_COMPLEX and seconds < 2.0, (result.error_code, seconds)   # 4.3 s when only the last check saw them

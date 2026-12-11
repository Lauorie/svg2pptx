"""What already works for the rows that stay ``pending`` (their defects are the xfails of ``test_text_pending.py``).

These are ordinary passing tests: when a row is fixed they move to tests/features/ and the row is listed with them. DrawingML numbers as in
``tests/features/test_text_position.py`` (box top = y - 0.8 em, 1.5 em high, zero insets, ``wrap="none"``).
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable
from xml.sax.saxutils import escape

import pytest

from conftest import Converted, slide_root, svg_document
from features.textkit import ASCENT, boxes, only_box
from svgpptx import Converter

Convert = Callable[..., Converted]


def text(attributes: str = "", content: str = "Abc", x: float = 10, y: float = 50, size: int = 20) -> str:
    return f'<text x="{x:g}" y="{y:g}" font-size="{size}" {attributes}>{content}</text>'


def run(convert: Convert, attributes: str = "", content: str = "Abc", wrapper: str = "@@"):
    return only_box(convert(wrapper.replace("@@", text(attributes, content)))[1]).runs[0]


# --- text.position ----------------------------------------------------------------------------------







# --- text.tspan-positioning -------------------------------------------------------------------------





# --- text.font-size ---------------------------------------------------------------------------------



# --- text.font-variant ------------------------------------------------------------------------------


# --- text.decoration --------------------------------------------------------------------------------



# --- text.letter-spacing ----------------------------------------------------------------------------


# --- text.writing-mode ------------------------------------------------------------------------------

@pytest.mark.parametrize("attributes", ['writing-mode="tb"', 'writing-mode="vertical-rl"', 'style="writing-mode:vertical-rl"'])
def test_vertical_text_is_marked_vert_and_keeps_its_characters(convert: Convert, attributes: str) -> None:
    box = only_box(convert(text(attributes, "Abc def"))[1])
    assert (box.vert, box.text) == ("vert", "Abc def")


# --- text.bidi --------------------------------------------------------------------------------------

def test_hebrew_and_arabic_characters_are_kept_in_logical_order(convert: Convert) -> None:
    for sample in ("שלום עולם", "مرحبا بالعالم", "Hello שלום world"):
        assert only_box(convert(text(content=sample))[1]).text == sample


@pytest.mark.parametrize("anchor,algn", [("start", "r"), ("end", "l")])
def test_direction_rtl_mirrors_the_anchor_and_puts_the_edge_on_x(convert: Convert, anchor: str, algn: str) -> None:
    box = only_box(convert(text(f'direction="rtl" text-anchor="{anchor}"', "Hello world", x=100))[1])
    assert (box.algn, box.rtl) == (algn, "1")
    assert (box.x + box.w if algn == "r" else box.x) == pytest.approx(100, abs=0.06)


def test_a_centred_right_to_left_text_is_centred_on_x(convert: Convert) -> None:
    box = only_box(convert(text('text-anchor="middle"', "مرحبا بالعالم", x=100))[1])
    assert box.algn == "ctr" and box.x + box.w / 2 == pytest.approx(100, abs=0.06)


def test_a_latin_text_with_a_hebrew_word_stays_left_to_right(convert: Convert) -> None:
    box = only_box(convert(text(content="Hello שלום world", x=100))[1])
    assert (box.algn, box.rtl, box.x) == ("l", None, pytest.approx(100, abs=0.06))


# --- text.text-path ---------------------------------------------------------------------------------

def test_text_on_a_path_keeps_its_characters(convert: Convert) -> None:
    body = '<defs><path id="p" d="M10 100 Q 100 20 200 100"/></defs><text font-size="20"><textPath href="#p">Curved text here</textPath></text>'
    box = only_box(convert(body)[1])
    assert box.text == "Curved text here" and box.warp == "textArchUp"


# --- text.whitespace-collapse / text.xml-space-preserve ---------------------------------------------


# --- text.fill-and-stroke ---------------------------------------------------------------------------







# --- text.characters-alphabetic / text.cjk / text.private-use ---------------------------------------


# --- empty and whitespace-only texts, very long strings ---------------------------------------------



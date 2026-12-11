"""D-candidates of the text group: each test states the CORRECT behaviour and is a strict xfail until the converter is fixed.

Every reproduction is minimal; "observed" is what the converter writes today (checked with ``--runxfail``), "expected" is what the
SVG says (Chromium, the reference, agrees unless noted). The rows concerned stay ``pending`` in acceptance/features.toml.
Passing pins for the same rows (what already works) are in ``test_text_pins.py``.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest

from conftest import Converted, svg_document
from features.textkit import ASCENT, Box, boxes, only_box
from svgpptx import ConversionWarning, Converter

Convert = Callable[..., Converted]


def d(reason: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(strict=True, reason=f"D-candidate: {reason}")


def text(attributes: str, content: str = "Abc", x: float = 10, y: float = 50, size: int = 20) -> str:
    return f'<text x="{x:g}" y="{y:g}" font-size="{size}" {attributes}>{content}</text>'


def displayed(box: Box) -> str:
    """The characters as PowerPoint shows them: ``cap="all"`` upper-cases, ``cap="small"`` is not a case change."""
    return "".join(run.text.upper() if run.cap == "all" else run.text for run in box.runs)


# --- text.position: x/y with units and percentages --------------------------------------------------
# observed: "50%" is read as 50 px, "30pt" as 30 px, "2em" as 2 px, "1in" as 1 px. Chromium: 200, 40, 40, 96.




# --- text.dominant-baseline -------------------------------------------------------------------------
# Chromium moves the box by these fractions of the font size (measured on Liberation Sans); the converter ignores the value.


# --- text.alignment-baseline ------------------------------------------------------------------------


# --- text.baseline-shift ----------------------------------------------------------------------------


# --- text.tspan-positioning -------------------------------------------------------------------------


@d("text-anchor=middle is ignored for per-glyph x lists: every glyph box starts at its x instead of being centred on it")
def test_x_list_with_middle_anchor_centres_each_glyph(convert: Convert) -> None:
    glyphs = boxes(convert('<text x="100 150 200" y="50" font-size="20" text-anchor="middle">ABC</text>')[1])
    assert [round(g.x + g.w / 2, 1) for g in glyphs] == [100.0, 150.0, 200.0]



# --- text.font-size ---------------------------------------------------------------------------------




# --- text.font-variant ------------------------------------------------------------------------------


# --- text.font-shorthand ----------------------------------------------------------------------------



# --- text.decoration --------------------------------------------------------------------------------




# --- text.letter-spacing ----------------------------------------------------------------------------


# --- text.text-length -------------------------------------------------------------------------------

@d("textLength: spc is written in thousandths of a px (19333) instead of hundredths of a point (about 1450): the glyphs fly apart")
@pytest.mark.parametrize("attributes", ['textLength="200"', 'textLength="200" lengthAdjust="spacingAndGlyphs"'])
def test_text_length_stretches_the_text_to_the_stated_width(convert: Convert, attributes: str) -> None:
    box = only_box(convert(text(attributes, "Abc def"))[1])
    natural = (0.667 + 0.556 + 0.5 + 0.278 + 0.556 + 0.556 + 0.278) * 20  # Arial advances of "Abc def"
    spacing_px = box.runs[0].spacing / 100 / 0.75
    assert natural + spacing_px * len("Abc def") == pytest.approx(200, rel=0.1)


# --- text.writing-mode ------------------------------------------------------------------------------

@d("vertical text: the frame stays 84 x 30 px to the right of x (it should be a tall frame centred on x, starting at y)")
def test_vertical_text_frame(convert: Convert) -> None:
    box = only_box(convert(text('writing-mode="tb"', "Abc def", x=100))[1])
    assert box.vert == "vert"
    assert box.x + box.w / 2 == pytest.approx(100, abs=0.75 * 20)  # a column of 1.5 em centred on x
    assert box.h >= 7 * 0.5 * 20  # tall enough for the seven characters
    assert box.y == pytest.approx(50, abs=0.1 * 20)


@d("writing-mode:vertical-lr reads bottom to top (vert270); the browser draws top to bottom like vertical-rl")
def test_vertical_lr_reads_top_to_bottom(convert: Convert) -> None:
    assert only_box(convert(text('style="writing-mode:vertical-lr"', "Abc def", x=100))[1]).vert == "vert"


# --- text.bidi --------------------------------------------------------------------------------------
# observed: any Hebrew/Arabic text gets rtl="1" and the alignment is mirrored, although the SVG direction is ltr: start becomes
# algn=r with a box whose width is only estimated, so the ink lands up to 76 px right of x (checked in LibreOffice).

@d("Hebrew text with text-anchor=start gets algn=r (right edge of an over-wide estimated box) instead of starting at x")
def test_hebrew_start_anchor_is_left_aligned_at_x(convert: Convert) -> None:
    box = only_box(convert(text("", "שלום עולם", x=100))[1])
    assert (box.algn, box.x) == ("l", pytest.approx(100, abs=0.1))


@d("Arabic text with text-anchor=start gets algn=r: ink ends 76 px right of where Chromium ends it")
def test_arabic_start_anchor_is_left_aligned_at_x(convert: Convert) -> None:
    assert only_box(convert(text("", "مرحبا بالعالم", x=100))[1]).algn == "l"


@d("Hebrew text with text-anchor=end gets algn=l: it should end at x")
def test_hebrew_end_anchor_is_right_aligned_at_x(convert: Convert) -> None:
    box = only_box(convert(text('text-anchor="end"', "שלום", x=100))[1])
    assert (box.algn, box.x + box.w) == ("r", pytest.approx(100, abs=0.1))


# --- text.text-path ---------------------------------------------------------------------------------

@d("textPath text becomes a WordArt frame at (0, -12) px, nowhere near its path (Chromium: along y=100)")
def test_text_on_a_path_is_placed_on_the_path(convert: Convert) -> None:
    body = ('<defs><path id="p" d="M10 100 L200 100"/></defs>'
            '<text font-size="20"><textPath href="#p" startOffset="50%" text-anchor="middle">Straight</textPath></text>')
    box = only_box(convert(body)[1])
    assert box.centre[0] == pytest.approx(105, abs=40)
    assert box.centre[1] == pytest.approx(95, abs=30)


# --- text.whitespace-collapse -----------------------------------------------------------------------


# --- text.xml-space-preserve ------------------------------------------------------------------------


# --- text.white-space-css ---------------------------------------------------------------------------


# --- text.text-transform ----------------------------------------------------------------------------


# --- text.fill-and-stroke ---------------------------------------------------------------------------





# --- text.characters-alphabetic ---------------------------------------------------------------------


# --- text.cjk ---------------------------------------------------------------------------------------


# --- text.private-use -------------------------------------------------------------------------------


# --- cross-group contexts of text (the rows are owned by structure.* / nonrendered.*) ---------------





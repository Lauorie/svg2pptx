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

@d("text x/y in %, pt, em, in, mm are read as bare user units")
@pytest.mark.parametrize("x,expected", [("50%", 200.0), ("30pt", 40.0), ("2em", 40.0), ("1in", 96.0), ("10mm", 37.8)])
def test_text_x_with_units_and_percentages(convert: Convert, x: str, expected: float) -> None:
    box = only_box(convert(f'<text x="{x}" y="50" font-size="20">Abc</text>')[1])
    assert box.x == pytest.approx(expected, abs=0.1)


@d("text y in %, em, pt is read as bare user units")
@pytest.mark.parametrize("y,expected", [("50%", 150.0), ("3em", 60.0), ("60pt", 80.0)])
def test_text_y_with_units_and_percentages(convert: Convert, y: str, expected: float) -> None:
    box = only_box(convert(f'<text x="10" y="{y}" font-size="20">Abc</text>')[1])
    assert box.y == pytest.approx(expected - ASCENT * 20, abs=0.1)


@d("a centred title at x=50% lands at x=50 instead of the middle of the canvas")
def test_centred_text_at_fifty_percent(convert: Convert) -> None:
    box = only_box(convert('<text x="50%" y="50%" font-size="20" text-anchor="middle">Mid</text>')[1])
    assert box.x + box.w / 2 == pytest.approx(200, abs=0.1)


# --- text.dominant-baseline -------------------------------------------------------------------------
# Chromium moves the box by these fractions of the font size (measured on Liberation Sans); the converter ignores the value.

@d("dominant-baseline=text-before-edge ignored: the top of the text should sit on y (observed 0.9 em higher)")
def test_text_before_edge_puts_the_top_of_the_text_on_y(convert: Convert) -> None:
    box = only_box(convert(text('dominant-baseline="text-before-edge"', y=50))[1])
    assert box.y == pytest.approx(50, abs=0.1 * 20)


@d("dominant-baseline=mathematical ignored: the baseline should be 0.45 em above y (observed no shift)")
def test_mathematical_baseline_shifts_the_text_down(convert: Convert) -> None:
    alphabetic = only_box(convert(text("", y=50))[1]).y
    box = only_box(convert(text('dominant-baseline="mathematical"', y=50))[1])
    assert box.y - alphabetic == pytest.approx(0.45 * 20, abs=0.1 * 20)


# --- text.alignment-baseline ------------------------------------------------------------------------

@d("alignment-baseline on a tspan is ignored: the run stays on the alphabetic baseline (Chromium moves 'hanging' down by 0.72 em)")
def test_alignment_baseline_hanging_on_a_tspan(convert: Convert) -> None:
    box = only_box(convert(text("", 'A<tspan alignment-baseline="hanging">B</tspan>'))[1])
    assert box.runs[1].baseline is not None and box.runs[1].baseline < 0


# --- text.baseline-shift ----------------------------------------------------------------------------

@d("baseline-shift in em is dropped (the run stays on the baseline; 0.5em should raise it)")
def test_baseline_shift_in_em(convert: Convert) -> None:
    box = only_box(convert(text("", 'E<tspan baseline-shift="0.5em">2</tspan>'))[1])
    assert box.runs[1].baseline is not None and box.runs[1].baseline > 0


# --- text.tspan-positioning -------------------------------------------------------------------------

@d("dx on an inline tspan: 5 no-break spaces are written but svg2ooxml collapses them to one (30 px gap becomes about 5.6 px)")
def test_inline_dx_gap_keeps_its_width(convert: Convert) -> None:
    box = only_box(convert(text("", 'AB<tspan dx="30">CD</tspan>'))[1])
    gap = box.runs[1].text[: len(box.runs[1].text) - 2]  # characters in front of "CD"
    assert len(gap) * 0.278 * 20 == pytest.approx(30, abs=6)  # a space is 0.278 em wide in Arial


@d("text-anchor=middle is ignored for per-glyph x lists: every glyph box starts at its x instead of being centred on it")
def test_x_list_with_middle_anchor_centres_each_glyph(convert: Convert) -> None:
    glyphs = boxes(convert('<text x="100 150 200" y="50" font-size="20" text-anchor="middle">ABC</text>')[1])
    assert [round(g.x + g.w / 2, 1) for g in glyphs] == [100.0, 150.0, 200.0]


@d("dy in em on a tspan with its own font-size uses the parent's size: 1.2em of 30 px should be 36 px, observed 24")
def test_stacked_line_dy_in_em_uses_the_tspans_own_font_size(convert: Convert) -> None:
    first, second = boxes(convert('<text x="100" y="50" font-size="20">A<tspan x="100" dy="1.2em" font-size="30">B</tspan></text>')[1])
    assert second.y + ASCENT * 30 == pytest.approx(50 + 36, abs=0.1)


# --- text.font-size ---------------------------------------------------------------------------------

@d("a text without font-size writes no sz: PowerPoint draws 18 pt (24 px) where SVG's default is 16 px = 12 pt")
def test_default_font_size_is_sixteen_pixels(convert: Convert) -> None:
    assert only_box(convert('<text x="10" y="50">Abc</text>')[1]).runs[0].size_pt == 12.0


@d("font-size keywords (large, x-small, ...) are ignored: no sz at all (Chromium: large = 18 px, x-small = 10 px)")
@pytest.mark.parametrize("keyword,pixels", [("large", 18), ("x-small", 10), ("xx-large", 32), ("small", 13)])
def test_font_size_keywords(convert: Convert, keyword: str, pixels: int) -> None:
    run = only_box(convert(f'<text x="10" y="50" font-size="{keyword}">Abc</text>')[1]).runs[0]
    assert run.size_pt == pytest.approx(pixels * 0.75, abs=0.01)


@d("a tspan font-size in em is resolved against the default 16 px, not the text's 20 px (2em gives 24 pt instead of 30 pt)")
def test_tspan_font_size_in_em_follows_the_parent(convert: Convert) -> None:
    box = only_box(convert(text("", 'A<tspan font-size="2em">B</tspan>'))[1])
    assert box.runs[1].size_pt == 30.0


# --- text.font-variant ------------------------------------------------------------------------------

@d("font-variant-caps:small-caps is ignored (font-variant:small-caps gives cap=\"small\")")
@pytest.mark.parametrize("attributes", ['font-variant-caps="small-caps"', 'style="font-variant-caps:small-caps"'])
def test_font_variant_caps_longhand(convert: Convert, attributes: str) -> None:
    assert only_box(convert(text(attributes))[1]).runs[0].cap == "small"


# --- text.font-shorthand ----------------------------------------------------------------------------

@d("the font shorthand is ignored completely: no size, weight, style or family")
@pytest.mark.parametrize("attributes", ['font="italic bold 24px Georgia, serif"', 'style="font:italic bold 24px Georgia, serif"',
                                        'style="font:italic 700 24px/30px Georgia, serif"'])
def test_font_shorthand(convert: Convert, attributes: str) -> None:
    run = only_box(convert(f'<text x="10" y="50" {attributes}>Abc</text>')[1]).runs[0]
    assert (run.size_pt, run.bold, run.italic, run.latin) == (18.0, True, True, "Georgia")


@d("font shorthand set by a style sheet is ignored")
def test_font_shorthand_from_a_style_sheet(convert: Convert) -> None:
    body = '<style>.f{font:italic small-caps bold 18px Courier}</style><text class="f" x="10" y="50">Abc</text>'
    run = only_box(convert(body)[1]).runs[0]
    assert (run.size_pt, run.bold, run.italic) == (13.5, True, True)


# --- text.decoration --------------------------------------------------------------------------------

@d("text-decoration-line is ignored (text-decoration:underline gives u=sng)")
@pytest.mark.parametrize("attributes", ['style="text-decoration-line:underline"', 'style="text-decoration-line:line-through"'])
def test_text_decoration_line_longhand(convert: Convert, attributes: str) -> None:
    run = only_box(convert(text(attributes))[1]).runs[0]
    assert run.underline == "sng" or run.strike == "sngStrike"


@d("a decoration on a group is not applied to the texts inside it (the browser underlines them)")
@pytest.mark.parametrize("wrapper", ['<g text-decoration="underline">@@</g>', '<g style="text-decoration:underline">@@</g>'])
def test_text_decoration_set_on_a_group(convert: Convert, wrapper: str) -> None:
    assert only_box(convert(wrapper.replace("@@", text("")))[1]).runs[0].underline == "sng"


@d("text-decoration=overline is dropped without any warning (DrawingML has no overline)")
def test_overline_is_drawn_or_reported(converter: Converter, tmp_path: Path) -> None:
    result = converter.convert_text(svg_document('<rect width="5" height="5"/>' + text('text-decoration="overline"')), tmp_path / "o.pptx")
    assert ConversionWarning.UNSUPPORTED_FEATURE in result.warnings


# --- text.letter-spacing ----------------------------------------------------------------------------

@d("letter-spacing in em is resolved against 16 px instead of the text's font-size: 0.1em of 20 px = 2 px = spc 150, observed 120")
def test_letter_spacing_in_em_uses_the_font_size(convert: Convert) -> None:
    assert only_box(convert(text('letter-spacing="0.1em"'))[1]).runs[0].spacing == 150


@d("letter-spacing set on a group is not inherited by the text inside (no spc written)")
def test_letter_spacing_inherited_from_a_group(convert: Convert) -> None:
    box = only_box(convert('<g letter-spacing="3">' + text("") + "</g>")[1])
    assert box.runs[0].spacing == 225  # 3 px = 2.25 pt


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

@d("the space after a tspan that itself contains a tspan is deleted (normalise_whitespace reads the outer tail before the inner text)")
@pytest.mark.parametrize("content,expected", [
    ('Pre <tspan font-size="30">mid <tspan font-size="10">inner</tspan> back</tspan> post', "Pre mid inner back post"),
    ('<tspan>mid <tspan font-weight="bold">inner</tspan></tspan> post', "mid inner post"),
])
def test_space_after_a_nested_tspan_survives(convert: Convert, content: str, expected: str) -> None:
    assert only_box(convert(text("", content))[1]).text == expected


# --- text.xml-space-preserve ------------------------------------------------------------------------

@d("a newline inside xml:space=preserve text becomes a line break (a second line); SVG turns it into one space")
def test_preserved_newline_is_a_space(convert: Convert) -> None:
    box = only_box(convert(text('xml:space="preserve"', "a   b\n   c  "))[1])
    assert box.lines == 1
    assert box.text == "a   b    c  "


# --- text.white-space-css ---------------------------------------------------------------------------

@d("white-space:pre / pre-wrap do not keep runs of spaces (SVG 2; Chromium honours them)")
@pytest.mark.parametrize("value", ["pre", "pre-wrap"])
def test_css_white_space_preserves_spaces(convert: Convert, value: str) -> None:
    assert only_box(convert(text(f'style="white-space:{value}"', "a   b  c"))[1]).text == "a   b  c"


# --- text.text-transform ----------------------------------------------------------------------------

@d("text-transform is ignored: the characters keep their case and no cap attribute is written")
@pytest.mark.parametrize("value,source,shown", [("uppercase", "Abc def", "ABC DEF"), ("lowercase", "ABC DEF", "abc def"),
                                                ("capitalize", "abc def", "Abc Def")])
def test_text_transform(convert: Convert, value: str, source: str, shown: str) -> None:
    assert displayed(only_box(convert(text(f'style="text-transform:{value}"', source))[1])) == shown


# --- text.fill-and-stroke ---------------------------------------------------------------------------

@d("fill=none with a stroke (outlined text) leaves the glyph fill at the default black instead of a:noFill")
def test_outlined_text_has_no_fill(convert: Convert) -> None:
    run = only_box(convert(text('fill="none" stroke="#0000ff" stroke-width="1"'))[1]).runs[0]
    assert run.no_fill and run.outline_colour == "0000FF"


@d("fill=none without a stroke is an invisible text, drawn black")
@pytest.mark.parametrize("fill", ["none", "transparent"])
def test_invisible_text_is_not_drawn_black(convert: Convert, fill: str) -> None:
    found = boxes(convert('<rect width="5" height="5"/>' + text(f'fill="{fill}"'))[1])
    assert found == [] or found[0].runs[0].no_fill


@d("fill=currentColor takes the color property of the text: drawn black instead of blue")
def test_fill_current_color_on_text(convert: Convert) -> None:
    assert only_box(convert(text('fill="currentColor" color="#0000ff"'))[1]).runs[0].colour == "0000FF"


@d("fill with an alpha channel (rgba) loses the alpha: the text is drawn opaque")
def test_fill_rgba_alpha_on_text(convert: Convert) -> None:
    run = only_box(convert(text('fill="rgba(255,0,0,0.5)"'))[1]).runs[0]
    assert (run.colour, run.alpha) == ("FF0000", 50000)


# --- text.characters-alphabetic ---------------------------------------------------------------------

@d("U+00A0 / U+2003 / U+2009 are collapsed into a single ordinary space (SVG keeps each as a character)")
@pytest.mark.parametrize("text_in", ["A   B", "A  B", "1 000"])
def test_no_break_and_unicode_spaces_are_kept(convert: Convert, text_in: str) -> None:
    assert only_box(convert(f'<text x="10" y="50" font-size="20">{text_in}</text>')[1]).text == text_in


# --- text.cjk ---------------------------------------------------------------------------------------

@d("a run with Chinese, Japanese or Korean characters names no a:ea typeface (only a:latin), so PowerPoint picks the East Asian font")
@pytest.mark.parametrize("family", ["Arial", "SimSun, serif", "sans-serif"])
def test_cjk_runs_name_an_east_asian_typeface(convert: Convert, family: str) -> None:
    run = only_box(convert(f'<text x="10" y="50" font-size="20" font-family="{family}">中文 日本語 한국어</text>')[1]).runs[0]
    assert run.east_asian


# --- text.private-use -------------------------------------------------------------------------------

@d("U+E000 / U+E001 in the source collide with the converter's sub/superscript marks: the characters vanish and the run becomes a script run")
def test_private_use_marks_in_the_source_are_ordinary_characters(convert: Convert) -> None:
    box = only_box(convert(text("", "exy"))[1])
    assert box.text == "exy"
    assert [run.baseline for run in box.runs] == [None]


@d("a text that is only U+E000 comes out as an empty run")
def test_a_lone_private_use_character_survives(convert: Convert) -> None:
    assert only_box(convert(text("", ""))[1]).text == ""


# --- cross-group contexts of text (the rows are owned by structure.* / nonrendered.*) ---------------

@d("text pulled in with <use x= y=>: the use's offset is dropped (observed box at x=10, y=34; expected x=40, y=74)")
def test_text_instantiated_by_use_with_an_offset(convert: Convert) -> None:
    body = '<defs><text id="tt" x="10" y="50" font-size="20">Used</text></defs><use href="#tt" x="30" y="40"/>'
    box = only_box(convert(body)[1])
    assert (box.x, box.y) == pytest.approx((40, 90 - ASCENT * 20), abs=0.1)


@d("a <g> holding text, instantiated with <use>, loses the text (a rect in the same g is kept): conversion fails 'nothing to draw'")
def test_text_in_a_group_instantiated_by_use(convert: Convert) -> None:
    body = '<defs><g id="gg"><text x="10" y="50" font-size="20">Used</text></g></defs><use href="#gg" x="30" y="40"/>'
    assert [box.text for box in boxes(convert(body)[1])] == ["Used"]


@d("<title>/<desc> inside a text are drawn as text runs ('tipAbcd')")
def test_title_and_desc_inside_text_are_not_drawn(convert: Convert) -> None:
    assert only_box(convert('<text x="10" y="50" font-size="20"><title>tip</title>Abc<desc>d</desc></text>')[1]).text == "Abc"


@d("visibility=hidden / display=none on a text still draws it")
@pytest.mark.parametrize("attributes", ['visibility="hidden"', 'display="none"', 'style="display:none"'])
def test_hidden_text_is_not_drawn(convert: Convert, attributes: str) -> None:
    assert boxes(convert('<rect width="5" height="5"/>' + text(attributes))[1]) == []


@d("text-anchor=inherit is read as start instead of the parent's value")
def test_text_anchor_inherit_keyword(convert: Convert) -> None:
    box = only_box(convert('<g text-anchor="end"><text x="100" y="50" font-size="20" text-anchor="inherit">Hello</text></g>')[1])
    assert box.algn == "r"


@d("font-style: oblique <angle> loses the slant (plain 'oblique' gives i=1)")
def test_oblique_with_an_angle(convert: Convert) -> None:
    assert only_box(convert(text('font-style="oblique 10deg"'))[1]).runs[0].italic

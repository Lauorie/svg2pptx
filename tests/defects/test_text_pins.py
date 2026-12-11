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

@pytest.mark.parametrize("x,y,size", [(100, 50, 20), (0, 0, 20), (30.5, 60.25, 20), (-20, 50, 20), (10, 80, 32), (5, 200, 10)])
def test_position_in_user_units(convert: Convert, x: float, y: float, size: int) -> None:
    box = only_box(convert(text(x=x, y=y, size=size))[1])
    assert (box.x, box.y, box.h) == pytest.approx((x, y - ASCENT * size, 1.5 * size), abs=0.06)


@pytest.mark.parametrize("attributes", ['x="30px" y="60px"', 'x="3e1" y="6e1"'])
def test_position_with_px_and_exponent_syntax(convert: Convert, attributes: str) -> None:
    box = only_box(convert(f'<text {attributes} font-size="20">Abc</text>')[1])
    assert (box.x, box.y) == pytest.approx((30, 60 - ASCENT * 20), abs=0.06)


def test_missing_x_and_y_default_to_zero(convert: Convert) -> None:
    box = only_box(convert('<text font-size="20">Abc</text>')[1])
    assert (box.x, box.y) == pytest.approx((0, -ASCENT * 20), abs=0.06)


def test_dx_and_dy_on_the_text_shift_the_anchor(convert: Convert) -> None:
    for attributes, dx, dy in (('dx="20" dy="10"', 20, 10), ('dx="2em" dy="1em"', 40, 20), ('dx="-5" dy="-5"', -5, -5)):
        box = only_box(convert(text(attributes))[1])
        assert (box.x, box.y) == pytest.approx((10 + dx, 50 + dy - ASCENT * 20), abs=0.06)


def test_text_through_a_use_with_a_transform_is_translated(convert: Convert) -> None:
    body = '<defs><text id="tt" x="10" y="50" font-size="20">Used</text></defs><use href="#tt" transform="translate(30,40)"/>'
    box = only_box(convert(body)[1])
    assert (box.x, box.y) == pytest.approx((40, 90 - ASCENT * 20), abs=0.06)


def test_text_in_a_link_in_a_switch_and_in_a_nested_svg_is_drawn_once(convert: Convert) -> None:
    assert [b.text for b in boxes(convert('<a href="http://example.com">' + text(content="Link") + "</a>")[1])] == ["Link"]
    body = '<switch><text x="10" y="50" font-size="20" systemLanguage="fr">Salut</text>' + text(content="Hi") + "</switch>"
    assert [b.text for b in boxes(convert(body)[1])] == ["Hi"]


# --- text.dominant-baseline (approximate for the values below; the two wrong ones are xfails) --------
# Chromium's shift of the box relative to the alphabetic baseline, in em of a 20 px Liberation Sans text.

CHROMIUM_SHIFT = {"middle": 0.225, "central": 0.35, "hanging": 0.72, "text-after-edge": -0.2, "ideographic": -0.2,
                  "alphabetic": 0.0, "auto": 0.0, "use-script": 0.0, "no-change": 0.0, "reset-size": 0.0}


@pytest.mark.parametrize("value", sorted(CHROMIUM_SHIFT))
def test_dominant_baseline_within_a_fifth_of_an_em_of_the_browser(convert: Convert, value: str) -> None:
    base = only_box(convert(text())[1]).y
    shifted = only_box(convert(text(f'dominant-baseline="{value}"'))[1])
    assert shifted.y - base == pytest.approx(CHROMIUM_SHIFT[value] * 20, abs=0.21 * 20)
    assert shifted.x == pytest.approx(10, abs=0.06)


def test_dominant_baseline_from_a_style_declaration_and_a_rotated_axis_label(convert: Convert) -> None:
    base = only_box(convert(text())[1]).y
    assert only_box(convert(text('style="dominant-baseline:middle"'))[1]).y - base == pytest.approx(4.05, abs=0.3)
    label = '<text x="264" y="147" text-anchor="middle" dominant-baseline="central" font-size="12" transform="rotate(-90 264 147)">Acc</text>'
    box = only_box(convert(label)[1])
    assert box.rot == pytest.approx(270, abs=0.001)


# --- text.baseline-shift ----------------------------------------------------------------------------

@pytest.mark.parametrize("value,baseline", [("sub", -25000), ("super", 30000), ("5", 30000), ("-5", -25000), ("50%", 30000), ("-50%", -25000)])
def test_baseline_shift_becomes_a_native_script_run_with_the_right_sign(convert: Convert, value: str, baseline: int) -> None:
    box = only_box(convert(text("", f'E<tspan baseline-shift="{value}">2</tspan>x'))[1])
    assert [(r.text, r.baseline) for r in box.runs] == [("E", None), ("2", baseline), ("x", None)]


def test_baseline_shift_zero_and_baseline_stay_plain(convert: Convert) -> None:
    for value in ("0", "baseline"):
        assert [r.baseline for r in only_box(convert(text("", f'E<tspan baseline-shift="{value}">2</tspan>'))[1]).runs] == [None, None]


# --- text.tspan-positioning -------------------------------------------------------------------------

def test_x_and_y_lists_place_one_box_per_character(convert: Convert) -> None:
    glyphs = boxes(convert('<text x="10 30 50 70" y="50 60 70 80" font-size="20">ABCD</text>')[1])
    assert [g.text for g in glyphs] == list("ABCD")
    assert [(g.x, g.y) for g in glyphs] == [pytest.approx((10, 34), abs=0.06), pytest.approx((30, 44), abs=0.06),
                                           pytest.approx((50, 54), abs=0.06), pytest.approx((70, 64), abs=0.06)]


def test_dx_and_dy_lists_accumulate_with_the_glyph_advance(convert: Convert) -> None:
    glyphs = boxes(convert('<text x="10" y="50" dx="5 10 15" dy="0 5 10" font-size="20">ABCD</text>')[1])
    advance = 12  # the converter's 0.6 em advance
    xs = [15, 15 + advance + 10, 15 + advance + 10 + advance + 15, 15 + advance + 10 + advance + 15 + advance]
    assert [g.x for g in glyphs] == pytest.approx(xs, abs=0.06)
    assert [g.y for g in glyphs] == pytest.approx([34, 39, 49, 49], abs=0.06)


def test_a_positive_inline_dx_leaves_some_gap_and_no_character_is_lost(convert: Convert) -> None:
    box = only_box(convert(text("", 'AB<tspan dx="30">CD</tspan>'))[1])
    assert box.text.replace(" ", " ").replace(" ", "") == "ABCD"
    assert len(box.text) > 4  # at least one space in front of CD (the full 30 px is the xfail)


# --- text.font-size ---------------------------------------------------------------------------------

@pytest.mark.parametrize("value,points", [("20px", 15.0), ("15pt", 15.0), ("2em", 24.0), ("150%", 18.0), ("1.5rem", 18.0), ("2mm", 5.67),
                                          ("1in", 72.0), ("12.5", 9.38), ("20", 15.0)])
def test_font_size_units(convert: Convert, value: str, points: float) -> None:
    box = only_box(convert(f'<text x="10" y="50" font-size="{value}">Abc</text>')[1])
    assert box.runs[0].size_pt == pytest.approx(points, abs=0.01)


def test_font_size_inherited_from_a_group_set_by_style_and_by_a_style_sheet(convert: Convert) -> None:
    assert only_box(convert('<g font-size="30"><text x="10" y="50">A</text></g>')[1]).runs[0].size_pt == 22.5
    assert only_box(convert('<g font-size="30"><text x="10" y="50" font-size="50%">A</text></g>')[1]).runs[0].size_pt == 11.25
    assert only_box(convert('<text x="10" y="50" style="font-size:18px">A</text>')[1]).runs[0].size_pt == 13.5
    assert only_box(convert('<style>text{font-size:24px}</style><text x="10" y="50">A</text>')[1]).runs[0].size_pt == 18.0


# --- text.font-variant ------------------------------------------------------------------------------

@pytest.mark.parametrize("attributes,cap", [('font-variant="small-caps"', "small"), ('style="font-variant:small-caps"', "small"),
                                            ('font-variant="normal"', None)])
def test_font_variant_shorthand_property(convert: Convert, attributes: str, cap: str) -> None:
    assert run(convert, attributes).cap == cap


# --- text.decoration --------------------------------------------------------------------------------

@pytest.mark.parametrize("attributes,underline,strike", [
    ('text-decoration="underline"', "sng", None), ('text-decoration="line-through"', None, "sngStrike"),
    ('text-decoration="underline line-through"', "sng", "sngStrike"), ('text-decoration="none"', None, None),
    ('style="text-decoration:underline"', "sng", None), ('style="text-decoration: underline double blue"', "sng", None),
    ('text-decoration="blink"', None, None),
])
def test_text_decoration_on_the_text(convert: Convert, attributes: str, underline: str, strike: str) -> None:
    result = run(convert, attributes)
    assert (result.underline, result.strike) == (underline, strike)


def test_decoration_on_the_text_reaches_its_tspans(convert: Convert) -> None:
    box = only_box(convert(text('text-decoration="underline"', "A<tspan>B</tspan>"))[1])
    assert [r.underline for r in box.runs] == ["sng", "sng"]


# --- text.letter-spacing ----------------------------------------------------------------------------

@pytest.mark.parametrize("value,spc", [("3", 225), ("2px", 150), ("-1", -75), ("2pt", 200), ("0", 0), ("normal", None)])
def test_letter_spacing_in_hundredths_of_a_point(convert: Convert, value: str, spc: int) -> None:
    assert run(convert, f'letter-spacing="{value}"').spacing == spc


def test_letter_spacing_from_a_style_declaration_and_on_the_text_itself_like_the_corpus(convert: Convert) -> None:
    assert run(convert, 'style="letter-spacing:2pt"').spacing == 200
    assert run(convert, 'text-anchor="middle" letter-spacing="-0.5" font-weight="700"').spacing == -38  # -0.5 px = -0.375 pt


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

@pytest.mark.parametrize("source,shown", [
    ("a   b\n   c  ", "a b c"), ("  lead   trail  ", "lead trail"), ("a\tb", "a b"), ("\n  indented\n  ", "indented"),
    ("one\r\ntwo", "one two"),
])
def test_default_white_space_is_collapsed_and_trimmed(convert: Convert, source: str, shown: str) -> None:
    assert only_box(convert(text(content=source))[1]).text == shown


def test_the_space_between_an_inline_tspan_and_its_neighbours_is_kept_over_indented_source(convert: Convert) -> None:
    body = '<text x="10" y="50" font-size="20">\n    Reasoning:\n    <tspan font-weight="bold">Let me</tspan>\n    think\n  </text>'
    assert only_box(convert(body)[1]).text == "Reasoning: Let me think"


@pytest.mark.parametrize("source", ["  lead   trail  ", "a   b", "x   y"])
def test_xml_space_preserve_keeps_every_space_on_one_line(convert: Convert, source: str) -> None:
    box = only_box(convert(text('xml:space="preserve"', source))[1])
    assert (box.text, box.lines) == (source, 1)


def test_xml_space_default_collapses_again(convert: Convert) -> None:
    assert only_box(convert(text('xml:space="default"', "  lead   trail  "))[1]).text == "lead trail"


def test_white_space_nowrap_changes_nothing(convert: Convert) -> None:
    assert only_box(convert(text('style="white-space:nowrap"', "a   b  c"))[1]).text == "a b c"


# --- text.fill-and-stroke ---------------------------------------------------------------------------

@pytest.mark.parametrize("fill,colour", [("red", "FF0000"), ("#0f0", "00FF00"), ("#336699", "336699"), ("rgb(255,0,0)", "FF0000")])
def test_solid_fill_colours(convert: Convert, fill: str, colour: str) -> None:
    assert run(convert, f'fill="{fill}"').colour == colour


def test_fill_from_style_style_sheet_group_and_tspan_override(convert: Convert) -> None:
    assert run(convert, 'style="fill:red"').colour == "FF0000"
    assert run(convert, "", wrapper="<style>text{fill:#123456}</style>@@").colour == "123456"
    body = '<g fill="green"><text x="10" y="50" font-size="20">A<tspan fill="red">B</tspan></text></g>'
    assert [r.colour for r in only_box(convert(body)[1]).runs] == ["008000", "FF0000"]


def test_fill_opacity_and_opacity_become_alpha(convert: Convert) -> None:
    assert run(convert, 'fill="red" fill-opacity="0.5"').alpha == 50000
    assert run(convert, 'fill="red" opacity="0.5"').alpha == 50000


def test_gradient_fill_is_a_native_text_gradient(convert: Convert) -> None:
    defs = '<defs><linearGradient id="g"><stop offset="0" stop-color="red"/><stop offset="1" stop-color="blue"/></linearGradient></defs>'
    result = run(convert, 'fill="url(#g)"', wrapper=defs + "@@")
    assert result.has_gradient


def test_stroke_becomes_a_run_outline_with_width_colour_and_opacity(convert: Convert) -> None:
    result = run(convert, 'fill="red" stroke="blue" stroke-width="2" stroke-opacity="0.5"')
    assert (result.colour, result.outline_colour, result.outline_px) == ("FF0000", "0000FF", 2.0)


def test_stroke_none_on_a_tspan_removes_the_outline_of_that_run(convert: Convert) -> None:
    box = only_box(convert(text('stroke="blue" stroke-width="2"', 'A<tspan stroke="none">B</tspan>'))[1])
    assert [r.outline_colour for r in box.runs] == ["0000FF", None]


# --- text.characters-alphabetic / text.cjk / text.private-use ---------------------------------------

@pytest.mark.parametrize("sample", [
    "The quick brown fox 0123456789 !\"#$%'()*+,-./:;=?@[]^_`{|}~",
    "ÀÉÎÕÜ ñ ß ÿ ¿ ¡ « » ½ ± ×", "Łódź Žižek œ Ǆ ő ă ș", "ΑΒΓ αβγ ΩΨ ώ", "ДЖЗ дж Ёё ы", "— – “quoted” ‘s’ … • ‰ € £ ¥ ′ ″",
])
def test_alphabetic_scripts_and_punctuation_reach_the_slide(convert: Convert, sample: str) -> None:
    assert only_box(convert(text(content=escape(sample)))[1]).text == sample


def test_xml_escapes_and_cdata_and_character_references(convert: Convert) -> None:
    assert only_box(convert(text(content="A &amp; B &lt; C &gt; D &quot;q&quot; &#233; &#x4E2D;"))[1]).text == 'A & B < C > D "q" é 中'
    assert only_box(convert(text(content="<![CDATA[x < y && z]]>"))[1]).text == "x < y && z"


def test_a_zero_width_space_is_kept(convert: Convert) -> None:
    assert only_box(convert(text(content="A\u200bB"))[1]).text == "A\u200bB"


@pytest.mark.parametrize("sample", ["中文", "日本語のテキスト", "한국어 텍스트", "你好，世界！（测试）「引用」", "中文 mixed English 日本語 한국어 123"])
def test_cjk_characters_and_fullwidth_punctuation_are_kept(convert: Convert, sample: str) -> None:
    box = only_box(convert(text('font-family="Arial"', sample))[1])
    assert (box.text, box.lines, len(box.runs)) == (sample, 1, 1)


def test_a_centred_cjk_text_is_centred(convert: Convert) -> None:
    box = only_box(convert(text('text-anchor="middle"', "中文标题", x=200))[1])
    assert box.algn == "ctr" and box.x + box.w / 2 == pytest.approx(200, abs=0.06)


def test_other_private_use_characters_are_kept(convert: Convert) -> None:
    for sample in ("priv  icon ", "", "\U000f0000 plane 15"):
        assert only_box(convert(text(content=sample))[1]).text == sample


@pytest.mark.parametrize("prefix", ["﻿", "﻿<?xml version=\"1.0\" encoding=\"UTF-8\"?>"])
def test_a_string_starting_with_a_byte_order_mark_converts_with_all_its_text(converter: Converter, tmp_path: Path, prefix: str) -> None:
    target = tmp_path / "o.pptx"
    result = converter.convert_text(prefix + svg_document(text(content="After the BOM")), target)
    assert result.ok, result.error_message
    assert [b.text for b in boxes(slide_root(target))] == ["After the BOM"]


def test_a_file_starting_with_a_byte_order_mark_converts_too(converter: Converter, tmp_path: Path) -> None:
    source = tmp_path / "bom.svg"
    source.write_bytes(b"\xef\xbb\xbf" + svg_document(text(content="From file")).encode("utf-8"))
    result = converter.convert_file(source, tmp_path / "o.pptx")
    assert result.ok, result.error_message
    assert [b.text for b in boxes(slide_root(tmp_path / "o.pptx"))] == ["From file"]


def test_a_byte_order_mark_inside_a_text_is_zero_width_and_dropped(convert: Convert) -> None:
    assert only_box(convert(text(content="﻿After BOM"))[1]).text == "After BOM"


# --- empty and whitespace-only texts, very long strings ---------------------------------------------

@pytest.mark.parametrize("content", ["", "   ", "\n  \n", "<tspan> </tspan>"])
def test_empty_and_whitespace_only_texts_draw_nothing_and_the_rest_is_kept(convert: Convert, content: str) -> None:
    _, root = convert('<rect x="300" y="200" width="30" height="30" fill="#008000"/>' + text(content=content) + text(content="kept", y=90))
    assert [b.text for b in boxes(root)] == ["kept"]


def test_a_drawing_of_one_empty_text_is_nothing_to_draw(converter: Converter, tmp_path: Path) -> None:
    result = converter.convert_text(svg_document(text(content="   ")), tmp_path / "o.pptx")
    assert not result.ok and "nothing to draw" in result.error_message


def test_a_two_thousand_word_line_keeps_every_character_in_one_box(convert: Convert) -> None:
    long_text = "word " * 1999 + "word"
    box = only_box(convert(text(content=long_text))[1])
    assert box.text == long_text and box.lines == 1

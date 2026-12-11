"""text.characters-alphabetic: alphabetic scripts, punctuation, XML escapes, byte order marks, empty and very long texts.

DrawingML numbers as in ``test_text_position.py`` (box top = y - 0.8 em, zero insets, ``wrap="none"``). The space
characters of the row (U+00A0, U+2003, ...) are in ``test_text_space.py``.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable
from xml.sax.saxutils import escape

import pytest

from conftest import Converted, slide_root, svg_document
from features.textkit import boxes, only_box
from svgpptx import Converter

Convert = Callable[..., Converted]


def text(attributes: str = "", content: str = "Abc", x: float = 10, y: float = 50, size: int = 20) -> str:
    return f'<text x="{x:g}" y="{y:g}" font-size="{size}" {attributes}>{content}</text>'


@pytest.mark.parametrize("sample", [
    "The quick brown fox 0123456789 !\"#$%'()*+,-./:;=?@[]^_`{|}~",
    "ÀÉÎÕÜ ñ ß ÿ ¿ ¡ « » ½ ± ×", "Łódź Žižek œ Ǆ ő ă ș", "ΑΒΓ αβγ ΩΨ ώ", "ДЖЗ дж Ёё ы", "— – “quoted” ‘s’ … • ‰ € £ ¥ ′ ″",
])
def test_alphabetic_scripts_and_punctuation_reach_the_slide(convert: Convert, sample: str) -> None:
    assert only_box(convert(text(content=escape(sample)))[1]).text == sample


def test_xml_escapes_and_cdata_and_character_references(convert: Convert) -> None:
    assert only_box(convert(text(content="A &amp; B &lt; C &gt; D &quot;q&quot; &#233; &#x4E2D;"))[1]).text == 'A & B < C > D "q" é 中'
    assert only_box(convert(text(content="<![CDATA[x < y && z]]>"))[1]).text == "x < y && z"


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

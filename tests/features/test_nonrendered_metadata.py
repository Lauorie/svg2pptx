"""``<title>``, ``<desc>`` and ``<metadata>`` are never drawn: no shape, no characters; a shape's title is its alt text."""
from __future__ import annotations

from typing import Callable

import pytest

from conftest import Converted, P, frame, shapes, text_of, text_shapes
from features.paintkit import solid
from features.shapegeom import _to_slide as to_slide

Convert = Callable[..., Converted]
EMU = 9525
RDF = ('<metadata><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns:dc="http://purl.org/dc/elements/1.1/">'
       '<rdf:Description><dc:title>Hidden words</dc:title><dc:creator>Nobody</dc:creator></rdf:Description></rdf:RDF></metadata>')
RECT = '<rect x="20" y="30" width="100" height="50" fill="#ff0000"/>'
WORDS = ("Hidden", "Nobody", "caption", "described")


def drawn_characters(root) -> str:
    return " ".join(text_of(shape) for shape in shapes(root))


@pytest.mark.parametrize("body", [
    f"<title>caption</title><desc>described</desc>{RDF}{RECT}",
    f"<g><title>caption</title><desc>described</desc>{RDF}{RECT}</g>",
    f'<rect x="20" y="30" width="100" height="50" fill="#ff0000"><title>caption</title><desc>described</desc>{RDF}</rect>',
    f'<g transform="translate(0 0)"><desc>described</desc><g><title>caption</title>{RECT}</g></g>{RDF}',
    f"<defs><title>caption</title>{RDF}</defs>{RECT}<desc>described</desc>",
])
def test_title_desc_and_metadata_draw_nothing(convert: Convert, body: str) -> None:
    """One red rectangle at (20, 30) 100 x 50 and nothing else, wherever the three elements stand."""
    result, root = convert(body)
    (shape,) = shapes(root)
    x, y, width, height = frame(shape)
    assert to_slide(shape, x, y) == pytest.approx((20 * EMU, 30 * EMU), abs=1) and to_slide(shape, x + width, y + height) == pytest.approx((120 * EMU, 80 * EMU), abs=1)
    assert solid(shape) == ((255, 0, 0), 1.0)
    assert result.stats["shapes"] == 1 and result.stats["text_shapes"] == 0
    assert not any(word in drawn_characters(root) for word in WORDS)


@pytest.mark.parametrize("text", [
    '<text x="20" y="60" font-size="20"><title>caption</title>Shown</text>',
    '<text x="20" y="60" font-size="20">Shown<desc>described</desc></text>',
    f'<text x="20" y="60" font-size="20">Sho<tspan><title>caption</title>wn</tspan>{RDF}</text>',
    '<text x="20" y="60" font-size="20"><title>caption</title><desc>described</desc>Shown</text>',
])
def test_inside_a_text_their_characters_are_not_text(convert: Convert, text: str) -> None:
    _, root = convert(text)
    (shape,) = text_shapes(root)
    assert text_of(shape) == "Shown"


@pytest.mark.parametrize(("body", "expected"), [
    ('<rect x="20" y="30" width="100" height="50" fill="#ff0000"><title>A red box</title></rect>', "A red box"),
    ('<circle cx="60" cy="60" r="30"><title>Dot &amp; more</title><desc>described</desc></circle>', "Dot & more \u2014 described"),
    ('<circle cx="60" cy="60" r="30"><desc>described</desc></circle>', "described"),
    ('<circle cx="60" cy="60" r="30"/>', None),
])
def test_the_title_and_description_of_a_shape_are_its_alt_text(convert: Convert, body: str, expected: str) -> None:
    """svg2ooxml writes ``title - desc`` into the description of the shape (the alt-text pane of PowerPoint); nothing is drawn for them."""
    result, root = convert(body)
    (shape,) = shapes(root)
    assert shape.find(f"{P}nvSpPr/{P}cNvPr").get("descr") == expected and result.stats["text_shapes"] == 0

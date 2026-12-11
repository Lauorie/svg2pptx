"""A bitmap that cannot be decoded is dropped and reported; nothing is drawn for it (feature bitmaps.corrupt-data)."""
from __future__ import annotations

import base64
import io
import random
from pathlib import Path
from typing import Callable, Tuple

import pytest
from PIL import Image

from conftest import EMU, Converted, data_uri, frame, media, pictures, shapes
from svgpptx import ConversionWarning

VALID_FRAME = (20 * EMU, 30 * EMU, 80 * EMU, 60 * EMU)    # the valid picture: x=20 y=30 80x60
RECT_FRAME = (200 * EMU, 150 * EMU, 100 * EMU, 50 * EMU)  # the vector shape: x=200 y=150 100x50


def _noise_png(width: int = 60, height: int = 40) -> bytes:
    """A PNG whose data does not compress away, so cutting it really loses pixels."""
    rng = random.Random(7)
    image = Image.new("RGB", (width, height))
    image.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(width * height)])
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def _uri(raw: bytes, mime: str = "image/png") -> str:
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def _truncated_png() -> bytes:
    """Valid signature, header and the start of the data; the rest is missing."""
    raw = _noise_png()
    return raw[: len(raw) // 2]


CORRUPT = {
    "truncated-png": _uri(_truncated_png()),
    "not-an-image": _uri(b"this is plain text, not a picture at all", "image/png"),
    "png-labelled-jpeg-truncated": _uri(_truncated_png(), "image/jpeg"),
    "invalid-base64": "data:image/jpeg;base64," + base64.b64encode(_noise_png()).decode("ascii")[:-3] + "!!",
    "bad-padding": "data:image/png;base64," + base64.b64encode(_noise_png()).decode("ascii")[:-5],
}


def _good_and_shape() -> str:
    valid = data_uri(Image.new("RGB", (80, 60), (200, 30, 30)))
    return (f'<image href="{valid}" x="20" y="30" width="80" height="60"/>'
            f'<rect x="200" y="150" width="100" height="50" fill="#0000ff"/>')


def _assert_dropped(result, target: Path, root, corrupt: int) -> None:
    """Nothing is drawn for the corrupt bitmaps; the valid picture and the rectangle keep their frames."""
    assert ConversionWarning.UNREADABLE_BITMAPS in result.warnings
    assert result.stats["images_unreadable"] == corrupt
    drawn = pictures(root)
    assert [frame(picture) for picture in drawn] == [VALID_FRAME]
    assert [medium.size for medium in media(target)] == [(80, 60)]
    assert [frame(shape) for shape in shapes(root)] == [RECT_FRAME]


@pytest.fixture()
def run(converter, tmp_path: Path) -> Callable[[str, str], Tuple[Converted, Path]]:
    """Convert a body (with the valid picture and the rectangle appended) and return result, slide and package."""
    from conftest import slide_root, svg_document

    def go(body: str, defs: str = "") -> Tuple:
        target = tmp_path / "out.pptx"
        result = converter.convert_text(svg_document(body + _good_and_shape(), defs=defs), target)
        assert result.ok, result.error_message
        return result, target, slide_root(target)
    return go


@pytest.mark.parametrize("kind", sorted(CORRUPT))
def test_corrupt_bitmap_at_natural_size_is_dropped(run, kind: str) -> None:
    """No crop and no resize is needed (60x40 shown as 60x40), yet nothing may be drawn."""
    result, target, root = run(f'<image href="{CORRUPT[kind]}" x="120" y="30" width="60" height="40"/>')
    _assert_dropped(result, target, root, 1)


@pytest.mark.parametrize("kind", ["truncated-png", "png-labelled-jpeg-truncated"])
def test_corrupt_bitmap_that_needs_a_crop_is_dropped(run, kind: str) -> None:
    """A rectangular clip-path would crop it, an oversized display would shrink it."""
    clip = '<clipPath id="c"><rect x="130" y="40" width="30" height="20"/></clipPath>'
    body = (f'<g clip-path="url(#c)"><image href="{CORRUPT[kind]}" x="100" y="20" width="120" height="80"/></g>'
            f'<image href="{CORRUPT[kind]}" x="0" y="120" width="1800" height="1200"/>')
    result, target, root = run(body, defs=clip)
    _assert_dropped(result, target, root, 2)


def test_corrupt_bitmap_in_a_scaled_group_is_dropped(run) -> None:
    result, target, root = run(f'<g transform="scale(0.5)"><image href="{CORRUPT["truncated-png"]}" x="240" y="60" width="120" height="80"/></g>')
    _assert_dropped(result, target, root, 1)


def test_corrupt_bitmap_placed_through_use_is_dropped(run) -> None:
    """One corrupt bitmap defined once and placed twice is one corrupt bitmap and no picture."""
    defs = f'<image id="bad" href="{CORRUPT["truncated-png"]}" width="60" height="40"/>'
    result, target, root = run('<use href="#bad" x="120" y="30"/><use href="#bad" x="120" y="100"/>', defs=defs)
    _assert_dropped(result, target, root, 1)


def test_every_corrupt_bitmap_of_a_document_is_counted_and_dropped(run) -> None:
    """The 18-bitmaps-all-corrupt class: many corrupt bitmaps, one warning, the rest intact."""
    body = "".join(f'<image href="{CORRUPT[kind]}" x="{120 + 10 * index}" y="30" width="60" height="40"/>'
                   for index, kind in enumerate(sorted(CORRUPT)))
    result, target, root = run(body)
    _assert_dropped(result, target, root, len(CORRUPT))
    assert result.warnings.count(ConversionWarning.UNREADABLE_BITMAPS) == 1


def test_readable_bitmap_with_a_wrong_mime_type_is_still_drawn(run) -> None:
    """Only the content decides: a good PNG labelled image/jpeg is drawn at its place."""
    png = io.BytesIO()
    Image.new("RGB", (60, 40), (10, 200, 10)).save(png, "PNG")
    result, target, root = run(f'<image href="{_uri(png.getvalue(), "image/jpeg")}" x="120" y="30" width="60" height="40"/>')
    assert ConversionWarning.UNREADABLE_BITMAPS not in result.warnings
    assert result.stats["images_unreadable"] == 0
    assert sorted(frame(picture) for picture in pictures(root)) == sorted([VALID_FRAME, (120 * EMU, 30 * EMU, 60 * EMU, 40 * EMU)])
    assert sorted(medium.size for medium in media(target)) == [(60, 40), (80, 60)]

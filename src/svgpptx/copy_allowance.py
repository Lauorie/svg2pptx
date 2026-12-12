"""Bound what the copies of a subtree may cost in embedded bitmaps.

``render_walk`` copies a ``<use>`` target that is drawn in differently styled places, ``use_inline`` writes a
``<use>`` out as a copy of its target and ``marker_instances`` copies the content of a marker to every vertex it is
drawn at. All run before the bitmap pass (``bitmaps``) has cropped and resampled the
pictures, so a copy of a group that holds a picture holds the whole picture again: its base64 text in memory and,
in the bitmap pass, one more decoding. A group with a 13 MB photograph and a dashed line, used 200 times, was
2.6 GB of copies (the conversion was stopped for memory) where the document without the dashed line converts in
a second: the bitmap pass processes a shared picture once and only then copies it to where it is used.

So the copies made before the bitmap pass are counted: the bytes of the ``data:`` URIs and, from the bitmap headers,
the pixels to decode. A copy over the allowance is not made. For ``use_inline`` that leaves the ``<use>`` in the
document; the bitmap pass then writes it out itself, after the picture has been processed (the shapes in it get
their gradients all the same; markers drawn as shapes and dashes scaled with the use are what such a use goes
without). For ``render_walk`` the target keeps the look of the first place it is drawn in, as it does over the
bound on copied elements; a marker is left to the converter, as it is over the bound on marker copies.
"""
from __future__ import annotations

from typing import Dict, Tuple

from lxml import etree

from .bitmap_budget import header_pixels
from .bitmaps import _is_embedded
from .geometry import XLINK_HREF, tag

MAX_BITMAP_BYTES = 32 * 1024 * 1024   # of data: URIs copied per pass (two copies of a 13 MB photograph; each costs the bitmap pass half a second)
MAX_BITMAP_PIXELS = 64_000_000        # pixels the copies add to what the bitmap pass decodes (12 ms a megapixel: 0.8 s)


class BitmapAllowance:
    """What one pass may still copy in embedded bitmaps."""

    def __init__(self, max_bytes: int = MAX_BITMAP_BYTES, max_pixels: int = MAX_BITMAP_PIXELS) -> None:
        self._bytes, self._pixels = max_bytes, max_pixels
        self._costs: Dict[etree._Element, Tuple[int, int]] = {}
        self.refused = 0  # copies not made

    def _cost(self, image: etree._Element) -> Tuple[int, int]:
        if image not in self._costs:
            reference = image.get("href") or image.get(XLINK_HREF) or ""
            self._costs[image] = (len(reference), header_pixels(reference)) if _is_embedded(reference) else (0, 0)
        return self._costs[image]

    def take(self, target: etree._Element, copies: int = 1) -> bool:
        """Whether ``copies`` more copies of ``target`` fit; when they do, they are counted."""
        size = pixels = 0
        for image in target.iter(tag("image")):
            cost = self._cost(image)
            size, pixels = size + cost[0] * copies, pixels + cost[1] * copies
        if size > self._bytes or pixels > self._pixels:
            self.refused += 1
            return False
        self._bytes, self._pixels = self._bytes - size, self._pixels - pixels
        return True

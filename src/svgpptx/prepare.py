"""Rewrite an SVG into the form svg2ooxml converts correctly.

Parses the document once, looks for features the converter cannot draw (``unsupported``; on the
document as written and again once its CSS is resolved), resolves its CSS into attributes
(``css``), applies the bitmap rewrites (``bitmaps``), the marker rewrite (``markers``) and the
text rewrites (``text``), and serialises it again.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Tuple

from lxml import etree

from .bitmaps import BitmapConfig, BitmapStats, rewrite_bitmaps
from .css import inline_css, normalise_font_weights
from .lenient import parse_svg
from .markers import inherit_markers, tag_marked_lines
from .text import mark_script_runs, normalise_whitespace, split_stacked_texts, tag_rotated_texts
from .tspans import flatten_tspans, inherit_text_anchor
from .unsupported import find_unsupported, merge

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PrepareStats:
    """What ``prepare_svg`` did to one SVG."""

    bitmaps: BitmapStats
    css_styled: int
    markers_inherited: int
    texts_split: int
    texts_rotated: int
    script_runs: int
    bytes_before: int
    bytes_after: int
    xml_recovered: bool
    unsupported: Tuple[str, ...] = ()  # ids of the features the converter cannot draw (``unsupported.DETECTORS``)


def prepare_svg(svg_text: str, cfg: BitmapConfig) -> Tuple[str, PrepareStats]:
    """Rewrite an SVG for conversion.

    Args:
        svg_text: The SVG document.
        cfg: Bitmap rewriting settings.

    Returns:
        The rewritten SVG (the input text itself when nothing changed) and statistics.

    Raises:
        InvalidSvgError: When the input is not an SVG document.
    """
    before = len(svg_text.encode("utf-8"))
    root, recovered = parse_svg(svg_text)
    as_written = find_unsupported(root)  # before any rewrite: constructs a later step removes are still seen
    styled = inline_css(root)  # first: everything below reads plain attributes
    unsupported = merge(as_written, find_unsupported(root))  # again: properties set only by style sheets are attributes now
    if unsupported:
        logger.warning("unsupported SVG features: %s", ", ".join(unsupported))
    styled += normalise_font_weights(root)
    styled += normalise_whitespace(root)
    styled += inherit_text_anchor(root)
    bitmaps = rewrite_bitmaps(root, cfg)
    markers = inherit_markers(root)
    tag_marked_lines(root)
    split = split_stacked_texts(root)
    styled += normalise_whitespace(root)  # the lines split off start and end clean
    styled += flatten_tspans(root)  # after splitting: the lines' inline tspans become flat runs
    scripts = mark_script_runs(root)  # before tagging: a shifted tspan would break the text into several boxes
    rotated = tag_rotated_texts(root)  # after splitting, so every line carries its own anchor
    if not (styled or bitmaps.changed or markers or split or rotated or scripts or recovered):
        return svg_text, PrepareStats(bitmaps, 0, 0, 0, 0, 0, before, before, False, unsupported)
    text = etree.tostring(root, encoding="unicode")
    return text, PrepareStats(bitmaps, styled, markers, split, rotated, scripts, before, len(text.encode("utf-8")), recovered,
                              unsupported)

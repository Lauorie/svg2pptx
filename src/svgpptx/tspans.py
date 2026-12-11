"""Simplify the structure of SVG texts before conversion.

* ``text-anchor`` is inherited, and the SVGs often set it once on a group.
  svg2ooxml only honours it on the text itself (other inherited text properties
  are fine), so centred labels come out left-aligned at their anchor.
* svg2ooxml mishandles tspans nested in tspans and tspans with ``dx`` (formulas
  such as ``e<tspan dy="-8">-(<tspan font-style="italic">x</tspan>...)``): parts
  vanish or land elsewhere. A text whose tspans are all inline is rewritten as a
  flat list of tspans carrying the same styling; a ``dx`` gap becomes spaces.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from lxml import etree

from .geometry import length, tag

POSITIONING = ("x", "y", "dx", "dy", "rotate", "id")
NO_BREAK_SPACE = " "
SPACE_WIDTH_IN_EM = 0.28
MAX_GAP_SPACES = 1000  # a dx of 1e9 must not become a billion characters
DEFAULT_FONT_SIZE = 16.0
# (styling, dy to apply before it, characters); styling None marks characters of the text itself.
Segment = Tuple[Optional[Dict[str, str]], Optional[str], str]


def inherit_text_anchor(root: etree._Element) -> int:
    """Copy an inherited ``text-anchor`` onto every text that has none. Returns texts changed."""
    changed = 0
    for text in root.iter(tag("text")):
        if text.get("text-anchor"):
            continue
        for ancestor in text.iterancestors():
            anchor = ancestor.get("text-anchor")
            if anchor:
                text.set("text-anchor", anchor)
                changed += 1
                break
    return changed


def _gap(dx: Optional[str], font_size: float) -> str:
    """Spaces about as wide as a positive ``dx``."""
    width = length(dx) if dx else None
    if not width or width <= 0 or font_size <= 0:
        return ""
    return NO_BREAK_SPACE * min(MAX_GAP_SPACES, max(1, round(width / (SPACE_WIDTH_IN_EM * font_size))))


def _segments(node: etree._Element, styling: Dict[str, str], font_size: float, pending_dy: List[str],
              found: List[Segment]) -> None:
    """Collect the characters below a tspan in reading order with their resolved styling."""
    own = {**styling, **{key: value for key, value in node.attrib.items() if key not in POSITIONING}}
    own_size = length(own.get("font-size")) or font_size
    if node.get("dy"):
        pending_dy.append(node.get("dy"))
    lead = _gap(node.get("dx"), own_size)

    def emit(characters: Optional[str], prefix: str = "") -> None:
        if not characters and not prefix:
            return
        dy = None
        if pending_dy:
            total = sum(length(value) or 0.0 for value in pending_dy)
            dy = f"{total:g}" if all(length(value) is not None for value in pending_dy) else pending_dy[-1]
            pending_dy.clear()
        found.append((own, dy, prefix + (characters or "")))

    emit(node.text, lead)
    for child in node:
        if child.tag == tag("tspan"):
            _segments(child, own, own_size, pending_dy, found)
        emit(child.tail)


def _is_inline(text: etree._Element) -> bool:
    """True when a text holds only tspans, none of which starts a new line or uses ``rotate``."""
    for node in text.iterdescendants():
        if node.tag != tag("tspan") or node.get("x") or node.get("y") or node.get("rotate"):
            return False
    return True


def flatten_tspans(root: etree._Element) -> int:
    """Flatten nested and ``dx``-shifted inline tspans into plain sibling tspans. Returns texts rewritten."""
    rewritten = 0
    for text in root.iter(tag("text")):
        spans = list(text.iterdescendants())
        if not spans or not _is_inline(text):
            continue
        if not any(len(span) or span.get("dx") for span in spans):
            continue  # already flat
        font_size = length(text.get("font-size")) or DEFAULT_FONT_SIZE
        found: List[Segment] = []
        pending_dy: List[str] = []
        for child in list(text):
            _segments(child, {}, font_size, pending_dy, found)
            if child.tail:
                found.append((None, None, child.tail))
            text.remove(child)
        previous: Optional[etree._Element] = None
        for styling, dy, characters in found:
            if styling is None:
                if previous is None:
                    text.text = (text.text or "") + characters
                else:
                    previous.tail = (previous.tail or "") + characters
                continue
            previous = etree.SubElement(text, tag("tspan"), styling)
            if dy:
                previous.set("dy", dy)
            previous.text = characters
        rewritten += 1
    return rewritten

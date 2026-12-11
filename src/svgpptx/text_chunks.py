"""Texts whose characters are positioned one by one, rewritten as plain texts.

``x``/``y``/``dx``/``dy`` may be lists: one value per character. SVG lays such a text out in chunks: every character
with an absolute ``x`` or ``y`` starts a new chunk, which ``text-anchor`` aligns on that position; ``dx``/``dy`` move
the pen inside a chunk. svg2ooxml draws one frame per glyph, always left-aligned at the glyph's ``x``.

Here every chunk becomes a text element of its own at its position (so the anchor applies to it, as in Chromium),
with the ``dx`` inside it as gaps (``text_spacing.GAP``) and the ``dy`` as shifts (``text_baseline``). Characters whose
absolute positions merely restate where the previous character ends, as in SVGs exported from PDF, stay in one
chunk when the face's metrics are known. A ``dx`` that moves the pen back over the character before it starts a new
chunk too: character spacing cannot move a renderer's pen backwards.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from lxml import etree

from .geometry import tag
from .lengths import fmt_number, font_size_px, to_user_units
from .text_fonts import inherited
from .text_metrics import advance, metrics_known
from .text_spacing import GAP, letter_spacing
from .text_tree import is_drawn

_ATTRIBUTES = ("x", "y", "dx", "dy")
_POSITIONING = (*_ATTRIBUTES, "rotate", "id", "textLength", "lengthAdjust")
MERGE_WITHIN_EM = 0.5  # absolute positions this close to the natural pen position continue the chunk


@dataclass
class _Glyph:
    character: str
    styling: Optional[Dict[str, str]]  # attributes of the tspan that styles it; None for the text itself
    styled: etree._Element
    x: Optional[float] = None
    y: Optional[float] = None
    dx: float = 0.0
    dy: float = 0.0


@dataclass
class _Chunk:
    x: float
    y: float
    origin: int = 0  # the chunk of the SVG layout it was cut from (a backwards dx cuts one into several)
    placed: bool = False  # True: x is the left edge of the characters, whatever the text's anchor
    glyphs: List[_Glyph] = field(default_factory=list)
    gaps: List[float] = field(default_factory=list)   # extra space after each glyph
    drops: List[float] = field(default_factory=list)  # dy applied in front of each glyph


def _lists(node: etree._Element) -> Optional[Dict[str, List[float]]]:
    found: Dict[str, List[float]] = {}
    for name in _ATTRIBUTES:
        values = [to_user_units(node, value, "y" if name.endswith("y") else "x") for value in (node.get(name) or "").replace(",", " ").split()]
        if any(value is None for value in values):
            return None
        found[name] = [value for value in values if value is not None]
    return found


def _glyphs(text: etree._Element) -> Optional[List[_Glyph]]:
    """Every character of a text with the positioning attributes that apply to it (the innermost list wins)."""
    glyphs: List[_Glyph] = []

    def walk(node: etree._Element, styling: Optional[Dict[str, str]]) -> bool:
        lists = _lists(node)
        if lists is None:
            return False
        first = len(glyphs)

        def emit(characters: Optional[str]) -> None:
            glyphs.extend(_Glyph(character, styling, node) for character in characters or "")

        emit(node.text)
        for child in node:
            if not is_drawn(child):
                continue
            if child.tag != tag("tspan"):
                return False
            own = {key: value for key, value in child.attrib.items() if key not in _POSITIONING}
            if not walk(child, {**(styling or {}), **own}):
                return False
            emit(child.tail)
        for name, values in lists.items():
            for glyph, value in zip(glyphs[first:], values):  # written after the children: an inner list has already claimed its glyphs
                if getattr(glyph, f"_{name}", False):
                    continue
                setattr(glyph, name, value)
                setattr(glyph, f"_{name}", True)
        return True

    return glyphs if walk(text, None) else None


def _pen_advance(glyph: _Glyph) -> float:
    spacing = letter_spacing(glyph.styled)
    return advance(glyph.character, glyph.styled) + (spacing or 0.0)


def _chunks(text: etree._Element, glyphs: List[_Glyph]) -> List[_Chunk]:
    start_anchored = (inherited(text, "text-anchor") or "start").strip().lower() == "start"
    chunks: List[_Chunk] = []
    pen = 0.0  # where the next glyph would start if nothing moved it, relative to the chunk's x
    for glyph in glyphs:
        current = chunks[-1] if chunks else None
        target_x = None if glyph.x is None else glyph.x + glyph.dx
        backwards = False
        if current is not None and glyph.y is None:
            natural = current.x + pen
            if (target_x is not None and start_anchored and metrics_known(glyph.styled)
                    and abs(target_x - natural) <= MERGE_WITHIN_EM * font_size_px(glyph.styled)):
                glyph.dx, target_x = target_x - natural, None  # the position restates the pen: a gap
            elif target_x is None and current.glyphs and glyph.dx < -_pen_advance(current.glyphs[-1]):
                target_x, glyph.dy = natural + glyph.dx, glyph.dy + sum(current.drops)  # backwards: a chunk of its own
                backwards = True
        if current is None or target_x is not None or glyph.y is not None:
            x = target_x if target_x is not None else (current.x + pen + glyph.dx if current is not None else glyph.dx)
            y = (glyph.y if glyph.y is not None else (current.y if current is not None else 0.0)) + (glyph.dy if glyph.y is not None or current is None else 0.0)
            keep_drop = glyph.dy if (glyph.y is None and current is not None) else 0.0
            current = _Chunk(x, y, current.origin if (backwards and current is not None) else len(chunks))
            chunks.append(current)
            current.glyphs.append(glyph)
            current.gaps.append(0.0)
            current.drops.append(keep_drop)
            pen = _pen_advance(glyph)
            continue
        if glyph.dx:
            current.gaps[-1] += glyph.dx
        current.glyphs.append(glyph)
        current.gaps.append(0.0)
        current.drops.append(glyph.dy)
        pen += glyph.dx + _pen_advance(glyph)
    # The anchor aligns the extent of the whole SVG chunk (Chromium): its leftmost start, its middle or its rightmost end.
    anchor = (inherited(text, "text-anchor") or "start").strip().lower()
    for origin in {chunk.origin for chunk in chunks}:
        parts = [chunk for chunk in chunks if chunk.origin == origin]
        if len(parts) < 2:
            continue
        left = min(part.x for part in parts)
        right = max(part.x + sum(_pen_advance(glyph) for glyph in part.glyphs) + sum(part.gaps) for part in parts)
        shift = parts[0].x - {"middle": (left + right) / 2.0, "end": right}.get(anchor, left)
        for part in parts:
            part.x, part.placed = part.x + shift, True
    return chunks


def _write(text: etree._Element, chunk: _Chunk) -> etree._Element:
    """The text element of one chunk."""
    element = etree.Element(text.tag, {key: value for key, value in text.attrib.items() if key not in _POSITIONING})
    element.set("x", fmt_number(round(chunk.x, 4)))
    if chunk.placed:
        element.set("text-anchor", "start")
    element.set("y", fmt_number(round(chunk.y, 4)))
    shared = chunk.glyphs[0].styling
    if shared is not None and all(glyph.styling == shared for glyph in chunk.glyphs):
        element.attrib.update(shared)  # one styling for the whole chunk: it is the text's (the frame follows its font size)
    else:
        shared = None
    runs: List[Tuple[Optional[Dict[str, str]], str, float, float]] = []  # styling, characters, drop before, gap after
    for glyph, gap, drop in zip(chunk.glyphs, chunk.gaps, chunk.drops):
        styling = None if shared is not None else glyph.styling
        if runs and runs[-1][0] == styling and not drop and not runs[-1][3]:
            runs[-1] = (styling, runs[-1][1] + glyph.character, runs[-1][2], gap)
        else:
            runs.append((styling, glyph.character, drop, gap))
    previous: Optional[etree._Element] = None
    for styling, characters, drop, gap in runs:
        if styling is None and not drop and not gap:
            if previous is None:
                element.text = (element.text or "") + characters
            else:
                previous.tail = (previous.tail or "") + characters
            continue
        if gap and len(characters) > 1:  # the gap belongs to the last character alone
            head = etree.SubElement(element, tag("tspan"), styling or {})
            head.text = characters[:-1]
            if drop:
                head.set("dy", fmt_number(drop))
            characters, drop = characters[-1], 0.0
        previous = etree.SubElement(element, tag("tspan"), styling or {})
        previous.text = characters
        if drop:
            previous.set("dy", fmt_number(drop))
        if gap:
            previous.set(GAP, fmt_number(gap))
    return element


def _moves_back(text: etree._Element) -> bool:
    return any((value.strip().startswith("-")) for node in text.iter() if isinstance(node.tag, str)
               for value in (node.get("dx") or "").replace(",", " ").split())


def _wanted(text: etree._Element) -> bool:
    """True for a text with a list of positions, or with a ``dx`` that may move the pen backwards."""
    if any(node.get("rotate") for node in text.iter() if isinstance(node.tag, str)):
        return False  # per-glyph rotation: reported as unsupported, left to the converter
    lists = any(len((node.get(name) or "").replace(",", " ").split()) > 1 for node in text.iter() if isinstance(node.tag, str) for name in _ATTRIBUTES)
    return lists or _moves_back(text)


def split_positioned_texts(root: etree._Element) -> int:
    """Rewrite every text with per-character positions as one text element per chunk. Returns texts rewritten."""
    rewritten = 0
    for text in list(root.iter(tag("text"))):
        parent = text.getparent()
        if parent is None or not _wanted(text):
            continue
        glyphs = _glyphs(text)
        if not glyphs:
            continue
        chunks = _chunks(text, glyphs)
        if len(chunks) == 1 and not any(len((node.get(name) or "").replace(",", " ").split()) > 1 for node in text.iter()
                                         if isinstance(node.tag, str) for name in _ATTRIBUTES):
            continue  # a dx that does not reach back over a character: the ordinary inline path
        position = parent.index(text)
        elements = [_write(text, chunk) for chunk in chunks]
        elements[-1].tail = text.tail
        parent.remove(text)
        for offset, element in enumerate(elements):
            parent.insert(position + offset, element)
        rewritten += 1
    logging.getLogger(__name__).debug("positioned texts rewritten: %d", rewritten)
    return rewritten

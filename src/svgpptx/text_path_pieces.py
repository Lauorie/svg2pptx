"""Text on a curved path: straight pieces that follow the curve.

On a curve a browser gives every glyph its own position and rotation. An editable DrawingML text has one straight
baseline, so the text is cut into the longest pieces whose baseline (the chord of the path under the piece) stays
within ``TOLERANCE`` em of the curve; every piece is an ordinary rotated text that starts where its first character
starts on the path. A gentle curve gives few pieces, a tight one more; the characters, their order and their styling
are those of the source. Where a character lies along the path is computed from tabulated advances
(``text_metrics``), as a browser does from the font's.
"""
from __future__ import annotations

import math
from typing import List, Optional, Tuple

from lxml import etree

from .geometry import XLINK_HREF, tag
from .lengths import fmt_number, font_size_px, parse_length, to_user_units
from .text_fonts import inherited
from .text_metrics import advance
from .text_path import Point, is_straight, path_length, path_points, point_at, single_text_path
from .text_spacing import letter_spacing

TOLERANCE = 0.08   # em a piece's baseline may leave the curve
MAX_PIECES = 400   # per text: more than any label needs; a longer text keeps longer pieces
_OWN = ("startOffset", "href", XLINK_HREF, "path", "method", "spacing", "side", "id", "x", "y", "dx", "dy", "rotate")
Glyph = Tuple[str, etree._Element, float]  # character, the element that styles it, its advance


def _glyphs(text_path: etree._Element) -> List[Glyph]:
    """The characters on the path in order, white space collapsed as a browser collapses it."""
    found: List[Tuple[str, etree._Element]] = []

    def walk(node: etree._Element) -> None:
        found.extend((character, node) for character in node.text or "")
        for child in node:
            if isinstance(child.tag, str) and child.tag == tag("tspan"):
                walk(child)
            found.extend((character, node) for character in child.tail or "")

    walk(text_path)
    kept: List[Glyph] = []
    for raw, node in found:
        character = " " if raw in "\t\r\n" else raw
        if character == " " and (not kept or kept[-1][0] == " "):
            continue
        kept.append((character, node, advance(character, node) + letter_spacing(node)))
    while kept and kept[-1][0] == " ":
        kept.pop()
    return kept


def _deviation(points: List[Point], start: float, end: float) -> float:
    """How far the path leaves the chord between two distances along it."""
    (x0, y0), _ = point_at(points, start)
    (x1, y1), _ = point_at(points, end)
    chord = math.hypot(x1 - x0, y1 - y0)
    worst = 0.0
    for step in (0.25, 0.5, 0.75):
        (x, y), _ = point_at(points, start + (end - start) * step)
        worst = max(worst, abs((x - x0) * (y1 - y0) - (y - y0) * (x1 - x0)) / chord if chord else math.hypot(x - x0, y - y0))
    return worst


def _cut(points: List[Point], glyphs: List[Glyph], origin: float, limit: float) -> List[Tuple[float, float, List[Glyph]]]:
    """Pieces as (distance of the start, distance of the end, glyphs)."""
    pieces: List[Tuple[float, float, List[Glyph]]] = []
    current: List[Glyph] = []
    start = position = origin
    for glyph in glyphs:
        if not current and glyph[0] == " ":
            position += glyph[2]   # a piece starts at a visible character
            continue
        if current and _deviation(points, start, position + glyph[2]) > limit:
            pieces.append((start, position, current))
            current, start = [], position
            if glyph[0] == " ":
                position += glyph[2]
                continue
        if not current:
            start = position
        current.append(glyph)
        position += glyph[2]
    if current:
        pieces.append((start, position, current))
    return pieces


def _piece(text: etree._Element, text_path: etree._Element, points: List[Point], piece: Tuple[float, float, List[Glyph]]) -> etree._Element:
    start, end, glyphs = piece
    (x, y), _ = point_at(points, start)
    (x1, y1), _ = point_at(points, end)
    angle = math.degrees(math.atan2(y1 - y, x1 - x))
    copy = etree.Element(text.tag, {key: value for key, value in text.attrib.items() if key not in _OWN})
    for key, value in text_path.attrib.items():
        if key not in _OWN:
            copy.set(key, value)
    copy.set("x", fmt_number(round(x, 4)))
    copy.set("y", fmt_number(round(y, 4)))
    copy.set("text-anchor", "start")
    turn = f"rotate({fmt_number(round(angle, 4))} {fmt_number(round(x, 4))} {fmt_number(round(y, 4))})"
    copy.set("transform", f"{text.get('transform')} {turn}" if text.get("transform") else turn)
    last: Optional[etree._Element] = None
    owner: Optional[etree._Element] = None
    for character, node, _ in glyphs:
        if node is not owner:
            owner = node
            last = None
            if node is not text_path:
                last = etree.SubElement(copy, tag("tspan"))
                for holder in reversed([node, *[a for a in node.iterancestors() if a is not text_path and text_path in a.iterancestors()]]):
                    last.attrib.update({key: value for key, value in holder.attrib.items() if key not in _OWN})
        if last is None and len(copy):
            copy[-1].tail = (copy[-1].tail or "") + character
        elif last is None:
            copy.text = (copy.text or "") + character
        else:
            last.text = (last.text or "") + character
    return copy


def bend_text_paths(root: etree._Element) -> int:
    """Replace every text that is one ``textPath`` on a curved path by straight pieces along the curve. Returns texts replaced."""
    replaced = 0
    for text in list(root.iter(tag("text"))):
        text_path = single_text_path(text)
        points = path_points(text_path, root) if text_path is not None else None
        parent = text.getparent()
        if text_path is None or points is None or parent is None or is_straight(points):
            continue
        glyphs = _glyphs(text_path)
        size = font_size_px(text_path)
        if not glyphs or size <= 0:
            continue
        total = path_length(points)
        offset = parse_length(text_path.get("startOffset") or "0")
        if offset is None:
            distance = 0.0
        else:
            distance = total * offset[0] / 100.0 if offset[1] == "%" else (to_user_units(text_path, text_path.get("startOffset")) or 0.0)
        width = sum(glyph[2] for glyph in glyphs) - letter_spacing(glyphs[-1][1])
        anchor = (inherited(text_path, "text-anchor") or "start").strip().lower()
        origin = distance - {"middle": width / 2.0, "end": width}.get(anchor, 0.0)
        limit = TOLERANCE * size
        pieces = _cut(points, glyphs, origin, limit)
        while len(pieces) > MAX_PIECES:
            limit *= 2
            pieces = _cut(points, glyphs, origin, limit)
        position = parent.index(text)
        for number, piece in enumerate(pieces):
            new = _piece(text, text_path, points, piece)
            parent.insert(position + 1 + number, new)
        if pieces:
            parent[position + len(pieces)].tail = text.tail
        parent.remove(text)
        replaced += 1
    return replaced

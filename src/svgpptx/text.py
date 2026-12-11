"""Rewrite SVG text into the form svg2ooxml converts correctly.

* svg2ooxml misplaces a ``<text>`` whose lines are stacked with
  ``<tspan x=... dy=...>``; such a text is split into one ``<text>`` per line.
* svg2ooxml puts a rotated text at the right anchor point but drops the rotation.
  It does copy an element's ``<title>`` into the ``descr`` of the shape it makes
  (and, for a text, also into the text as a run of its own), so the rotation and
  the anchor are written into a ``<title>`` here; after conversion the text box is
  rotated and the stray run removed (see ``slide_fixes.apply_text_rotations``).
* svg2ooxml breaks a text with a ``dy``-shifted inline tspan (a sub- or
  superscript) into separate left-aligned boxes, losing the text's alignment,
  and ignores ``baseline-shift``. An inline tspan without ``dy`` stays a run of
  the one text box, so the shift is removed and the run's characters are
  prefixed with a private-use mark that becomes a native sub/superscript after
  conversion (see ``text_fixes.apply_script_runs``).
"""
from __future__ import annotations

import re
from copy import deepcopy
from typing import Dict, List, Optional, Tuple

from lxml import etree

from .geometry import (Matrix, ancestors_matrix, apply, element_matrix, format_matrix, invert, length,
                          linear_scale, multiply, rotation_degrees, tag, view_box)

EM_LENGTH = re.compile(r"^\s*(-?[0-9]*\.?[0-9]+)\s*em\s*$")
ROTATION_TAG = "s2p-rot"
SUBSCRIPT_MARK, SUPERSCRIPT_MARK = "\ue000", "\ue001"  # private-use characters, never in real text
MIN_ROTATION_DEGREES = 0.5


def _line_offset(value: Optional[str], font_size: Optional[float]) -> Optional[float]:
    """A ``dy`` in user units; ``em`` needs the font size of the text."""
    if value is None:
        return 0.0
    match = EM_LENGTH.match(value)
    if match:
        return float(match.group(1)) * font_size if font_size else None
    return length(value)


Line = Tuple[float, float, Optional[str], Dict[str, str], List[etree._Element]]


def _stacked_lines(text: etree._Element) -> Optional[List[Line]]:
    """The lines of a text that is nothing but stacked lines: (x, y, characters, own styling, inline tspans) each.

    A line is the text's leading characters (at the text's own x, y) or a tspan with
    its own ``x``; anything else (an inline tspan, characters after a tspan) means
    the text is not a plain stack and None is returned.
    """
    children = list(text)
    if not children or text.get("rotate"):
        return None
    y = length(text.get("y"), 0.0)
    font_size = length(text.get("font-size"))
    lines: List[Line] = []
    if (text.text or "").strip():
        x = length(text.get("x"), 0.0)
        if x is None or y is None:
            return None
        lines.append((x, y, text.text.strip(), {}, []))
    for child in children:
        if child.tag != tag("tspan") or (child.tail or "").strip() or child.get("dx") or child.get("rotate"):
            return None
        if any(inner.tag != tag("tspan") or inner.get("x") or inner.get("y") for inner in child.iterdescendants()):
            return None  # a line may hold inline tspans, nothing that starts another line
        x = length(child.get("x"))
        if x is None or y is None:
            return None  # without its own x a tspan continues the previous line
        if child.get("y") is not None:
            y = length(child.get("y"))
        offset = _line_offset(child.get("dy"), font_size)
        if y is None or offset is None:
            return None
        y += offset
        styling = {key: value for key, value in child.attrib.items() if key not in ("x", "y", "dy", "id")}
        lines.append((x, y, child.text, styling, list(child)))
    return lines if len(lines) >= 2 else None


def split_stacked_texts(root: etree._Element) -> int:
    """Turn every text made of stacked lines into one text element per line. Returns texts split."""
    split = 0
    for text in list(root.iter(tag("text"))):
        lines, parent = _stacked_lines(text), text.getparent()
        if lines is None or parent is None:
            continue
        position = parent.index(text)
        for offset, (x, y, characters, styling, inline) in enumerate(lines):
            line = etree.Element(tag("text"))
            for key, value in text.attrib.items():
                if key != "id":
                    line.set(key, value)
            for key, value in styling.items():
                line.set(key, value)  # a tspan's own styling wins over the text's
            line.set("x", f"{x:g}")
            line.set("y", f"{y:g}")
            line.text = characters
            line.extend(deepcopy(inner) for inner in inline)
            line.tail = text.tail if offset == len(lines) - 1 else None
            parent.insert(position + 1 + offset, line)
        parent.remove(text)
        split += 1
    return split


def _unrotate(text: etree._Element, matrix: Matrix, anchor: Tuple[float, float], x: float, y: float) -> None:
    """Replace a text's rotation by an upright placement at the same anchor and scale.

    svg2ooxml merges the runs of a text that carries a rotation itself (losing
    sub/superscripts and per-run styling) but not of one inside a transformed
    group, so the upright placement goes on a group wrapped around the text.
    """
    parent, outer = text.getparent(), invert(ancestors_matrix(text))
    if parent is None or outer is None:
        return
    scale = linear_scale(matrix)
    upright: Matrix = (scale, 0.0, 0.0, scale, anchor[0] - scale * x, anchor[1] - scale * y)
    group = etree.Element(tag("g"))
    group.set("transform", format_matrix(multiply(outer, upright)))
    group.tail, text.tail = text.tail, None
    parent.replace(text, group)
    group.append(text)
    text.attrib.pop("transform", None)


def tag_rotated_texts(root: etree._Element) -> int:
    """Record the rotation of every rotated text in a ``<title>`` child. Returns texts tagged.

    The title reads ``s2p-rot:<clockwise degrees>:<anchor x>:<anchor y>``, the anchor
    being the text's (x, y) in document space as fractions of the viewBox.
    """
    frame = view_box(root)
    if frame is None:
        return 0
    tagged = 0
    for text in list(root.iter(tag("text"))):
        matrix = element_matrix(text)
        angle = rotation_degrees(matrix)
        x, y = length(text.get("x"), 0.0), length(text.get("y"), 0.0)
        if abs(angle) < MIN_ROTATION_DEGREES or x is None or y is None or text.find(tag("title")) is not None:
            continue
        anchor = apply(matrix, x, y)
        _unrotate(text, matrix, anchor, x, y)
        title = etree.Element(tag("title"))
        title.text = f"{ROTATION_TAG}:{angle:.3f}:{(anchor[0] - frame[0]) / frame[2]:.6f}:{(anchor[1] - frame[1]) / frame[3]:.6f}"
        title.tail = text.text  # keep the text's leading characters after the title
        text.text = None
        text.insert(0, title)
        tagged += 1
    return tagged


def _baseline_shift(value: Optional[str], font_size: Optional[float]) -> float:
    """Downward shift asked for by a ``baseline-shift`` attribute (its sign is all that is used)."""
    value = (value or "").strip()
    if value == "sub":
        return 1.0
    if value == "super":
        return -1.0
    number = length(value.rstrip("%")) if value else None
    return -number if number else 0.0  # a positive baseline-shift raises the text


def mark_script_runs(root: etree._Element) -> int:
    """Replace the vertical shift of inline tspans by sub/superscript marks. Returns tspans marked.

    Only texts whose tspans are all inline (no ``x``/``y``) are touched; ``dy`` adds
    up along the text as in SVG, so a later tspan that shifts back is plain again.
    """
    marked = 0
    for text in root.iter(tag("text")):
        children = list(text)
        if not children or any(child.tag != tag("tspan") or child.get("x") or child.get("y") or len(child) for child in children):
            continue
        font_size = length(text.get("font-size"))
        offsets = [_line_offset(child.get("dy"), font_size or length(child.get("font-size"))) for child in children]
        if any(offset is None for offset in offsets):
            continue
        shift = 0.0
        for child, offset in zip(children, offsets):
            shift += offset
            own = shift + _baseline_shift(child.get("baseline-shift"), font_size)
            child.attrib.pop("dy", None)
            child.attrib.pop("baseline-shift", None)
            if abs(own) > 1e-6 and (child.text or "").strip():
                child.text = (SUBSCRIPT_MARK if own > 0 else SUPERSCRIPT_MARK) + child.text
                marked += 1
    return marked


def normalise_whitespace(root: etree._Element) -> int:
    """Collapse the white space of every text the way SVG renders it. Returns texts changed.

    Runs of spaces and line breaks become one space, and none is kept at the very
    start or end of a text. svg2ooxml drops the space after an inline tspan when
    the text's source is indented over several lines ("Reasoning:" + " Let me"
    becomes "Reasoning:Let me"); on already-collapsed text it keeps it.
    """
    changed = 0
    for text in root.iter(tag("text")):
        if text.get("{http://www.w3.org/XML/1998/namespace}space") == "preserve":
            continue
        slots = [(text, "text")]
        for node in text.iterdescendants():
            if node.tag in (tag("title"), tag("desc")):
                slots.append((node, "tail"))
                continue
            slots.extend(((node, "text"), (node, "tail")))
        after_space, last, touched = True, None, False
        for node, slot in slots:
            original = getattr(node, slot)
            if not original:
                continue
            value = re.sub(r"[ \t\r\n]+", " ", original)
            if after_space:
                value = value.lstrip(" ")
            if value:
                after_space, last = value.endswith(" "), (node, slot)
            if value != original:
                setattr(node, slot, value or None)
                touched = True
        if last is not None and getattr(*last).endswith(" "):
            setattr(*last, getattr(*last).rstrip(" ") or None)
            touched = True
        changed += touched
    return changed

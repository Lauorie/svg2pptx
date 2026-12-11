"""Styling of SVG texts that svg2ooxml misreads, resolved to what it understands before conversion.

Everything is rewritten as Chromium computes it (``tests/features/chromium_text_probes.py``):

* ``display: none`` texts and tspans are removed; a text of which nothing is visible is removed too, a hidden tspan
  inside a visible text keeps its room (``HIDDEN``, written as an unfilled run);
* ``font-size`` is written in px on every text (16 px when nothing sets it) and on every tspan that sets one:
  keywords, ``em``, ``%``, ``larger`` / ``smaller`` and absolute units; invalid values inherit;
* ``font-style: oblique <angle>`` is italic;
* ``fill`` / ``stroke``: ``currentColor`` is the inherited ``color``; a colour with an alpha channel becomes the
  opaque colour and an opacity; ``transparent`` is ``none``;
* ``text-transform`` (CSS only) rewrites the characters; ``font-variant: all-small-caps`` lower-cases them so that
  DrawingML's small capitals show every letter small;
* decorations are painted on everything inside the element that declares them, also inside a group: the lines that
  apply to each element are written as ``DECORATION`` for the run plans.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import tinycss2.color4
from lxml import etree

from .css_font import DECORATION_COLOUR, DECORATION_STYLE, TEXT_TRANSFORM
from .geometry import tag
from .lengths import fmt_number, font_size_px
from .text_fonts import inherited
from .text_tree import slots, texts

logger = logging.getLogger(__name__)
HIDDEN = "data-s2p-hidden"          # "1": the characters are laid out but not painted; "0": painted inside a hidden parent
CAPS = "data-s2p-caps"                # "small": drawn in small capitals; "none": not, inside a text that is
DECORATION = "data-s2p-decoration"  # the lines painted on an element: "underline", "line-through", both, or "none"
_LINES = ("underline", "line-through", "overline")
_LINE_STYLES = ("solid", "double", "dotted", "dashed", "wavy")
_SMALL_CAPS = ("small-caps", "all-small-caps", "petite-caps", "all-petite-caps")
_INLINE = ("tspan", "a", "textPath", "tref", "altGlyph")


@dataclass(frozen=True)
class StyleStats:
    """What ``normalise_text_styles`` changed."""

    removed: int = 0     # texts and tspans that are not displayed
    rewritten: int = 0   # attributes written in the form the converter reads
    transformed: int = 0  # stretches of characters whose case was changed


def _displayed(node: etree._Element) -> bool:
    return (node.get("display") or "").strip().lower() != "none"


def _visible(node: etree._Element) -> bool:
    return (inherited(node, "visibility") or "visible").strip().lower() not in ("hidden", "collapse")


def _drop(node: etree._Element) -> None:
    """Remove an element, keeping the characters after it."""
    parent = node.getparent()
    if parent is None:
        return
    previous = node.getprevious()
    if node.tail:
        if previous is not None:
            previous.tail = (previous.tail or "") + node.tail
        else:
            parent.text = (parent.text or "") + node.tail
    parent.remove(node)


def _colour(value: str) -> Optional[Tuple[int, int, int, float]]:
    """An sRGB colour as 0-255 channels and alpha; None for ``currentColor``, other colour spaces and anything unreadable."""
    parsed = tinycss2.color4.parse_color(value)
    if parsed is None or parsed == "currentcolor" or parsed.space not in ("srgb", "hsl", "hwb"):
        return None
    red, green, blue = (round(max(0.0, min(1.0, channel)) * 255) for channel in parsed.to("srgb").coordinates)
    return red, green, blue, 1.0 if parsed.alpha is None else float(parsed.alpha)


def _is_current(value: Optional[str]) -> bool:
    return (value or "").strip().lower() == "currentcolor"


def _paint(node: etree._Element, name: str, is_text: bool) -> int:
    """Write ``fill`` or ``stroke`` of one element without ``currentColor`` and without an alpha channel.

    ``currentColor`` is inherited as the keyword: an element that sets ``color`` under a ``currentColor`` paint is
    painted in its own colour.
    """
    value = (node.get(name) or "").strip()
    if not value and (is_text or node.get("color") is not None) and _is_current(inherited(node, name)):
        value = "currentColor"
    if not value or value.lower() in ("none", "inherit") or value.lower().startswith("url("):
        return 0
    if value.lower() == "transparent":
        node.set(name, "none")
        return 1
    colour = _colour(inherited(node, "color") or "black") or (0, 0, 0, 1.0) if _is_current(value) else _colour(value)
    if colour is None or (colour[3] >= 1.0 and not _is_current(value)):
        return 0  # an opaque colour (or nothing this module can read): as written
    red, green, blue, alpha = colour
    node.set(name, f"#{red:02x}{green:02x}{blue:02x}")
    if alpha < 1.0:
        try:
            own = float(node.get(f"{name}-opacity") or 1.0)
        except ValueError:
            own = 1.0
        node.set(f"{name}-opacity", fmt_number(max(0.0, min(1.0, own)) * alpha))
    return 1


def _capitalised(characters: str, starts_word: bool) -> Tuple[str, bool]:
    """``text-transform: capitalize``: the first letter of every word; returns the state for the next stretch."""
    out: List[str] = []
    for character in characters:
        if character.isalnum() or character in "_'’":
            out.append(character.upper() if starts_word and character.isalpha() else character)
            starts_word = False
        else:
            out.append(character)
            starts_word = True
    return "".join(out), starts_word


def _transform_characters(text: etree._Element) -> int:
    """Apply ``text-transform`` and the lower-casing of ``all-small-caps`` to the characters of a text."""
    changed, starts_word = 0, True
    for slot in slots(text):
        characters = slot.characters
        if not characters:
            continue
        mode = (inherited(slot.styled, TEXT_TRANSFORM) or "none").lower()
        written = characters
        if mode == "uppercase":
            written = characters.upper()
        elif mode == "lowercase":
            written = characters.lower()
        if mode == "capitalize":
            written, starts_word = _capitalised(characters, starts_word)
        else:
            starts_word = not (characters[-1].isalnum() or characters[-1] in "_'’")
        if any(value in ("all-small-caps", "all-petite-caps") for value in (inherited(slot.styled, "font-variant") or "").lower().split()):
            written = written.lower()
        if written != characters:
            slot.write(written)
            changed += 1
    return changed


def _decoration(node: etree._Element) -> Dict[str, str]:
    """The decoration an element declares itself: its lines, and the style and colour of the line when given."""
    tokens = (node.get("text-decoration") or "").replace(",", " ").split()
    lines = [token.lower() for token in tokens if token.lower() in _LINES]
    found: Dict[str, str] = {"lines": " ".join(lines)} if lines else {}
    if not lines:
        return found
    style = next((token.lower() for token in tokens if token.lower() in _LINE_STYLES), (node.get(DECORATION_STYLE) or "").lower())
    if style in _LINE_STYLES and style != "solid":
        found["style"] = style
    other = [token for token in tokens if token.lower() not in _LINES + _LINE_STYLES + ("none", "blink")]
    colour = _colour(" ".join(other) if other else (node.get(DECORATION_COLOUR) or ""))
    if colour is not None:
        found["colour"] = "".join(f"{channel:02X}" for channel in colour[:3])
    return found


def _decorate(text: etree._Element) -> int:
    """Write on the text and its tspans the decoration lines painted on them (declared there or further out)."""
    outer: Dict[str, str] = {}
    for ancestor in reversed(list(text.iterancestors())):
        outer = _merged(outer, _decoration(ancestor))
    written = 0
    stack: List[Tuple[etree._Element, Dict[str, str]]] = [(text, outer)]
    any_declared = bool(outer) or any(node.get("text-decoration") for node in text.iter() if isinstance(node.tag, str))
    while stack:
        node, above = stack.pop()
        painted = _merged(above, _decoration(node))
        node.attrib.pop("text-decoration", None)
        for name in (DECORATION_STYLE, DECORATION_COLOUR):
            node.attrib.pop(name, None)
        if any_declared:
            node.set(DECORATION, ";".join(f"{key}={value}" for key, value in sorted(painted.items())) or "none")
            written += 1
        stack.extend((child, painted) for child in node if isinstance(child.tag, str))
    return written


def _merged(above: Dict[str, str], own: Dict[str, str]) -> Dict[str, str]:
    if not own:
        return above
    lines = sorted(set(above.get("lines", "").split()) | set(own["lines"].split()))
    return {**above, **own, "lines": " ".join(lines)}


def _normalise(text: etree._Element) -> int:
    """Rewrite the properties of one displayed text and its inline elements. Returns attributes written."""
    written = 0
    for node in text.iter():
        if not isinstance(node.tag, str):
            continue
        if node is text or node.get("font-size") is not None:
            size = fmt_number(round(font_size_px(node), 4))
            written += node.get("font-size") != size
            node.set("font-size", size)
        style = (node.get("font-style") or "").strip().lower()
        if style.startswith("oblique") and style != "oblique":
            angle = style[len("oblique"):].strip()
            node.set("font-style", "normal" if angle.lstrip("-+").startswith("0") and not angle.strip("-+0.degra ") else "italic")
            written += 1
        if node is text or node.get("font-variant") is not None:
            # svg2ooxml spaces out a text with font-variant: the capitals travel in the run plans instead
            small = any(value in _SMALL_CAPS for value in (inherited(node, "font-variant") or "").strip().lower().split())
            if node.get("font-variant") is not None or small:
                node.set(CAPS, "small" if small else "none")
                node.set("font-variant", "normal")
                written += 1
        written += _paint(node, "fill", node is text) + _paint(node, "stroke", node is text)
        if node.get("visibility") is not None or node is text:
            hidden = not _visible(node)
            if hidden or node is not text:
                node.set(HIDDEN, "1" if hidden else "0")
    return written


def normalise_text_styles(root: etree._Element) -> StyleStats:
    """Resolve the styling of every text to the form the converter reads (see the module description)."""
    removed = rewritten = transformed = 0
    inline = {tag(name) for name in _INLINE}
    for text in list(texts(root)):
        if not _displayed(text) or any(not _displayed(ancestor) for ancestor in text.iterancestors()):
            _drop(text)
            removed += 1
            continue
        for node in [node for node in text.iter() if node is not text and isinstance(node.tag, str)]:
            gone = not _displayed(node) or (node.tag in inline and node.get("font-size") is not None and font_size_px(node) <= 0)
            if gone and node.getparent() is not None:
                _drop(node)
                removed += 1
        if font_size_px(text) <= 0 or not any(_visible(slot.styled) for slot in slots(text) if slot.characters.strip()):
            if any(slot.characters.strip() for slot in slots(text)):
                _drop(text)  # nothing of it is painted
                removed += 1
                continue
        transformed += _transform_characters(text)
        rewritten += _normalise(text) + _decorate(text)
    logger.debug("text styles: %d removed, %d attributes rewritten, %d stretches transformed", removed, rewritten, transformed)
    return StyleStats(removed, rewritten, transformed)

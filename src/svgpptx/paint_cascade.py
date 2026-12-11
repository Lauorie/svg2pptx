"""Resolve the paint of every shape as the CSS cascade says and write it on the shape itself.

svg2ooxml reads most stroke properties from the shape's own attributes only, and mixes inherited and own values
badly: ``<g stroke="#333"><path stroke-width="2"/></g>`` loses its stroke, a child's ``stroke-linecap`` is ignored
when the stroke comes from a group, a child with its own stroke colour loses the group's width, ``currentColor``
is resolved where the keyword is written instead of where it is used, the opacity of a group around another
group is dropped, and a ``paint-order`` or a marker set on a group does not reach the shapes. Colours with an
alpha channel, ``transparent`` and the CSS Color 4 functions are misread (``paint_values``).

Here the inherited properties are computed top-down - through ``<use>`` too, a target drawn in differently styled
places being copied (``render_walk``) - and every basic shape gets its computed fill, stroke and stroke style as
plain attributes: colours as ``#rrggbb`` with the alpha multiplied into ``fill-opacity`` / ``stroke-opacity``,
lengths in user units, a missing paint server replaced by its fallback, a stroke of zero width removed.
``opacity`` is not inherited; it is multiplied down onto the shapes, texts and images (each child gets the
group's alpha, which is how the converter draws a flat group already; where children overlap this differs from
compositing the group as one picture). Texts keep their own attributes (``text_style`` resolves their paint); they
only get the opacity of their ancestors, and a ``stroke-width`` with no stroke to apply to is taken off.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Dict, Hashable, List, Optional, Tuple

from lxml import etree

from .cost import ITEM_SPLIT, href_target, index_ids, local
from .geometry import tag
from .lengths import fmt_number, to_user_units
from .nesting import INHERITED as INHERITED_PROPERTIES
from .paint_values import (
    BLACK,
    NONE,
    Paint,
    parse_colour,
    parse_keyword,
    parse_marker,
    parse_miter_limit,
    parse_opacity,
    parse_paint,
    parse_paint_order,
)
from .paint_write import write_shape
from .render_walk import Walker

logger = logging.getLogger(__name__)
SHAPES = frozenset("rect circle ellipse line polyline polygon path".split())
CONTAINERS = frozenset("svg g a switch symbol".split())
MAX_COPIED = 50_000  # elements copied for use targets drawn in several styles
Style = Dict[str, Any]
Context = Tuple[Style, float, bool]  # computed inherited properties, opacity of the ancestors, inside a marker
Reader = Callable[[etree._Element, Optional[str]], Any]  # None = invalid

DEFAULTS: Style = {
    "fill": Paint("colour", BLACK), "stroke": NONE, "color": BLACK, "fill-opacity": 1.0, "stroke-opacity": 1.0,
    "fill-rule": "nonzero", "stroke-width": 1.0, "stroke-dasharray": (), "stroke-dashoffset": 0.0,
    "stroke-linecap": "butt", "stroke-linejoin": "miter", "stroke-miterlimit": 4.0, "paint-order": "normal",
    "marker-start": "none", "marker-mid": "none", "marker-end": "none",
}
NAMES = tuple(DEFAULTS)


@dataclass(frozen=True)
class CascadeStats:
    """What ``resolve_paint`` did."""

    shapes_painted: int = 0     # shapes given their computed paint as attributes
    markers_inherited: int = 0  # marker properties written on shapes that inherit them
    targets_copied: int = 0     # use targets copied because they are drawn in differently styled places
    keywords_dropped: int = 0   # ``inherit`` keywords of inherited properties removed (the attribute's absence says the same)
    attributes_moved: int = 0   # opacities carried down, group paint taken off, unused text stroke widths removed

    @property
    def changed(self) -> bool:
        """Whether the document was touched."""
        return bool(self.shapes_painted or self.targets_copied or self.keywords_dropped or self.attributes_moved)


def _width(node: etree._Element, value: Optional[str]) -> Optional[float]:
    number = to_user_units(node, value, "xy")
    return number if number is not None and number >= 0 else None


def _dashes(node: etree._Element, value: Optional[str]) -> Optional[Tuple[float, ...]]:
    text = (value or "").strip()
    if text.lower() == "none":
        return ()
    entries: List[float] = []
    for part in ITEM_SPLIT.split(text):
        number = to_user_units(node, part, "xy") if part else None
        if number is None or number < 0:
            return None
        entries.append(number)
    if not entries:
        return None
    return tuple(entries) if sum(entries) > 0 else ()  # all zero: a solid line, as ``none``


def _plain(read: Callable[[Optional[str]], Any]) -> Reader:
    return lambda _node, value: read(value)


READERS: Dict[str, Reader] = {
    "fill": _plain(parse_paint), "stroke": _plain(parse_paint), "color": _plain(parse_colour),
    "fill-opacity": _plain(parse_opacity), "stroke-opacity": _plain(parse_opacity),
    "fill-rule": _plain(parse_keyword(("nonzero", "evenodd"))), "stroke-width": _width, "stroke-dasharray": _dashes,
    "stroke-dashoffset": lambda node, value: to_user_units(node, value, "xy"),
    "stroke-linecap": _plain(parse_keyword(("butt", "round", "square"))),
    "stroke-linejoin": _plain(lambda value: {"miter-clip": "miter", "arcs": "miter"}.get((value or "").strip().lower(),
                                                                                       parse_keyword(("miter", "round", "bevel"))(value))),
    "stroke-miterlimit": _plain(parse_miter_limit), "paint-order": _plain(parse_paint_order),
    "marker-start": _plain(parse_marker), "marker-mid": _plain(parse_marker), "marker-end": _plain(parse_marker),
}


def computed(node: etree._Element, inherited: Style) -> Style:
    """The computed inherited paint properties of an element, given its parent's."""
    style: Optional[Style] = None
    for name in NAMES:
        raw = node.get(name)
        if raw is None:
            continue
        keyword = raw.strip().lower()
        if keyword in ("inherit", "unset", "revert"):
            continue
        value = DEFAULTS[name] if keyword == "initial" else READERS[name](node, raw)
        if value is None or (name == "color" and keyword == "currentcolor"):
            continue  # invalid: as if not set
        if style is None:
            style = dict(inherited)
        style[name] = value
    return inherited if style is None else style


def drop_inherit_keywords(root: etree._Element) -> int:
    """Remove ``inherit`` from inherited properties: no attribute means the same and nothing downstream misreads it."""
    dropped = 0
    for node in root.iter():
        if not isinstance(node.tag, str):
            continue
        for name in [name for name, value in node.attrib.items() if name in INHERITED_PROPERTIES and value.strip().lower() == "inherit"]:
            del node.attrib[name]
            dropped += 1
    return dropped


class _Cascade:
    """The callbacks of the walk, and its counters."""

    def __init__(self, root: etree._Element) -> None:
        self.ids = index_ids(root)
        self.painted = self.markers = self.edits = 0
        self.text_holders = {holder for text in root.iter(tag("text")) for holder in text.iterancestors()}

    @staticmethod
    def key(_node: etree._Element, context: Context) -> Hashable:
        style, opacity, in_marker = context
        return tuple(style[name] for name in NAMES), round(opacity, 6), in_marker

    def enter(self, node: etree._Element, context: Context) -> Optional[Context]:
        inherited, opacity, in_marker = context
        name = local(node)
        style = computed(node, inherited)
        own = parse_opacity(node.get("opacity"))
        total = opacity * (1.0 if own is None else own)
        if name in CONTAINERS or name == "use":
            before = len(node.attrib)
            node.attrib.pop("opacity", None)  # carried down: the converter loses it on a group around a group
            holds_text = node in self.text_holders or (name == "use" and self._draws_text(node))
            if not holds_text:  # every shape below carries its own paint; when drawn through <use>, the converter
                for key in NAMES:  # lets what a group or the <use> sets win over it
                    node.attrib.pop(key, None)
            self.edits += before - len(node.attrib)
            return style, total, in_marker
        if name in SHAPES:
            self.markers += write_shape(node, style, total, in_marker, self.ids)
            self.painted += 1
        else:
            self.edits += _set_opacity(node, total)
            if name == "text":
                self.edits += _drop_unused_stroke_widths(node, inherited)
        return None

    def _draws_text(self, use: etree._Element) -> bool:
        target = href_target(use, self.ids)
        return target is not None and (local(target) == "text" or target in self.text_holders)


def _drop_unused_stroke_widths(text: etree._Element, inherited: Style) -> int:
    """Take ``stroke-width`` off the elements of a text that have no stroke, and say ``stroke="none"`` on them. Returns attributes changed.

    svg2ooxml outlines a text in its fill colour as soon as a ``stroke-width`` applies to it, stroke or not.
    """
    stack: List[Tuple[etree._Element, Style]] = [(text, inherited)]
    changed = 0
    while stack:
        node, above = stack.pop()
        style = computed(node, above)
        if style["stroke"].kind == "none" or style["stroke-width"] <= 0:
            changed += node.attrib.pop("stroke-width", None) is not None
            if (node is text and above["stroke-width"] != DEFAULTS["stroke-width"]) or node.get("stroke") not in (None, "none"):
                node.set("stroke", "none")
                changed += 1
        stack.extend((child, style) for child in node if isinstance(child.tag, str))
    return changed


def _set_opacity(node: etree._Element, total: float) -> int:
    """Write the product of an element's opacity and its ancestors' on the element. Returns 1 when that changed it."""
    before = node.get("opacity")
    if total >= 1.0 - 1e-9:
        node.attrib.pop("opacity", None)
    else:
        node.set("opacity", fmt_number(round(total, 6)))
    return int(node.get("opacity") != before)


def _marker_context(marker: etree._Element) -> Context:
    """The style marker content inherits: from the marker and its ancestors, not from the shape that uses it."""
    style = DEFAULTS
    for holder in reversed([marker, *marker.iterancestors()]):
        style = computed(holder, style)
    return style, 1.0, True


def resolve_paint(root: etree._Element) -> CascadeStats:
    """Write the computed paint on every basic shape of a parsed SVG (CSS already resolved into attributes).

    Returns:
        What was written.
    """
    dropped = drop_inherit_keywords(root)
    cascade = _Cascade(root)
    walker: Walker[Context] = Walker(root, cascade.enter, cascade.key, MAX_COPIED)
    walker.descend(root, (DEFAULTS, 1.0, False))
    walker.drain()
    for marker in list(root.iter(tag("marker"))):
        context = _marker_context(marker)
        for child in marker:
            if isinstance(child.tag, str):
                walker.descend(child, context)
        walker.drain()
    if walker.copied:
        logger.info("%d use targets copied: drawn in differently styled places", walker.copied)
    return CascadeStats(cascade.painted, cascade.markers, walker.copied, dropped, cascade.edits)

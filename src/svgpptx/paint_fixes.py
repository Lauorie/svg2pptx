"""Corrections to the paint svg2ooxml 0.8.2 writes into a slide (fills, outlines); called from ``slide_fixes``."""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Sequence

from lxml import etree

from .gradient_plans import TAGGED, PaintPlan

A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
FILLS = tuple(f"{{{A_NS}}}{name}" for name in ("noFill", "solidFill", "gradFill", "blipFill", "pattFill", "grpFill"))
NO_FILL = f"{{{A_NS}}}noFill"
PROBE_MITER_LIMIT = 5  # the miter limit of the line in ``slide_fixes.PROBE_SVG``
MITER_SCALE = 100      # svg2ooxml writes limit x 1000 where ST_PositivePercentage wants limit x 100 % x 1000
INTERNAL_TAG = re.compile(r"s2p-[A-Za-z]+(?::[^\s:]*)*")  # the tags ``prepare_svg`` writes into titles: s2p-mk:3, s2p-pt:0, s2p-rot:30:10:20
WRITTEN_TAG = re.compile(r"s2p-(?:mk|pt|rot)(?::[-+0-9.eE]*)+")  # exactly what is written; used on characters, which are the user's
TAG_PREFIX = b"s2p-"


def strip_internal_tags(root: etree._Element) -> int:
    """Take every internal tag out of a slide: out of every attribute (descriptions, names, titles) and out of the characters.

    The fixes remove the tags they use from the shapes they handle; this sweep is what guarantees that none is left
    on anything else (a picture the converter wrote for a tagged shape, a line whose markers were left alone, the
    characters of a text svg2ooxml built from a ``<text>`` nested in another one, title included).
    An attribute left empty is removed, except ``name``, which the schema requires. Returns the values changed.
    """
    changed = 0
    for node in root.iter():
        if node.text and "s2p-" in node.text and WRITTEN_TAG.search(node.text):
            node.text = WRITTEN_TAG.sub("", node.text)
            changed += 1
        for name, value in list(node.attrib.items()):
            if "s2p-" not in value:
                continue
            rest = " ".join(INTERNAL_TAG.sub(" ", value).split())
            if rest or name == "name":
                node.set(name, rest)
            else:
                del node.attrib[name]
            changed += 1
    return changed


def scale_miter_limits(root: etree._Element) -> int:
    """Rewrite every ``a:miter lim`` from the converter's unit into thousandths of a per cent. Returns values rewritten."""
    fixed = 0
    for miter in root.iter(f"{{{A_NS}}}miter"):
        if miter.get("lim") is not None:
            miter.set("lim", str(int(miter.get("lim")) * MITER_SCALE))
            fixed += 1
    return fixed


def tagged_shapes(root: etree._Element) -> Dict[int, List[etree._Element]]:
    """The shapes ``gradient_plans`` tagged, in document order by the index of their plan; the tag is taken out of the description."""
    found: Dict[int, List[etree._Element]] = {}
    for shape in root.iter(f"{{{P_NS}}}sp"):
        name = shape.find(f"{{{P_NS}}}nvSpPr/{{{P_NS}}}cNvPr")
        match = TAGGED.search(name.get("descr") or "") if name is not None else None
        if match is None:
            continue
        found.setdefault(int(match.group(1)), []).append(shape)
        rest = TAGGED.sub("", name.get("descr") or "").strip()
        if rest:
            name.set("descr", rest)
        else:
            del name.attrib["descr"]
    return found


def _fill_of(holder: Optional[etree._Element]) -> Optional[etree._Element]:
    """The fill element directly inside shape properties or ``a:ln``."""
    return next((child for child in holder if child.tag in FILLS), None) if holder is not None else None


def _slot(holders: Sequence[Optional[etree._Element]]) -> Optional[etree._Element]:
    """The fill to replace: the first that paints something, else the first ``a:noFill`` (the converter gave up on the paint)."""
    fills = [fill for holder in holders if (fill := _fill_of(holder)) is not None]
    return next((fill for fill in fills if fill.tag != NO_FILL), fills[0] if fills else None)


def _swap(old: etree._Element, xml: str) -> None:
    parent = old.getparent()
    if parent is not None:
        parent.replace(old, etree.fromstring(f'<w xmlns:a="{A_NS}">{xml}</w>')[0])


def apply_paint_plans(tagged: Dict[int, List[etree._Element]], plans: Sequence[PaintPlan]) -> int:
    """Give the tagged shapes the fills planned for them. Returns fills replaced.

    The converter writes one shape per SVG shape, or two for ``paint-order: stroke`` (outline below, fill above), and
    then the marker outlines of a line, all with the same tag: the fill goes to the first of the first two shapes
    that has a fill, the outline's to the first that has an outline. Whatever paint the converter wrote there is
    replaced (it writes a theme colour for a gradient whose ``href`` chain it cannot follow, and no fill at all for a
    user-space gradient on a transformed rectangle).
    """
    replaced = 0
    for index, shapes in tagged.items():
        if index >= len(plans):
            continue
        plan = plans[index]
        properties = [shape.find(f"{{{P_NS}}}spPr") for shape in shapes[:2] if shape.getparent() is not None]
        lines = [holder.find(f"{{{A_NS}}}ln") for holder in properties if holder is not None]
        for xml, slot in ((plan.fill, _slot(properties)), (plan.stroke, _slot(lines))):
            if xml is not None and slot is not None:
                _swap(slot, xml)
                replaced += 1
    return replaced

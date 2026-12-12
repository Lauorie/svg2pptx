"""Write a ``<use>`` out as the group it stands for, where the converter cannot be left to instantiate it.

svg2ooxml expands a ``<use>`` itself, but a shape drawn that way loses its markers, keeps no ``<title>`` (which
``gradient_plans`` and ``markers`` tag shapes with), and has its dashes laid out without the transform of the use.
A ``<use x y transform>`` is by definition a group with ``transform`` followed by ``translate(x, y)`` around a copy
of its target; that group is written here for every use whose target holds a shape that needs it (a gradient paint,
a marker, a dash pattern). A ``<symbol>`` or ``<svg>`` target that sets up a viewport of its own stays a ``<use>``,
and so does a use whose copy would hold more embedded bitmaps than ``copy_allowance`` allows: the bitmap pass
writes that one out once the pictures are processed.
"""
from __future__ import annotations

import copy
import logging
from typing import Dict, List, Optional, Set

from lxml import etree

from .copy_allowance import BitmapAllowance
from .cost import href_target, index_ids, local
from .geometry import XLINK_HREF, tag
from .lengths import fmt_number, to_user_units

logger = logging.getLogger(__name__)
SHAPES = frozenset("rect circle ellipse line polyline polygon path".split())
MARKERS = ("marker-start", "marker-mid", "marker-end")
VIEWPORT = ("viewBox", "x", "y", "width", "height")
NOT_COPIED = ("href", XLINK_HREF, "x", "y", "width", "height")
MAX_ROUNDS = 8          # a use may point at a group whose own uses need writing out
MAX_ELEMENTS = 50_000   # elements copied per document; beyond that the uses are left to the converter


def needs_own_copy(shape: etree._Element) -> bool:
    """Whether a shape is painted in a way that only comes out right on an element of the document tree."""
    if local(shape) not in SHAPES:
        return False
    if any((shape.get(slot) or "").startswith("url(") for slot in ("fill", "stroke")):
        return True
    if any((shape.get(name) or "none") != "none" for name in MARKERS):
        return True
    return (shape.get("stroke-dasharray") or "none") != "none" and (shape.get("stroke") or "none") != "none"


class _Inliner:
    def __init__(self, root: etree._Element) -> None:
        self.ids = index_ids(root)
        self._wanted: Dict[etree._Element, bool] = {}
        self.written: List[etree._Element] = []  # targets written out at least once
        self.bitmaps = BitmapAllowance()

    def wanted(self, target: etree._Element) -> bool:
        """Whether anything drawn by ``target`` needs its own copy (uses inside it followed, cycles ending)."""
        if target in self._wanted:
            return self._wanted[target]
        self._wanted[target] = False  # while it is being looked at: a cycle
        found = False
        for node in target.iter():
            if not isinstance(node.tag, str):
                continue
            if needs_own_copy(node):
                found = True
            elif local(node) == "use":
                inner = href_target(node, self.ids)
                found = inner is not None and self.wanted(inner)
            if found:
                break
        self._wanted[target] = found
        return found

    def group_for(self, use: etree._Element) -> Optional[etree._Element]:
        """The group a use stands for, or None when it stays a use."""
        target = href_target(use, self.ids)
        if target is None or target is use or any(ancestor is target for ancestor in use.iterancestors()):
            return None
        name = local(target)
        if name not in SHAPES and name not in ("g", "a", "switch", "symbol"):
            return None
        if name == "symbol" and any(target.get(key) is not None for key in VIEWPORT):
            return None
        if not self.wanted(target) or not self.bitmaps.take(target):
            return None
        group = etree.Element(tag("g"))
        for key, value in use.attrib.items():
            if key not in NOT_COPIED:
                group.set(key, value)
        self.written.append(target)
        clone = copy.deepcopy(target)
        clone.tail = None
        for node in clone.iter():
            if isinstance(node.tag, str):
                node.attrib.pop("id", None)
        if name == "symbol":
            clone.tag = tag("g")
        x, y = ((to_user_units(use, use.get(key), axis) or 0.0) if use.get(key) else 0.0 for key, axis in (("x", "x"), ("y", "y")))
        if x or y:  # last in the list: the use's own transform applies outside the offset
            group.set("transform", f"{use.get('transform') or ''} translate({fmt_number(x)},{fmt_number(y)})".strip())
        group.append(clone)
        group.tail = use.tail
        return group


def _drop_unused(root: etree._Element, targets: List[etree._Element]) -> None:
    """Take the written-out targets that nothing refers to any more out of ``<defs>`` (they would be prepared for nothing)."""
    candidates = [target for target in dict.fromkeys(targets) if any(local(a) == "defs" for a in target.iterancestors())]
    if not candidates:
        return
    while candidates:  # dropping one target may free the ones it used
        named = _referenced_ids(root)
        unused = [t for t in candidates if t.getparent() is not None
                  and not any(node.get("id") in named for node in t.iter() if isinstance(node.tag, str))]
        if not unused:
            return
        for target in unused:
            target.getparent().remove(target)
        candidates = [t for t in candidates if t not in unused]


def _referenced_ids(root: etree._Element) -> Set[str]:
    """Every id some attribute or style sheet of the document may refer to (generous: anything after a ``#``)."""
    named: Set[str] = set()
    for node in root.iter():
        if not isinstance(node.tag, str):
            continue
        if local(node) == "style":
            named.update(part.split()[0].rstrip(",{.:)\"'") for part in (node.text or "").split("#")[1:] if part.split())
        for value in node.attrib.values():
            if "#" in value:
                named.update(part.split(")")[0].strip("\"' ") for part in value.split("#")[1:])
    return named


def inline_uses(root: etree._Element) -> int:
    """Write out the uses of everything that holds gradient-painted, marked or dashed shapes. Returns uses written out."""
    inliner = _Inliner(root)
    written, budget = 0, MAX_ELEMENTS
    for _ in range(MAX_ROUNDS):
        progress = 0
        for use in list(root.iter(tag("use"))):
            parent = use.getparent()
            if parent is None or any(local(a) in ("defs", "symbol", "marker", "clipPath", "mask", "pattern") for a in use.iterancestors()):
                continue  # not drawn where it stands: written out when the use that draws it is
            group = inliner.group_for(use)
            if group is None:
                continue
            size = sum(1 for _ in group.iter())
            if size > budget:
                logger.warning("uses of gradient-painted, marked or dashed shapes left to the converter: too many copies")
                _drop_unused(root, inliner.written)
                return written
            budget -= size
            parent.replace(use, group)
            progress += 1
        written += progress
        if not progress:
            break
    if inliner.bitmaps.refused:
        logger.warning("uses of gradient-painted, marked or dashed shapes left to the bitmap pass: their copies hold too many bitmaps")
    _drop_unused(root, inliner.written)
    return written

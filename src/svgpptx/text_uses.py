"""Texts drawn through ``<use>``.

svg2ooxml instantiates a ``<use>`` itself, but for text it drops the ``x``/``y`` of the use, and a group that holds
a text comes out without the text. A ``<use x y transform>`` is by definition a group with ``transform`` followed by
``translate(x, y)`` around a copy of its target, so that group is written here for every use whose target is a text
or holds one; the converter then sees ordinary texts. Everything else stays a ``<use>``.

The copies are bounded (``Limits.max_inlined_elements``): a chain of a thousand groups that each use the one before
is a megabyte of copies from a 40 KB file. What is over the bound stays a ``<use>`` and is judged as one.
"""
from __future__ import annotations

import copy
import logging
from typing import Dict, Optional

from lxml import etree

from .geometry import XLINK_HREF, tag
from .lengths import fmt_number, to_user_units
from .limits import DEFAULT_LIMITS, Limits

logger = logging.getLogger(__name__)
MAX_ROUNDS = 8       # a use may point at a group whose own uses point at texts
MAX_COPIES = 2_000   # texts instantiated per document: beyond this the uses are left to the converter
_NOT_COPIED = ("href", XLINK_HREF, "x", "y", "width", "height", "transform", "id")
_CONTAINERS = ("g", "symbol", "a", "switch")


def _target(use: etree._Element, targets: Dict[str, etree._Element]) -> Optional[etree._Element]:
    reference = (use.get("href") or use.get(XLINK_HREF) or "").strip()
    return targets.get(reference[1:]) if reference.startswith("#") else None


def _instantiable(target: etree._Element) -> bool:
    """True for a text, or a plain container that holds one (a symbol with its own viewport is left alone)."""
    if target.tag == tag("text"):
        return True
    if target.tag not in {tag(name) for name in _CONTAINERS}:
        return False
    if target.tag == tag("symbol") and (target.get("viewBox") or target.get("x") or target.get("y")):
        return False
    return next(target.iter(tag("text")), None) is not None or next(target.iter(tag("use")), None) is not None


def _instance(use: etree._Element, target: etree._Element) -> Optional[etree._Element]:
    """The group a use stands for, or None when its offset cannot be read."""
    x = to_user_units(use, use.get("x"), "x") if use.get("x") is not None else 0.0
    y = to_user_units(use, use.get("y"), "y") if use.get("y") is not None else 0.0
    if x is None or y is None:
        return None
    group = etree.Element(tag("g"))
    for key, value in use.attrib.items():
        if key not in _NOT_COPIED:
            group.set(key, value)
    transform = ((use.get("transform") or "") + (f" translate({fmt_number(x)}, {fmt_number(y)})" if x or y else "")).strip()
    if transform:
        group.set("transform", transform)
    clone = copy.deepcopy(target)
    clone.tail = None
    if clone.tag == tag("symbol"):
        clone.tag = tag("g")
    for node in clone.iter():
        node.attrib.pop("id", None)  # the copy must not duplicate ids
    group.append(clone)
    group.tail = use.tail
    return group


def inline_text_uses(root: etree._Element, limits: Limits = DEFAULT_LIMITS) -> int:
    """Replace every ``<use>`` of a text, or of a group that holds text, by a group around a copy of the target.

    Returns:
        The number of uses replaced.
    """
    replaced = copied = 0
    for _ in range(MAX_ROUNDS):
        targets = {node.get("id"): node for node in root.iter() if isinstance(node.tag, str) and node.get("id")}
        changed = 0
        for use in list(root.iter(tag("use"))):
            target, parent = _target(use, targets), use.getparent()
            if target is None or parent is None or not _instantiable(target):
                continue
            if target is use or any(ancestor is target for ancestor in use.iterancestors()):
                continue  # a use inside its own target would never end
            if target.tag != tag("text") and next(target.iter(tag("text")), None) is None and not any(
                    (inner := _target(nested, targets)) is not None and _instantiable(inner) for nested in target.iter(tag("use"))):
                continue
            if replaced + changed >= MAX_COPIES:
                logger.warning("more than %d texts drawn through <use>: the rest is left to the converter", MAX_COPIES)
                return replaced + changed
            copied += sum(1 for _ in target.iter())
            if copied > limits.max_inlined_elements:
                logger.warning("texts drawn through <use> need more than %d copied elements: the rest is left to the converter",
                               limits.max_inlined_elements)
                return replaced + changed
            group = _instance(use, target)
            if group is None:
                continue
            parent.replace(use, group)
            changed += 1
        replaced += changed
        if not changed:
            break
    return replaced

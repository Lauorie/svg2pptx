"""Simplify the structure of SVG texts before conversion.

* ``text-anchor`` is inherited, and the SVGs often set it once on a group.
  svg2ooxml only honours it on the text itself (other inherited text properties
  are fine), so centred labels come out left-aligned at their anchor.

Flattening of nested tspans and the ``dx`` gaps are in ``text_flow``.
"""
from __future__ import annotations

from lxml import etree

from .geometry import tag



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

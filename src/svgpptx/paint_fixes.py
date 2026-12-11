"""Corrections to the paint svg2ooxml 0.8.2 writes into a slide (fills, outlines); called from ``slide_fixes``."""
from __future__ import annotations

from lxml import etree

A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
PROBE_MITER_LIMIT = 5  # the miter limit of the line in ``slide_fixes.PROBE_SVG``
MITER_SCALE = 100      # svg2ooxml writes limit x 1000 where ST_PositivePercentage wants limit x 100 % x 1000


def scale_miter_limits(root: etree._Element) -> int:
    """Rewrite every ``a:miter lim`` from the converter's unit into thousandths of a per cent. Returns values rewritten."""
    fixed = 0
    for miter in root.iter(f"{{{A_NS}}}miter"):
        if miter.get("lim") is not None:
            miter.set("lim", str(int(miter.get("lim")) * MITER_SCALE))
            fixed += 1
    return fixed

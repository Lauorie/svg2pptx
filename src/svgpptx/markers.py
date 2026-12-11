"""Tag the lines that carry arrowhead markers, so the slide fixes can find the shapes drawn for them.

``marker-start``, ``marker-mid`` and ``marker-end`` are inherited properties; ``paint_cascade`` writes the
inherited value onto every line-like shape. Here each such shape gets a ``<title>`` of its own, which svg2ooxml
carries over to the line and to the marker outlines it draws for it.
"""
from __future__ import annotations

import re
from typing import Optional

from lxml import etree

from .geometry import tag

MARKER_PROPERTIES = ("marker-start", "marker-mid", "marker-end")
LINE_SHAPES = ("line", "path", "polyline", "polygon")
MARKER_TAG = "s2p-mk"
DEFINITIONS = ("marker", "clipPath", "mask", "pattern", "symbol")


def _own_value(node: etree._Element, name: str) -> Optional[str]:
    """A property set on the element itself, by attribute or inline style."""
    match = re.search(rf"(?:^|;)\s*{name}\s*:\s*([^;]+)", node.get("style") or "")
    if match:
        return match.group(1).strip()
    return node.get(name)


def tag_marked_lines(root: etree._Element) -> int:
    """Give every line-like shape with a marker a unique ``<title>``. Returns shapes tagged.

    svg2ooxml copies the title into the description of the line it writes and of
    every marker outline it draws for that line, which is how ``slide_fixes``
    tells the outlines of a line from unrelated small shapes next to it.
    """
    hidden = {tag(name) for name in DEFINITIONS}
    tagged = 0
    for shape in root.iter(*(tag(name) for name in LINE_SHAPES)):
        if any(ancestor.tag in hidden for ancestor in shape.iterancestors()):
            continue
        if not any((_own_value(shape, name) or "none") != "none" for name in MARKER_PROPERTIES):
            continue
        for old in shape.findall(tag("title")):
            shape.remove(old)
        title = etree.Element(tag("title"))
        title.text = f"{MARKER_TAG}:{tagged}"
        shape.insert(0, title)
        tagged += 1
    return tagged

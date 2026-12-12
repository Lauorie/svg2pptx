"""Tag the lines that carry arrowhead markers, so the slide fixes can find the shapes drawn for them.

``marker-start``, ``marker-mid`` and ``marker-end`` are inherited properties; ``paint_cascade`` writes the
inherited value onto every line-like shape. Here each such shape gets a ``<title>`` of its own, which svg2ooxml
carries over to the line and to the marker outlines it draws for it. A line that ``marker_instances`` grouped
with the markers it drew is tagged too (``s2p-mk:7:a``), and so is the last shape of that group (``s2p-mk:7:e``):
``marker_groups`` names the group on the slide when it still starts and ends with the two.
"""
from __future__ import annotations

import re
from typing import Optional

from lxml import etree

from .geometry import tag

MARKER_PROPERTIES = ("marker-start", "marker-mid", "marker-end")
LINE_SHAPES = ("line", "path", "polyline", "polygon")
COPIED_SHAPES = (*LINE_SHAPES, "rect", "circle", "ellipse")
MARKER_TAG = "s2p-mk"
GROUP_MARK = "data-s2p-heads"  # set by ``marker_instances`` on a line it grouped with its marker copies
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
        grouped = shape.attrib.pop(GROUP_MARK, None)
        if grouped is None and not any((_own_value(shape, name) or "none") != "none" for name in MARKER_PROPERTIES):
            continue
        for old in shape.findall(tag("title")):
            shape.remove(old)
        title = etree.Element(tag("title"))
        title.text = f"{MARKER_TAG}:{tagged}" + (f":{grouped}" if grouped else "")
        shape.insert(0, title)
        if grouped:
            _tag_last(shape, f"{MARKER_TAG}:{tagged}:e")
        tagged += 1
    return tagged


def _tag_last(line: etree._Element, text: str) -> None:
    """Give the last shape of the group a grouped line stands in a title (the last shape of its last marker copy)."""
    group = line.getparent()
    shapes = list(group.iter(*(tag(name) for name in COPIED_SHAPES))) if group is not None else []
    if not shapes or shapes[-1] is line or shapes[-1].find(tag("title")) is not None:
        return
    title = etree.Element(tag("title"))
    title.text = text
    shapes[-1].insert(0, title)

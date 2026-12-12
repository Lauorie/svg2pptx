"""On the slide: a line and the marker shapes drawn for it are one named group.

``marker_instances`` puts a line and the marker copies it draws into one SVG group, which svg2ooxml writes as a
``p:grpSp``; ``markers`` tags the line (``s2p-mk:7:a``: ends only, ``:m``: markers elsewhere too) and the last shape
of the last copy (``s2p-mk:7:e``). Here such a group gets a name a student can read in the selection pane ("Arrow 12",
"Line with markers 12") - only when it starts with the tagged line and ends with the tagged copy, since a wrapper that
``nesting`` merged into a group of the user's leaves that group its own name.

The marker outlines svg2ooxml itself draws and ``slide_fixes`` keeps (a square, a head no native end stands for) follow
their line as loose shapes: those are wrapped in a new group here. A group made or changed here has its frame fitted
to its members with the child space equal to the frame, so no member moves or is scaled.
"""
from __future__ import annotations

import re
from typing import Iterator, List, Optional, Sequence, Tuple

from lxml import etree

from .markers import MARKER_TAG

A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
GROUP, SHAPE = f"{{{P_NS}}}grpSp", f"{{{P_NS}}}sp"
DRAWN = tuple(f"{{{P_NS}}}{name}" for name in ("sp", "pic", "cxnSp"))
MEMBERS = (*DRAWN, GROUP, f"{{{P_NS}}}graphicFrame")
LINE_TAG = re.compile(rf"^{MARKER_TAG}:(\d+):([am])$")
NAMES = {"a": "Arrow", "m": "Line with markers"}
Frame = Tuple[int, int, int, int]  # x, y, width, height


def _label(node: etree._Element) -> Optional[etree._Element]:
    """The ``p:cNvPr`` of a shape, picture or group (the first child of its first child)."""
    return node[0].find(f"{{{P_NS}}}cNvPr") if len(node) else None


def _transform(node: etree._Element) -> Optional[etree._Element]:
    holder = node.find(f"{{{P_NS}}}grpSpPr" if node.tag == GROUP else f"{{{P_NS}}}spPr")
    return holder.find(f"{{{A_NS}}}xfrm") if holder is not None else None


def _frame(node: etree._Element) -> Optional[Frame]:
    """Offset and extent of a member in its parent's coordinates (a turned member: of its unturned frame)."""
    transform = _transform(node)
    off, ext = (transform.find(f"{{{A_NS}}}{name}") if transform is not None else None for name in ("off", "ext"))
    if off is None or ext is None:
        return None
    try:
        return int(off.get("x")), int(off.get("y")), int(ext.get("cx")), int(ext.get("cy"))
    except (TypeError, ValueError):
        return None


def fit_group(group: etree._Element) -> bool:
    """Set a group's frame to the box of its members without moving them. Returns whether it could be done.

    Done only for a group whose child space has the size of its frame (no scaling), which is how svg2ooxml writes
    every group: frame and child space are then moved and resized together, and each member stays where it is.
    """
    transform = _transform(group)
    parts = {child.tag.rpartition("}")[2]: child for child in transform} if transform is not None else {}
    frames = [_frame(member) for member in group if member.tag in MEMBERS]
    if not frames or None in frames or not all(name in parts for name in ("off", "ext", "chOff", "chExt")):
        return False
    off, ext, child_off, child_ext = (parts[name] for name in ("off", "ext", "chOff", "chExt"))
    if (ext.get("cx"), ext.get("cy")) != (child_ext.get("cx"), child_ext.get("cy")):
        return False
    left, top = min(frame[0] for frame in frames), min(frame[1] for frame in frames)
    width = max(1, max(frame[0] + frame[2] for frame in frames) - left)
    height = max(1, max(frame[1] + frame[3] for frame in frames) - top)
    moved = (left - int(child_off.get("x")), top - int(child_off.get("y")))
    off.set("x", str(int(off.get("x")) + moved[0]))
    off.set("y", str(int(off.get("y")) + moved[1]))
    child_off.set("x", str(left))
    child_off.set("y", str(top))
    for node in (ext, child_ext):
        node.set("cx", str(width))
        node.set("cy", str(height))
    return True


def _members(group: etree._Element) -> List[etree._Element]:
    return list(group.iter(*DRAWN))


def name_marker_groups(root: etree._Element) -> int:
    """Name every group that is a tagged line followed by its marker copies, and fit its frame. Returns groups named."""
    named = 0
    for shape in root.iter(SHAPE):
        label = _label(shape)
        match = LINE_TAG.match(label.get("descr") or "") if label is not None else None
        group = shape.getparent()
        if match is None or group is None or group.tag != GROUP:
            continue
        members, title = _members(group), _label(group)
        last = _label(members[-1]) if members else None
        if title is None or members[0] is not shape or last is None or last.get("descr") != f"{MARKER_TAG}:{match.group(1)}:e":
            continue
        title.set("name", f"{NAMES[match.group(2)]} {title.get('id')}")
        fit_group(group)
        named += 1
    return named


def in_marker_group(shape: etree._Element) -> bool:
    """Whether a line was put into a group with its markers by the preparation."""
    label = _label(shape)
    return label is not None and LINE_TAG.match(label.get("descr") or "") is not None and shape.getparent().tag == GROUP


def identifiers(root: etree._Element) -> Iterator[int]:
    """Shape ids not used on the slide yet, one after the other."""
    used = [int(node.get("id")) for node in root.iter(f"{{{P_NS}}}cNvPr") if (node.get("id") or "").isdigit()]
    following = max(used, default=0) + 1
    while True:
        yield following
        following += 1


def group_with_line(line: etree._Element, heads: Sequence[etree._Element], identifier: int) -> Optional[etree._Element]:
    """Wrap a line and the marker shapes that follow it in a new group, in the line's place. Returns the group.

    Nothing is wrapped when a member has no frame (the group could not be given one) or the shapes are not siblings.
    """
    parent = line.getparent()
    members = [line, *heads]
    if parent is None or any(member.getparent() is not parent or _frame(member) is None for member in members):
        return None
    group = etree.fromstring(
        f'<p:grpSp xmlns:p="{P_NS}" xmlns:a="{A_NS}"><p:nvGrpSpPr><p:cNvPr id="{identifier}" name="Arrow {identifier}"/><p:cNvGrpSpPr/><p:nvPr/>'
        '</p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="1" cy="1"/><a:chOff x="0" y="0"/><a:chExt cx="1" cy="1"/></a:xfrm></p:grpSpPr></p:grpSp>')
    group.tail = members[-1].tail
    parent.replace(line, group)
    for member in members:
        group.append(member)
    members[-1].tail = None
    fit_group(group)
    return group

"""Markers drawn as shapes are grouped with their line; near ties stay native ends; a dot needs no ``orient`` (review P7, P9).

A head that no native line end can stand for is written as a shape where SVG puts it. A student who drags the line
must take the head along: line and heads are one group (``p:grpSp``), named, at the place the line had in the drawing
order, and nothing moves (the vertices on the slide are compared with the marker geometry of the SVG).
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, List

import pytest
from lxml import etree

from acceptance.validate_xsd import validate
from conftest import A, Converted, P, shapes
from features.paintkit import fill_kind, has_vertices, outline, outline_points, points_close, solid
from features.shapegeom import _to_slide as to_slide

Convert = Callable[..., Converted]
TRIANGLE = "M0 1L9 5L0 9z"   # in a 10x10 viewBox: 9 long, 8 wide, tip at x=9
BEFORE, AFTER = '<rect x="5" y="5" width="20" height="20" fill="#00f"/>', '<rect x="300" y="200" width="20" height="20" fill="#0a0"/>'


def marker(content: str = f'<path d="{TRIANGLE}" fill="#c00"/>', *, ref: str = "8 5", size: float = 6, orient: str = 'orient="auto"', name: str = "m") -> str:
    ref_x, ref_y = ref.split()
    return f'<marker id="{name}" viewBox="0 0 10 10" refX="{ref_x}" refY="{ref_y}" markerWidth="{size}" markerHeight="{size}" {orient}>{content}</marker>'


def line(attributes: str, width: float = 2, points: str = "50,50 250,50") -> str:
    return f'<polyline points="{points}" fill="none" stroke="#c00" stroke-width="{width}" {attributes}/>'


def tree_children(root: etree._Element) -> List[etree._Element]:
    """What stands on the slide itself, in drawing order."""
    return [child for child in root.find(f"{P}cSld/{P}spTree") if child.tag in (f"{P}sp", f"{P}grpSp", f"{P}pic", f"{P}cxnSp")]


def name_of(node: etree._Element) -> str:
    return node.find(f"{P}nvGrpSpPr/{P}cNvPr" if node.tag == f"{P}grpSp" else f"{P}nvSpPr/{P}cNvPr").get("name")


def assert_group_frame(group: etree._Element) -> None:
    """The group's frame is the box of its children, and its child space is that same box: nothing is scaled or moved."""
    frame = group.find(f"{P}grpSpPr/{A}xfrm")
    numbers = {child.tag.rpartition("}")[2]: tuple(int(value) for value in child.attrib.values()) for child in frame}
    assert numbers["ext"] == numbers["chExt"] and min(numbers["ext"]) >= 0
    boxes = []
    for member in group.iter(f"{P}sp"):
        own = member.find(f"{P}spPr/{A}xfrm")
        (x, y), (w, h) = (tuple(int(v) for v in own.find(f"{A}{part}").attrib.values()) for part in ("off", "ext"))
        boxes.append((*to_slide(member, x, y), *to_slide(member, x + w, y + h)))
    union = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
    outer = (*to_slide(group, *numbers["off"]), *to_slide(group, numbers["off"][0] + numbers["ext"][0], numbers["off"][1] + numbers["ext"][1]))
    assert outer == pytest.approx(union, abs=2)


def test_a_drawn_head_is_in_one_group_with_its_line_at_the_lines_place(convert: Convert, tmp_path: Path) -> None:
    """A head too large for a native end (21.6 px against 18): [rect, group(line, head), rect], the head where SVG has it."""
    result, root = convert(BEFORE + line('marker-end="url(#m)"') + AFTER, defs=marker(size=12))
    first, group, last = tree_children(root)
    assert [node.tag.rpartition("}")[2] for node in (first, group, last)] == ["sp", "grpSp", "sp"]
    assert solid(first)[0] == (0, 0, 255) and solid(last)[0] == (0, 170, 0)
    stroke, head = [child for child in group if child.tag == f"{P}sp"]
    assert name_of(group).startswith("Arrow ") and result.stats["markers_drawn"] == 1
    assert outline(stroke).tail is None and points_close(outline_points(stroke), [(50, 50), (250, 50)])
    assert has_vertices(head, [(250 + (x - 8) * 2.4, 50 + (y - 5) * 2.4) for x, y in ((0, 1), (9, 5), (0, 9))])
    assert_group_frame(group)
    ids = [node.get("id") for node in root.iter(f"{P}cNvPr")]
    assert len(ids) == len(set(ids)) and validate(result.target) == []


GROUPED = {
    "both ends drawn": (line('marker-start="url(#m)" marker-end="url(#m)"'), marker(size=12), 2, "Arrow "),
    "a fixed angle": (line('marker-end="url(#m)"', points="50,50 250,150"), marker(orient='orient="30"'), 1, "Arrow "),
    "mid markers": (line('marker-mid="url(#m)"', points="50,50 100,80 150,50 200,80 250,50"), marker(), 3, "Line with markers "),
    "a native end and a drawn start": (line('marker-start="url(#m)" marker-end="url(#m)"'), marker(), 1, "Arrow "),
    "a head of two shapes": (line('marker-end="url(#m)"'), marker(f'<path d="{TRIANGLE}" fill="#c00"/><circle cx="2" cy="5" r="2" fill="#00c"/>'), 2, "Arrow "),
    "in a turned, translucent group": (f'<g transform="translate(40 20) rotate(20)" opacity="0.5">{line("marker-end=" + chr(34) + "url(#m)" + chr(34))}</g>',
                                       marker(size=12), 1, "Arrow "),
    "a translucent line": (line('marker-end="url(#m)" opacity="0.4"'), marker(size=12), 1, "Arrow "),
    "a closed outline": ('<polygon points="60,60 200,60 130,160" fill="none" stroke="#c00" stroke-width="2" marker-start="url(#m)"/>', marker(), 1, "Line with markers "),
}


@pytest.mark.parametrize("name", sorted(GROUPED))
def test_every_marked_line_with_drawn_markers_is_one_named_group(name: str, convert: Convert) -> None:
    body, defs, heads, prefix = GROUPED[name]
    result, root = convert(BEFORE + body + AFTER, defs=defs)
    groups = [node for node in root.iter(f"{P}grpSp") if name_of(node).startswith(("Arrow ", "Line with markers "))]
    assert len(groups) == 1 and name_of(groups[0]).startswith(prefix)
    members = [child for child in groups[0] if child.tag == f"{P}sp"]
    assert len(members) == 1 + heads and outline(members[0]).kind == "solid", "the line first, then its heads"
    assert all(outline(member).kind == "none" for member in members[1:])
    everything = shapes(root)
    assert solid(everything[0])[0] == (0, 0, 255) and solid(everything[-1])[0] == (0, 170, 0) and everything[1] is members[0]
    assert_group_frame(groups[0])
    assert validate(result.target) == []


def test_two_lines_are_two_groups_and_a_line_with_native_ends_is_not_grouped(convert: Convert) -> None:
    body = (line('marker-end="url(#big)"') + line('marker-end="url(#m)"', points="50,100 250,100") + line('marker-end="url(#big)"', points="50,150 250,150"))
    _, root = convert(body, defs=marker() + marker(size=12, name="big"))
    kinds = [node.tag.rpartition("}")[2] for node in tree_children(root)]
    assert kinds == ["grpSp", "sp", "grpSp"]
    assert outline(tree_children(root)[1]).tail["type"] == "triangle"
    assert len({name_of(node) for node in tree_children(root)}) == 3


def test_a_group_of_the_user_is_not_renamed(convert: Convert) -> None:
    _, root = convert(f'<g id="mine">{line("")}<rect x="60" y="60" width="10" height="10"/></g>' + BEFORE)
    assert [name_of(node) for node in root.iter(f"{P}grpSp")] == [name_of(node) for node in root.iter(f"{P}grpSp") if name_of(node).startswith("Group")]


# --- near ties stay native ---------------------------------------------------------------------------------------------

def tip_offset_marker(offset_px: float) -> str:
    """The triangle's tip ``offset_px`` beyond the end of a 2 px line (0.6 x 2 px per unit; the allowance is 3 px)."""
    return marker(ref=f"{9 - offset_px / 1.2:.6f} 5")


@pytest.mark.parametrize(("offset", "native"), [(2.0, True), (3.0, True), (3.0000001, True), (3.2, True), (3.25, True), (3.3, False), (4.0, False)])
def test_a_tip_within_a_quarter_pixel_of_the_allowance_stays_a_native_end(convert: Convert, offset: float, native: bool) -> None:
    result, root = convert(line('marker-end="url(#m)"'), defs=tip_offset_marker(offset))
    assert (outline(shapes(root)[0]).tail is not None) == native and result.stats["markers_drawn"] == (0 if native else 1)
    assert len(shapes(root)) == (1 if native else 2)


@pytest.mark.parametrize(("length", "native"), [(17.0, True), (18.0, True), (18.2, True), (18.25, True), (18.4, False), (5.0, True), (3.9, True), (3.76, True), (3.6, False)])
def test_a_size_within_a_quarter_pixel_of_the_range_stays_a_native_end(convert: Convert, length: float, native: bool) -> None:
    """A native head of a 2 px line is 4 to 18 px long (0.75 x small to 1.35 x large of a line sized as 2 pt)."""
    size = length / 1.8   # the triangle is 9 of 10 units long, at 2 px per marker unit of size
    half = 5 if length < 10 else 2.5   # 10 units wide (2 x size px) for the short heads, 5 units (size px) for the long ones: the width stays in range
    content = f'<path d="M0 {5 - half}L9 5L0 {5 + half}z" fill="#c00"/>'
    result, root = convert(line('marker-end="url(#m)"'), defs=marker(content, size=size, ref="9 5"))
    assert (outline(shapes(root)[0]).tail is not None) == native and result.stats["markers_drawn"] == (0 if native else 1)


@pytest.mark.parametrize(("side", "native"), [(0.0, True), (1.0, True), (1.2, True), (1.4, False)])
def test_a_head_within_a_quarter_pixel_of_the_sideways_allowance_stays_native(convert: Convert, side: float, native: bool) -> None:
    result, root = convert(line('marker-end="url(#m)"'), defs=marker(ref=f"8 {5 - side / 1.2:.6f}"))
    assert (outline(shapes(root)[0]).tail is not None) == native


# --- a dot is the same at every angle (P9) -----------------------------------------------------------------------------

DOT = '<circle cx="5" cy="5" r="4" fill="#c00"/>'


@pytest.mark.parametrize(("attributes", "orient", "ends"), [
    ('marker-end="url(#m)"', "", ("none", "oval")),
    ('marker-start="url(#m)"', "", ("oval", "none")),
    ('marker-start="url(#m)" marker-end="url(#m)"', "", ("oval", "oval")),
    ('marker-end="url(#m)"', 'orient="45"', ("none", "oval")),
    ('marker-start="url(#m)"', 'orient="auto"', ("oval", "none")),
    ('marker-start="url(#m)" marker-end="url(#m)"', 'orient="-90deg"', ("oval", "oval")),
])
def test_a_dot_marker_is_a_native_oval_end_whatever_its_orientation(convert: Convert, attributes: str, orient: str, ends: tuple) -> None:
    result, root = convert(line(attributes, points="50,50 250,120"), defs=marker(DOT, ref="5 5", size=4, orient=orient))
    (shape,) = shapes(root)
    stroke = outline(shape)
    found = tuple((end or {}).get("type", "none") for end in (stroke.head, stroke.tail))
    assert found == ends and result.stats["markers_drawn"] == 0


@pytest.mark.parametrize(("content", "ref", "why"), [
    ('<circle cx="7" cy="5" r="3" fill="#c00"/>', "5 5", "a circle away from the reference point turns about it"),
    ('<ellipse cx="5" cy="5" rx="4" ry="2" fill="#c00"/>', "5 5", "an ellipse is not the same at every angle"),
    (f'<path d="{TRIANGLE}" fill="#c00"/>', "8 5", "a triangle at a fixed angle does not follow the line"),
    ('<circle cx="5" cy="5" r="4" fill="#c00" transform="scale(1 0.5) translate(0 5)"/>', "5 5", "a squeezed circle"),
    ('<circle cx="5" cy="5" r="4" fill="#c00"/><circle cx="9" cy="5" r="1" fill="#c00"/>', "5 5", "a second circle elsewhere"),
])
def test_only_a_circle_about_the_reference_point_may_ignore_the_orientation(convert: Convert, content: str, ref: str, why: str) -> None:
    result, root = convert(line('marker-end="url(#m)"', points="50,50 250,120"), defs=marker(content, ref=ref, size=4, orient=""))
    assert outline(shapes(root)[0]).tail is None and result.stats["markers_drawn"] == 1, why


# --- a head that is no standard line end is drawn here, not left to the converter ---------------------------------------

@pytest.mark.parametrize(("points", "attributes", "heads"), [
    ("50,50 250,50", 'marker-end="url(#m)"', 1),
    ("50,50 250,120", 'marker-end="url(#m)"', 1),
    ("50,150 150,50 250,150", 'marker-start="url(#m)" marker-end="url(#m)"', 2),
])
def test_a_head_no_native_end_stands_for_is_drawn_exactly_and_grouped(convert: Convert, points: str, attributes: str, heads: int) -> None:
    """A square head in the line's colour passes for a native end by place and size, but there is no square line end: it is drawn, in the line's group."""
    square = marker('<path d="M2 1H10V9H2z" fill="#c00"/>', ref="6 5", orient='orient="auto-start-reverse"')
    result, root = convert(BEFORE + line(attributes, points=points) + AFTER, defs=square)
    first, group, last = tree_children(root)
    assert group.tag == f"{P}grpSp" and name_of(group).startswith("Arrow ") and result.stats["markers_drawn"] == heads
    members = [child for child in group if child.tag == f"{P}sp"]
    assert len(members) == 1 + heads and outline(members[0]).head is None and outline(members[0]).tail is None
    ends = [tuple(float(v) for v in pair.split(",")) for pair in points.split()]
    for head, (x, y) in zip(members[1:], (ends[-1],) if heads == 1 else (ends[0], ends[-1]), strict=True):
        corners = outline_points(head)
        box = (min(p[0] for p in corners), min(p[1] for p in corners), max(p[0] for p in corners), max(p[1] for p in corners))
        assert ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2) == pytest.approx((x, y), abs=0.05), "its middle (the reference point) on the end of the line"
        assert len({(round(px, 1), round(py, 1)) for px, py in corners}) == 4
    assert_group_frame(group)
    assert validate(result.target) == []


@pytest.mark.parametrize(("content", "kind"), [
    ('<path d="M0 1L9 5L0 9z" fill="#c00"/>', "triangle"),
    ('<polygon points="0,1 9,5 0,9 3,5" fill="#c00"/>', "stealth"),
    ('<path d="M1 5L5 1L9 5L5 9z" fill="#c00"/>', "diamond"),
    ('<circle cx="5" cy="5" r="4" fill="#c00"/>', "oval"),
    ('<polyline points="1,1 9,5 1,9" fill="none" stroke="#c00" stroke-width="1.5"/>', "arrow"),
    ('<path d="M2 1H10V9H2z" fill="#c00"/>', None),
    ('<rect x="2" y="1" width="8" height="8" fill="#c00"/>', None),
    ('<path d="M0 3L5 3L5 1L9 5L5 9L5 7L0 7z" fill="#c00"/>', None),
    ('<ellipse cx="5" cy="5" rx="4.5" ry="1.5" fill="#c00"/>', None),
])
def test_the_preparation_and_the_slide_fixes_agree_on_what_a_standard_head_is(convert: Convert, content: str, kind: object) -> None:
    """Whatever the preparation leaves to become a native end does become one; nothing is left as the converter's own outline."""
    ref = "5 5" if kind in ("diamond", "oval", None) else "8 5"
    result, root = convert(line('marker-end="url(#m)"'), defs=marker(content, ref=ref))
    tail = outline(shapes(root)[0]).tail
    assert (tail or {}).get("type") == kind and result.stats["marker_shapes_kept"] == 0
    assert result.stats["markers_drawn"] == (0 if kind else 1) and len(shapes(root)) == (1 if kind else 2)


def test_loose_marker_outlines_kept_on_the_slide_are_wrapped_without_moving() -> None:
    """The slide-side fallback, on slide XML: line and two outlines that follow it become one group whose child space is its frame."""
    from svgpptx.marker_groups import group_with_line, identifiers  # noqa: PLC0415

    def member(number: int, x: int, y: int, w: int, h: int) -> str:
        return (f'<p:sp><p:nvSpPr><p:cNvPr id="{number}" name="Path {number}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
                f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm></p:spPr></p:sp>')

    ns = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    tree = etree.fromstring(f'<p:spTree {ns}>{member(2, 5, 5, 10, 10)}{member(3, 100, 200, 1000, 0)}{member(4, 1090, 150, 60, 100)}'
                            f'{member(5, 80, 190, 30, 20)}{member(6, 0, 0, 1, 1)}</p:spTree>')
    before, stroke, head, tail, after = list(tree)
    group = group_with_line(stroke, [head, tail], next(identifiers(tree)))
    assert list(tree) == [before, group, after] and list(group)[2:] == [stroke, head, tail]
    numbers = {child.tag.rpartition("}")[2]: tuple(int(v) for v in child.attrib.values()) for child in group.find(f"{P}grpSpPr/{A}xfrm")}
    assert numbers == {"off": (80, 150), "ext": (1070, 100), "chOff": (80, 150), "chExt": (1070, 100)}
    assert group.find(f"{P}nvGrpSpPr/{P}cNvPr").attrib == {"id": "7", "name": "Arrow 7"}
    bare = etree.SubElement(tree, f"{P}sp")
    assert group_with_line(before, [bare], 8) is None and group_with_line(before, [head], 8) is None, "no frame, or not siblings: left alone"
    assert list(tree) == [before, group, after, bare]


# --- many drawn markers (review P8) ------------------------------------------------------------------------------------

OFFSET_ARROW = ('<marker id="m" viewBox="0 0 10 10" refX="0" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
                f'<path d="{TRIANGLE}"/></marker>')


def marked_lines(count: int) -> str:
    return "".join(f'<line x1="{10 + i % 50 * 15}" y1="{10 + i // 50 * 8}" x2="{20 + i % 50 * 15}" y2="{14 + i // 50 * 8}" stroke="#000" '
                   'marker-start="url(#m)" marker-end="url(#m)"/>' for i in range(count))


def test_2500_lines_with_a_drawn_head_on_both_ends_convert(converter, tmp_path: Path) -> None:
    """The reviewer's document: 5,000 drawn heads on 2,500 lines were refused as more than 4,000 shapes. Marker copies have a budget of their own."""
    from conftest import slide_root, svg_document  # noqa: PLC0415

    result = converter.convert_text(svg_document(marked_lines(2500), 800, 600, OFFSET_ARROW), tmp_path / "out.pptx")
    assert result.ok, result.error_message
    root = slide_root(tmp_path / "out.pptx")
    arrows = [node for node in root.iter(f"{P}grpSp") if name_of(node).startswith("Arrow ")]
    assert len(arrows) == 2500 and all(len(node.findall(f"{P}sp")) == 3 for node in arrows)
    assert result.stats["markers_drawn"] == 5000 and result.warnings == ()
    head = arrows[-1].findall(f"{P}sp")[2]
    last = (10 + 2499 % 50 * 15, 10 + 2499 // 50 * 8)
    tip = max(outline_points(head), key=lambda point: point[0])
    assert tip == pytest.approx((last[0] + 10 + 5.4 * 10 / 116 ** 0.5, last[1] + 4 + 5.4 * 4 / 116 ** 0.5), abs=0.05), "5.4 px beyond the end, along the line"


@pytest.mark.parametrize("count", [8001, 12000])
def test_more_markers_than_the_budget_are_refused_and_not_left_half_drawn(converter, tmp_path: Path, count: int) -> None:
    from conftest import svg_document  # noqa: PLC0415
    from svgpptx import ErrorCode  # noqa: PLC0415

    points = " ".join(f"{10 + 780 * i / (count + 1):.3f},{150 + (20 if i % 2 else -20)}" for i in range(count + 2))
    body = f'<polyline points="{points}" fill="none" stroke="#000" marker-mid="url(#m)"/>'
    result = converter.convert_text(svg_document(body, 800, 600, OFFSET_ARROW), tmp_path / "out.pptx")
    assert not result.ok and result.error_code is ErrorCode.TOO_COMPLEX
    # 8,001 markers are within the bound on drawn shapes and over the marker budget; 12,000 are refused before, as 12,003 drawn shapes
    assert ("8000 markers" if count < 10_000 else "(max_drawn)") in result.error_message
    assert not (tmp_path / "out.pptx").exists()


# --- a head in another colour than its line: no native end, drawn here -------------------------------------------------

def polygon_on_slide(head: etree._Element) -> List[tuple]:
    """The corners of a head on the slide in px, without the closing point."""
    corners = outline_points(head)
    return corners[:-1] if corners[0] == pytest.approx(corners[-1]) else corners


def area_and_centre(corners: List[tuple]) -> tuple:
    doubled = cx = cy = 0.0
    for (x0, y0), (x1, y1) in zip(corners, corners[1:] + corners[:1], strict=True):
        cross = x0 * y1 - x1 * y0
        doubled, cx, cy = doubled + cross, cx + (x0 + x1) * cross, cy + (y0 + y1) * cross
    return abs(doubled) / 2, cx / (3 * doubled), cy / (3 * doubled)


@pytest.mark.parametrize(("data", "attributes"), [
    ("M190 63L228 72.6", 'marker-start="url(#m)"'),
    ("M190 63L228 72.6", 'marker-end="url(#m)"'),
    ("M60 200L300 90", 'marker-end="url(#m)"'),
    ("M60 60V200", 'marker-end="url(#m)"'),
    ("M300 250H100", 'marker-start="url(#m)"'),
    ("M216 172Q195 175 175 163", 'marker-end="url(#m)"'),
    ("M216 172Q195 175 175 163", 'marker-start="url(#m)"'),
    ("M60 60C120 20 160 140 220 80", 'marker-end="url(#m)"'),
    ("M60 100A60 40 0 0 1 180 100", 'marker-end="url(#m)"'),
])
def test_a_head_in_another_colour_sits_where_chromium_draws_it(convert: Convert, browser: object, tmp_path: Path, data: str, attributes: str) -> None:
    """A black head on a red line cannot be a native end (that takes the line's colour): it is drawn and grouped.

    Compared with Chromium by the area the black covers and by its centre of mass (read off the red channel, which the
    red line and the white page leave at 255): within 6 % and 0.15 px. The marker has ``overflow="visible"``: Chromium
    antialiases the clip of a marker's viewport too, which takes 12 % off a head whose edges lie on it (measured).
    """
    import numpy as np  # noqa: PLC0415

    from features.paintkit import render  # noqa: PLC0415

    black = marker('<path d="M 0 1 L 10 5 L 0 9 z" fill="#000"/>', ref="6 5", orient='orient="auto-start-reverse" overflow="visible"')
    body = f'<path d="{data}" fill="none" stroke="#f00" stroke-width="1.2" {attributes}/>'
    cover = 1.0 - np.asarray(render(browser, body, tmp_path, defs=black)).astype(float)[:, :, 0] / 255.0
    rows, columns = np.mgrid[0:cover.shape[0], 0:cover.shape[1]]
    theirs = (cover.sum(), ((columns + 0.5) * cover).sum() / cover.sum(), ((rows + 0.5) * cover).sum() / cover.sum())
    result, root = convert(body, defs=black)
    (head,) = [shape for shape in shapes(root) if fill_kind(shape) == "solid" and solid(shape)[0] == (0, 0, 0) and outline(shape).kind == "none"]
    ours = area_and_centre(polygon_on_slide(head))
    assert theirs[0] == pytest.approx(0.5 * 7.2 * 5.76, rel=0.06), "Chromium: a triangle 10 x 8 units at 0.72 px a unit"
    assert ours[0] == pytest.approx(theirs[0], rel=0.06) and ours[1:] == pytest.approx(theirs[1:], abs=0.15)
    assert result.stats["markers_drawn"] == 1 and result.stats["marker_shapes_kept"] == 0
    assert name_of(head.getparent()).startswith("Arrow ")

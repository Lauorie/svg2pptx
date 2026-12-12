"""Markers no native line end stands for are written as shapes exactly where a browser draws them.

Two kinds of test. ``test_the_drawn_markers_look_like_the_markers`` runs the pre-processing steps that replace markers
(``inline_css``, ``resolve_paint``, ``inline_uses``, ``draw_markers``) and lets headless Chromium draw the SVG before and
after: the picture must stay the same, whatever the vertex, direction, size, clip or paint rule involved. The others
read the slide: what became a native end, what a shape, and where.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Callable

import numpy as np
import pytest
from lxml import etree
from PIL import Image

from conftest import EMU, Converted, frame, shapes, svg_document
from features.paintkit import expected_vertices, has_vertices, outline, render, solid
from features.shapegeom import frame_px
from svgpptx.css import inline_css
from svgpptx.marker_instances import draw_markers
from svgpptx.paint_cascade import resolve_paint
from svgpptx.use_inline import inline_uses

Convert = Callable[..., Converted]
TRI = [(0, 1), (9, 5), (0, 9)]
ARROW = '<path d="M0 1L9 5L0 9z" fill="#00f"/>'


def marker(content: str = ARROW, attributes: str = 'viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto"', name: str = "m") -> str:
    return f'<marker id="{name}" {attributes}>{content}</marker>'


def changed_pixels(browser, tmp_path: Path, body: str, defs: str) -> int:
    """How many pixels Chromium paints differently once the markers are drawn as shapes (a third of full scale or more)."""
    before = render(browser, body, tmp_path, defs)
    root = etree.fromstring(svg_document(body, 400, 300, defs).encode())
    inline_css(root)
    resolve_paint(root)
    inline_uses(root)
    stats = draw_markers(root)
    assert stats.drawn + stats.dropped > 0, "nothing was replaced: the case does not test what it is meant to"
    assert not any(node.get(slot) for node in root.iter() if isinstance(node.tag, str) and node.getparent() is not None
                   and etree.QName(node.getparent()).localname != "defs" for slot in ("marker-mid",)), "mid markers are always drawn"
    path = tmp_path / "after.svg"
    path.write_bytes(etree.tostring(root))
    from acceptance.render_chromium import render_svg  # noqa: PLC0415
    render_svg(path, tmp_path / "after.png", 400, browser)
    after = Image.open(tmp_path / "after.png").convert("RGB")
    difference = np.abs(np.asarray(before).astype(int) - np.asarray(after).astype(int)).max(axis=2)
    return int((difference > 85).sum())


ALL = 'marker-start="url(#m)" marker-mid="url(#m)" marker-end="url(#m)"'
FIXED = 'viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6"'
CASES = {
    "polyline, every slot": (f'<polyline points="40,60 140,110 240,60 340,160" fill="none" stroke="#c00" stroke-width="2" {ALL}/>', marker()),
    "line, start and end, auto": (f'<line x1="60" y1="80" x2="300" y2="200" stroke="#c00" stroke-width="3" {ALL}/>', marker()),
    "polygon": (f'<polygon points="80,60 300,80 220,220" fill="#eee" stroke="#c00" stroke-width="2" {ALL}/>', marker()),
    "closed path with curves": (f'<path d="M80 150 C80 60 300 60 300 150 S80 240 80 150 Z" fill="none" stroke="#c00" stroke-width="2" {ALL}/>', marker()),
    "open curves": (f'<path d="M40 200 C40 80 160 80 200 150 Q260 240 340 120 T360 60" fill="none" stroke="#c00" stroke-width="2" {ALL}/>', marker()),
    "an arc is one segment": (f'<path d="M60 200 A120 90 0 1 1 300 200 L340 240" fill="none" stroke="#c00" stroke-width="2" {ALL}/>', marker()),
    "two subpaths": (f'<path d="M40 60 L160 60 L160 140 M220 80 L340 80 L340 200" fill="none" stroke="#c00" stroke-width="2" {ALL}/>', marker()),
    "closed then open subpath": (f'<path d="M60 60 H160 V140 Z M220 80 L340 80 L300 200" fill="none" stroke="#c00" stroke-width="2" {ALL}/>', marker()),
    "relative commands and H V": (f'<path d="m60 60 h120 v80 l60 40 h-100" fill="none" stroke="#c00" stroke-width="2" {ALL}/>', marker()),
    "a segment of no length": (f'<path d="M60 100 L200 100 L200 100 L300 220" fill="none" stroke="#c00" stroke-width="2" {ALL}/>', marker()),
    "a path that turns straight back": (f'<polyline points="60,100 300,100 150,100" fill="none" stroke="#c00" stroke-width="2" {ALL}/>', marker()),
    "auto-start-reverse": (f'<polyline points="60,200 200,80 340,200" fill="none" stroke="#c00" stroke-width="2" {ALL}/>',
                           marker(attributes=FIXED + ' orient="auto-start-reverse"')),
    "fixed angle 30": (f'<polyline points="60,200 200,80 340,200" fill="none" stroke="#c00" stroke-width="2" {ALL}/>', marker(attributes=FIXED + ' orient="30"')),
    "no orient": (f'<polyline points="60,200 200,80 340,200" fill="none" stroke="#c00" stroke-width="2" {ALL}/>', marker(attributes=FIXED)),
    "userSpaceOnUse": (f'<polyline points="60,200 200,80 340,200" fill="none" stroke="#c00" stroke-width="6" {ALL}/>',
                       marker(attributes='viewBox="0 0 10 10" refX="5" refY="5" markerWidth="24" markerHeight="24" markerUnits="userSpaceOnUse" orient="auto"')),
    "no viewBox, default size, clipped": (f'<polyline points="60,200 200,80 340,200" fill="none" stroke="#c00" stroke-width="4" {ALL}/>',
                                          marker('<path d="M0 0L5 1.5L0 3z" fill="#00f"/>', 'refX="1" refY="1.5" orient="auto"')),
    "overflow visible": (f'<polyline points="60,200 200,80 340,200" fill="none" stroke="#c00" stroke-width="2" {ALL}/>',
                         marker('<path d="M-6 -4L16 5L-6 14z" fill="#00f"/>', FIXED + ' orient="auto" overflow="visible"')),
    "clipped by the viewBox": (f'<polyline points="60,200 200,80 340,200" fill="none" stroke="#c00" stroke-width="2" {ALL}/>',
                               marker('<path d="M-6 -4L16 5L-6 14z" fill="#00f"/><circle cx="9" cy="2" r="3" fill="#080"/>', FIXED + ' orient="auto"')),
    "a stroked outline cut by the clip": (f'<polyline points="60,200 200,80 340,200" fill="none" stroke="#c00" stroke-width="3" {ALL}/>',
                                          marker('<path d="M-3 0L9 5L-3 10" fill="none" stroke="#00f" stroke-width="1.5"/>', FIXED + ' orient="auto"')),
    "preserveAspectRatio none": (f'<polyline points="60,200 200,80 340,200" fill="none" stroke="#c00" stroke-width="2" {ALL}/>',
                                 marker(attributes='viewBox="0 0 10 10" refX="8" refY="5" markerWidth="10" markerHeight="4" preserveAspectRatio="none" orient="auto"')),
    "preserveAspectRatio xMinYMax slice": (f'<polyline points="60,200 200,80 340,200" fill="none" stroke="#c00" stroke-width="2" {ALL}/>',
                                          marker(attributes='viewBox="0 0 10 10" refX="5" refY="5" markerWidth="10" markerHeight="5" preserveAspectRatio="xMinYMax slice" orient="auto"')),
    "viewBox with an origin": (f'<polyline points="60,200 200,80 340,200" fill="none" stroke="#c00" stroke-width="2" {ALL}/>',
                               marker('<path d="M-10 -4L0 0L-10 4z" fill="#00f"/>', 'viewBox="-10 -5 10 10" refX="0" refY="0" markerWidth="8" markerHeight="8" orient="auto"')),
    "context paints": (f'<polyline points="60,200 200,80 340,200" fill="#fe8" stroke="#c00" stroke-width="3" {ALL}/>',
                       marker('<path d="M1 1L9 5L1 9z" fill="context-fill" stroke="context-stroke" stroke-width="1"/>')),
    "content with a group, a transform and an outline": (f'<polyline points="60,200 200,80 340,200" fill="none" stroke="#c00" stroke-width="2" {ALL}/>',
                                                       marker('<g transform="translate(5 5) rotate(45)" fill="#fd0" stroke="#000" stroke-width="0.8"><rect x="-3" y="-3" width="6" height="6"/></g>',
                                                              'viewBox="0 0 10 10" refX="5" refY="5" markerWidth="8" markerHeight="8" orient="auto"')),
    "translucent content on a translucent line": (f'<g opacity="0.6"><polyline points="60,200 200,80 340,200" fill="none" stroke="#c00" stroke-width="4" {ALL}/></g>',
                                                  marker('<path d="M0 1L9 5L0 9z" fill="#00f" fill-opacity="0.5"/>')),
    "markers inherited from a group, shape transformed": (f'<g {ALL} stroke="#c00" fill="none"><polyline transform="translate(40 20) rotate(10) scale(1.3)" points="20,150 120,60 220,150" stroke-width="2"/></g>',
                                                         marker()),
    "through use": ('<use href="#shape" x="30" y="20"/><use href="#shape" transform="translate(60 120) scale(0.7)"/>',
                    marker() + f'<polyline id="shape" points="20,100 120,20 220,100" fill="none" stroke="#c00" stroke-width="2" {ALL}/>'),
    "the shorthand in a style sheet": ('<style>.a{marker:url(#m);stroke:#c00;fill:none;stroke-width:2}</style><polyline class="a" points="60,200 200,80 340,200"/>', marker()),
    "one hidden child of two": (f'<polyline points="60,200 200,80 340,200" fill="none" stroke="#c00" stroke-width="2" {ALL}/>',
                                marker('<path d="M0 1L9 5L0 9z" fill="#00f" display="none"/><circle cx="5" cy="5" r="3" fill="#080"/>')),
    "no stroke on the line": (f'<polyline points="60,200 200,80 340,200" fill="none" stroke="none" stroke-width="5" {ALL}/>', marker()),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_drawn_markers_look_like_the_markers(browser, tmp_path: Path, name: str) -> None:
    body, defs = CASES[name]
    allowed = 40 if "clip" in name else 12  # Chromium's clip of a turned marker is not anti-aliased; a cut outline is
    assert changed_pixels(browser, tmp_path, body, defs) <= allowed


def test_mid_markers_of_a_polyline_are_shapes_after_the_line_in_drawing_order(convert: Convert) -> None:
    result, root = convert('<polyline points="40,60 140,110 240,60 340,160" fill="none" stroke="#c00" stroke-width="2" marker-mid="url(#m)"/>', defs=marker())
    line, first, second = shapes(root)
    turn = (math.atan2(-50, 100) + math.atan2(100, 100)) / 2  # halfway between the directions of the two segments at (240, 60)
    assert outline(line).head is None and outline(line).tail is None and result.stats["markers_drawn"] == 2
    assert has_vertices(first, expected_vertices(TRI, (140, 110), 0.0, 1.2)) and has_vertices(second, expected_vertices(TRI, (240, 60), turn, 1.2))
    assert solid(first)[0] == (0, 0, 255) and outline(first).kind == "none"


@pytest.mark.parametrize("shape", [
    '<line x1="50" y1="50" x2="250" y2="150" stroke="#00f" stroke-width="2" marker-end="url(#m)"/>',
    '<polyline points="50,50 150,50 250,150" fill="none" stroke="#00f" stroke-width="2" marker-end="url(#m)"/>',
    '<path d="M50 50 C100 0 200 0 250 150" fill="none" stroke="#00f" stroke-width="2" marker-end="url(#m)"/>',
    '<g stroke="#00f" stroke-width="2" fill="none" marker-end="url(#m)"><path d="M50 50 L250 150"/></g>',
    '<path d="M50 50 L250 150" style="stroke:#00f;stroke-width:2;fill:none;marker-end:url(#m)"/>',
    '<g transform="translate(10 10) scale(1.5)"><line x1="50" y1="50" x2="150" y2="100" stroke="#00f" stroke-width="2" marker-end="url(#m)"/></g>',
])
def test_an_end_arrow_in_the_line_colour_on_an_open_line_stays_a_native_end(convert: Convert, shape: str) -> None:
    result, root = convert(shape, defs=marker())
    (line,) = shapes(root)
    assert outline(line).tail is not None and outline(line).tail["type"] == "triangle" and result.stats["markers_drawn"] == 0


@pytest.mark.parametrize("attributes, why", [
    ('viewBox="0 0 10 10" refX="0" refY="5" markerWidth="6" markerHeight="6" orient="auto"', "the tip lies 10.8 px beyond the end"),
    ('viewBox="0 0 10 10" refX="8" refY="2" markerWidth="6" markerHeight="6" orient="auto"', "the arrow lies 3.6 px beside the line"),
    ('viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="45"', "a fixed angle"),
    ('viewBox="0 0 10 10" refX="8" refY="5" markerWidth="16" markerHeight="16" orient="auto"', "28.8 px long: larger than the largest native head"),
    ('viewBox="0 0 10 10" refX="8" refY="5" markerWidth="1.2" markerHeight="1.2" orient="auto"', "2.2 px long: smaller than the smallest native head"),
])
def test_what_keeps_an_arrow_from_becoming_a_native_end(convert: Convert, attributes: str, why: str) -> None:
    result, root = convert('<line x1="50" y1="50" x2="250" y2="50" stroke="#00f" stroke-width="2" marker-end="url(#m)"/>', defs=marker(attributes=attributes))
    line, head = shapes(root)
    assert outline(line).tail is None and result.stats["markers_drawn"] == 1, why
    assert head.find(".//{*}custGeom") is not None and solid(head)[0] == (0, 0, 255)


def test_a_thin_line_tolerates_three_pixels(convert: Convert) -> None:
    """refX 6 of a tip at 9, 0.6 px per unit at a 1 px line: 1.8 px beyond the end is within what a native head may be off."""
    _, root = convert('<line x1="50" y1="50" x2="250" y2="50" stroke="#00f" stroke-width="1" marker-end="url(#m)"/>',
                      defs=marker(attributes='viewBox="0 0 10 10" refX="6" refY="5" markerWidth="6" markerHeight="6" orient="auto"'))
    (line,) = shapes(root)
    assert outline(line).tail is not None


def test_a_marker_without_size_or_content_draws_nothing_and_leaves_the_line_plain(convert: Convert) -> None:
    for attributes, content in (('markerWidth="0" markerHeight="6" orient="auto"', ARROW), ('viewBox="0 0 0 10" orient="auto"', ARROW),
                                ('viewBox="0 0 10 10" orient="auto"', ""), ('viewBox="0 0 10 10" orient="auto"', '<g display="none">' + ARROW + "</g>")):
        result, root = convert(f'<polyline points="60,200 200,80 340,200" fill="none" stroke="#c00" stroke-width="2" {ALL}/>', defs=marker(content, attributes))
        (line,) = shapes(root)
        assert outline(line).head is None and outline(line).tail is None and result.stats["markers_drawn"] == 0


def test_a_circle_marker_on_every_vertex_of_a_polygon_stays_a_circle(convert: Convert) -> None:
    dot = marker('<circle cx="5" cy="5" r="4" fill="#080"/>', 'viewBox="0 0 10 10" refX="5" refY="5" markerWidth="5" markerHeight="5"')
    _, root = convert(f'<polygon points="80,60 300,80 220,220" fill="none" stroke="#c00" stroke-width="2" {ALL}/>', defs=dot)
    polygon, *dots = shapes(root)
    centres = sorted((round(frame_px(d)[0] + frame_px(d)[2] / 2), round(frame_px(d)[1] + frame_px(d)[3] / 2)) for d in dots)   # on the slide, groups resolved
    assert centres == sorted([(80, 60), (300, 80), (220, 220), (80, 60)]) and all(d.find(".//{*}prstGeom").get("prst") == "ellipse" for d in dots)
    assert all(frame(d)[2] / EMU == pytest.approx(8.0, abs=0.05) for d in dots), "r 4 of 10 units at 5 x 2 px"


def test_a_start_marker_that_follows_the_line_points_into_it(convert: Convert) -> None:
    _, root = convert('<line x1="50" y1="50" x2="250" y2="50" stroke="#00f" stroke-width="2" marker-start="url(#m)" marker-end="url(#m)"/>', defs=marker())
    line, head = shapes(root)
    assert outline(line).tail is not None and outline(line).head is None, "the end is native, the start is not: a native start would point outwards"
    assert has_vertices(head, expected_vertices(TRI, (50, 50), 0.0, 1.2))


def test_the_angle_of_a_vertex_is_the_bisector(convert: Convert) -> None:
    _, root = convert('<polyline points="50,50 150,50 150,150" fill="none" stroke="#c00" stroke-width="2" marker-mid="url(#m)"/>', defs=marker())
    assert has_vertices(shapes(root)[1], expected_vertices(TRI, (150, 50), math.pi / 4, 1.2))

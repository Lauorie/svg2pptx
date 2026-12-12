"""No internal tag of the converter (``s2p-...``) is left anywhere in a package.

The preparation tags shapes through their ``<title>`` (marked lines, gradient plans, rotated texts); svg2ooxml copies
a title into the description (alt text) of what it writes, and the slide fixes take the tags out again. A student who
opens the alt-text pane must never see one. Checked on every part of every package: hand-written cases (among them the
reviewer's: so many marker copies that the rest is left to the converter), the 50 development files, corpus mutations
of the fuzzer, and paint attributes set to hostile values.
"""
from __future__ import annotations

import zipfile
from pathlib import Path
from random import Random
from typing import List

import pytest

from acceptance.fuzz import case_bytes, seeds
from acceptance.fuzz_mutators import NASTY_VALUES
from conftest import svg_document
from svgpptx import Converter, ErrorCode

ROOT = Path(__file__).resolve().parents[2]
CORPORA = (ROOT / "corpora" / "dev", ROOT / "corpora" / "dev_unofficial")
ARROW = '<marker id="a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0 1L9 5L0 9z"/></marker>'
DOT = '<marker id="d" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="4" markerHeight="4"><circle cx="5" cy="5" r="4"/></marker>'
GRADIENTS = ('<linearGradient id="g"><stop offset="0" stop-color="#f00"/><stop offset="1" stop-color="#00f"/></linearGradient>'
             '<radialGradient id="r" cx="30%" cy="30%"><stop offset="0" stop-color="#fff"/><stop offset="1" stop-color="#00f"/></radialGradient>')
DEFS = ARROW + DOT + GRADIENTS


def zigzag(count: int) -> str:
    return " ".join(f"{10 + 380 * index / (count - 1):.3f},{150 + (20 if index % 2 else -20)}" for index in range(count))


CASES = {
    "the reviewer's: 2003 vertices with a marker on each": f'<polyline points="{zigzag(2003)}" fill="none" stroke="#000" marker-mid="url(#d)"/>',
    "more marker copies than are drawn, on many lines": "".join(
        f'<polyline points="{zigzag(30)}" fill="none" stroke="#000" marker-mid="url(#d)" transform="translate(0 {index})"/>' for index in range(80)),
    "a native arrow": '<line x1="10" y1="50" x2="200" y2="50" stroke="#000" stroke-width="2" marker-end="url(#a)"/>',
    "an arrow on a line without a stroke": '<line x1="10" y1="50" x2="200" y2="50" marker-end="url(#a)"/>',
    "a marker on a shape that is not drawn": '<path d="" stroke="#000" marker-end="url(#a)"/><rect width="10" height="10"/>',
    "a marked line with a title of its own": '<line x1="10" y1="50" x2="200" y2="50" stroke="#000" marker-end="url(#a)"><title>my arrow</title></line>',
    "a gradient on an outline of many points (a metafile picture)": f'<polygon points="{zigzag(900)}" fill="url(#g)"/>',
    "a gradient on a marked outline of many points": f'<polyline points="{zigzag(900)}" fill="url(#r)" stroke="url(#g)" marker-end="url(#a)"/>',
    "a gradient fill and outline": '<rect x="10" y="10" width="100" height="50" fill="url(#g)" stroke="url(#r)" stroke-width="5"><title>box</title></rect>',
    "a gradient through use": '<defs><rect id="t" width="100" height="50" fill="url(#g)"/></defs><use href="#t" x="20" y="20"/><use href="#t" x="20" y="120"/>',
    "a gradient under a clip path, a mask and a filter": (
        '<defs><clipPath id="c"><rect width="50" height="50" fill="url(#g)"/></clipPath><mask id="m"><rect width="50" height="50" fill="url(#g)"/></mask>'
        '<filter id="f"><feGaussianBlur stdDeviation="2"/></filter></defs>'
        '<rect width="100" height="100" fill="url(#g)" clip-path="url(#c)"/><rect x="150" width="100" height="100" fill="url(#g)" mask="url(#m)"/>'
        '<rect y="150" width="100" height="100" fill="url(#r)" filter="url(#f)"/>'),
    "a gradient in a pattern and in a marker": (
        '<defs><pattern id="p" width="10" height="10" patternUnits="userSpaceOnUse"><rect width="5" height="5" fill="url(#g)"/></pattern>'
        '<marker id="gm" markerWidth="6" markerHeight="6" refX="3" refY="3"><rect width="6" height="6" fill="url(#g)"/></marker></defs>'
        '<rect width="100" height="100" fill="url(#p)"/><line x1="10" y1="150" x2="200" y2="150" stroke="#000" marker-end="url(#gm)"/>'),
    "a gradient on text": '<text x="10" y="100" font-size="60" fill="url(#g)" stroke="url(#r)">Gradient</text>',
    "a rotated text": '<text x="100" y="100" font-size="20" transform="rotate(30 100 100)">turned</text><text x="50" y="200" rotate="45">ab</text>',
    "a gradient on an image and a group": '<g fill="url(#g)"><image href="data:image/png;base64,AAAA" width="10" height="10" fill="url(#g)"/><circle cx="50" cy="50" r="20"/></g>',
    "a turned text inside a text (a case of the fuzzer: its tag came out as characters)": (
        '<text x="10" y="50" font-size="10">Old Florida<g transform="rotate(-15 80 94)"><text x="80" y="84" font-size="8">RAILROAD</text></g></text>'),
    "a title that looks like a tag": '<rect width="10" height="10" fill="url(#g)"><title>s2p-pt:7 s2p-mk:3</title></rect><line x2="50" stroke="#000"><title>s2p-rot:1:2:3</title></line>',
}


def leaks(pptx: Path) -> List[str]:
    """The parts of a package that contain an internal tag."""
    with zipfile.ZipFile(pptx) as package:
        return [name for name in package.namelist() if b"s2p-" in package.read(name)]


@pytest.mark.parametrize("name", sorted(CASES))
def test_no_internal_tag_is_left_in_the_package(name: str, converter: Converter, tmp_path: Path) -> None:
    result = converter.convert_text(svg_document(CASES[name], defs=DEFS), tmp_path / "out.pptx")
    assert result.ok, result.error_message
    assert leaks(tmp_path / "out.pptx") == []


def test_no_internal_tag_in_any_development_file(converter: Converter, tmp_path: Path) -> None:
    files = sorted(path for corpus in CORPORA for path in (corpus / "svg").glob("*.svg"))
    assert len(files) == 50
    leaking = {}
    for index, path in enumerate(files):
        target = tmp_path / f"{index}.pptx"
        result = converter.convert_file(path, target)
        assert result.ok, (path.name, result.error_message)
        if leaks(target):
            leaking[path.name] = leaks(target)
        target.unlink()
    assert leaking == {}


def test_no_internal_tag_and_no_internal_error_in_mutated_corpus_files(converter: Converter, tmp_path: Path) -> None:
    """The first 150 cases of the fuzzer's default run (``python -m acceptance.fuzz``, seed 20261211)."""
    files = seeds(CORPORA)
    leaking, failed = {}, {}
    for index in range(150):
        source, target = tmp_path / "in.svg", tmp_path / "out.pptx"
        source.write_bytes(case_bytes(files, 20261211, index))
        result = converter.convert_file(source, target)
        if result.ok and leaks(target):
            leaking[index] = leaks(target)
        if result.error_code is ErrorCode.CONVERSION_FAILED:
            failed[index] = result.error_message
        target.unlink(missing_ok=True)
    assert leaking == {} and failed == {}


PAINT_ATTRIBUTES = ("fill", "stroke", "fill-opacity", "stroke-opacity", "opacity", "stroke-width", "stroke-dasharray", "stroke-dashoffset", "stroke-linecap",
                    "stroke-miterlimit", "marker-start", "marker-mid", "marker-end", "fill-rule", "paint-order", "color", "display", "visibility",
                    "x1", "y1", "x2", "y2", "cx", "cy", "r", "fx", "fy", "fr", "gradientTransform", "gradientUnits", "spreadMethod", "href", "offset",
                    "stop-color", "stop-opacity", "markerWidth", "markerHeight", "refX", "refY", "orient", "markerUnits", "viewBox", "overflow",
                    "preserveAspectRatio", "transform", "d", "points", "pathLength", "vector-effect", "style")
PAINT_VALUES = (*NASTY_VALUES, "url(#g)", "url(#r)", "url(#a)", "url(#d)", "url(#g) red", "context-stroke", "context-fill", "1e-200", "1e200", "-1e-320",
                "0 0", "0", "0%", "auto", "auto-start-reverse", "90", "userSpaceOnUse", "objectBoundingBox", "strokeWidth", "reflect", "repeat",
                "evenodd", "stroke fill", "hidden", "collapse", "visible", "none", "non-scaling-stroke", "scale(1e-200)", "scale(1e200) rotate(45)",
                "matrix(1 0 0 0 0 0)", "skewX(90)", "0 0 0 0", "0 0 1e-300 1", "Highlight", "transparent", "#0000", "fill:url(#g);opacity:0",
                "M0 0L100 100L100 0L0 100Z M50 0L50 100", "0,0 100,100 100,0 0,100")
PAINT_BODY = ('<g id="k" stroke="#000"><rect id="b" x="10" y="10" width="100" height="50" fill="url(#g)" stroke="url(#r)" stroke-width="4"/>'
              '<circle cx="200" cy="60" r="40" fill="url(#r)" fill-opacity="0.5"/>'
              '<path d="M10 150 L100 150 L100 200 L50 120 Z" fill="url(#g)" stroke-dasharray="4 2" marker-start="url(#d)" marker-mid="url(#d)" marker-end="url(#a)"/>'
              '<line x1="150" y1="150" x2="300" y2="200" stroke="url(#g)" stroke-width="3" marker-end="url(#a)" marker-start="url(#a)"/>'
              '<polyline points="150,220 200,260 250,220 300,260" fill="none" marker-mid="url(#a)"/><use href="#b" y="200"/>'
              '<text x="10" y="290" font-size="20" fill="url(#g)">paint</text></g>')


def test_hostile_paint_values_end_no_conversion_and_leave_no_tag(inprocess_converter: Converter, tmp_path: Path) -> None:
    """400 documents, each the paint-rich body with one to three paint attributes of random elements set to hostile values."""
    from lxml import etree  # noqa: PLC0415

    rng = Random(20261212)
    failed, leaking = {}, {}
    for index in range(400):
        root = etree.fromstring(svg_document(PAINT_BODY, defs=DEFS).encode())
        nodes = [node for node in root.iter() if isinstance(node.tag, str)]
        chosen = []
        for _ in range(rng.randint(1, 3)):
            node, name, value = rng.choice(nodes), rng.choice(PAINT_ATTRIBUTES), rng.choice(PAINT_VALUES)
            value = "".join(character for character in value if character.isprintable() or character in "\t\n")
            node.set(name, value)
            chosen.append((node.tag.rpartition("}")[2], name, value[:40]))
        target = tmp_path / "out.pptx"
        result = inprocess_converter.convert_text(etree.tostring(root, encoding="unicode"), target)
        if result.error_code in (ErrorCode.CONVERSION_FAILED, ErrorCode.TIMEOUT, ErrorCode.OUT_OF_MEMORY):
            failed[index] = (chosen, result.error_message)
        elif result.ok and leaks(target):
            leaking[index] = chosen
        target.unlink(missing_ok=True)
    assert failed == {} and leaking == {}

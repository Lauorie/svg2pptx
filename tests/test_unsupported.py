"""Unsupported-feature reporting: detectors run on the parsed SVG, results reach the warnings and the stats."""
from __future__ import annotations

from collections.abc import Callable

import pytest
from lxml import etree

from conftest import EMU, A, frame, shapes, slide_root, svg_document
from svgpptx import ConversionWarning, unsupported

SVG = "{http://www.w3.org/2000/svg}"
RECT = '<rect x="10" y="20" width="50" height="30" fill="#336699"/>'
TURBULENCE = '<filter id="t"><feTurbulence baseFrequency="0.05"/></filter>'


def has(name: str) -> Callable[[etree._Element], bool]:
    return lambda root: root.find(f".//{SVG}{name}") is not None


def test_registry_ships_empty_until_a_row_is_proven_unsupported() -> None:
    assert dict(unsupported.DETECTORS) == {}
    root = etree.fromstring(svg_document(RECT, defs=TURBULENCE).encode())
    assert unsupported.find_unsupported(root) == ()


def test_ids_are_sorted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(unsupported, "DETECTORS", {"z.last": has("rect"), "a.first": has("rect"), "m.absent": has("mask")})
    root = etree.fromstring(svg_document(RECT).encode())
    assert unsupported.find_unsupported(root) == ("a.first", "z.last")


def test_conversion_without_unsupported_features_reports_none(converter, tmp_path) -> None:
    result = converter.convert_text(svg_document(RECT), tmp_path / "o.pptx")
    assert result.ok
    assert result.stats["unsupported"] == []
    assert ConversionWarning.UNSUPPORTED_FEATURE not in result.warnings
    assert result.to_record()["unsupported"] == []


def test_detected_feature_is_reported_and_the_rest_is_converted(converter, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(unsupported, "DETECTORS", {"filters.feTurbulence": has("feTurbulence")})
    target = tmp_path / "o.pptx"
    result = converter.convert_text(svg_document(RECT, defs=TURBULENCE), target)
    assert result.ok
    assert ConversionWarning.UNSUPPORTED_FEATURE in result.warnings
    assert result.stats["unsupported"] == ["filters.feTurbulence"]
    assert result.to_record()["warnings"] == ["unsupported_feature"]
    (rect,) = shapes(slide_root(target))
    assert frame(rect) == (10 * EMU, 20 * EMU, 50 * EMU, 30 * EMU)
    assert rect.find(f".//{A}solidFill/{A}srgbClr").get("val") == "336699"


def test_detectors_see_the_document_before_any_rewrite(converter, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The CSS step turns style attributes into presentation attributes; a detector must still see them."""
    monkeypatch.setattr(unsupported, "DETECTORS", {"css.style-attribute": lambda root: any(e.get("style") for e in root.iter())})
    result = converter.convert_text(svg_document('<rect width="5" height="5" style="fill:#ff0000"/>'), tmp_path / "o.pptx")
    assert result.ok and result.stats["unsupported"] == ["css.style-attribute"]

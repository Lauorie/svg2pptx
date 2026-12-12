"""The documentation names every statistic, error code and warning a caller can meet (R11).

The README carries the tables of error codes and warnings; ``docs/reference.md`` carries them too, with every statistic.
"""
from __future__ import annotations

from pathlib import Path

from svgpptx import ConversionWarning, Converter, ErrorCode

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
REFERENCE = (ROOT / "docs" / "reference.md").read_text(encoding="utf-8")
SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="5" height="5"/><text x="1" y="9" font-size="3">a</text></svg>'


def test_every_statistic_of_a_result_is_named(converter: Converter, tmp_path: Path) -> None:
    result = converter.convert_text(SVG, tmp_path / "out.pptx")
    assert result.ok and len(result.stats) > 30
    assert [key for key in result.stats if f"`{key}`" not in REFERENCE] == []


def test_every_error_code_and_warning_has_a_row() -> None:
    for document in (README, REFERENCE):
        assert [code.value for code in ErrorCode if f"| `{code.value}` |" not in document] == []
        assert [warning.value for warning in ConversionWarning if f"| `{warning.value}` |" not in document] == []


def test_a_warning_that_no_longer_exists_has_no_row() -> None:
    assert "| `external_fonts_dropped` |" not in README and "| `external_fonts_dropped` |" not in REFERENCE

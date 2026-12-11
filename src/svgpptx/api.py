"""The public interface: build one ``Converter`` and call it once per SVG.

    from svgpptx import Converter
    converter = Converter()
    result = converter.convert_file(Path("figure.svg"), Path("out/figure.pptx"))
    if not result.ok:
        log.error("%s: %s", result.error_code, result.error_message)

Converting never raises for a bad input: every outcome is a ``ConversionResult``.
A converter may be shared between threads; conversions then run one at a time.
"""
from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Optional, Tuple

from svg2ooxml.common.boundary_types import DEFAULT_MAX_XML_BYTES
from svg2ooxml.core.pptx_exporter import SvgToPptxExporter

from .bitmaps import BitmapConfig
from .lenient import InvalidSvgError
from .external_resources import private_font_cache
from .package import read_slide, repair_package, summarize
from .complexity import TooComplexError
from .canvas import NothingToDrawError
from .nesting import NestingTooDeepError
from .prepare import PrepareStats, prepare_svg
from .slide_fixes import PROBE_SVG, ConverterQuirks, detect_quirks

logger = logging.getLogger(__name__)

POLICY_OVERRIDES: Mapping[str, Mapping[str, Any]] = MappingProxyType({
    # With Pillow installed the default normalisation drops the alpha channel of embedded bitmaps.
    "image": {"colorspace_normalization": "skip"},
    # The default simplification refits any path of 16+ segments with a 1-1.5px tolerance, which wrecks
    # small icons, and snaps near-matches to preset shapes within 2px. Keep the geometry as drawn.
    "geometry": {"simplify_paths": False, "detect_preset_shapes": False},
})


class ErrorCode(str, Enum):
    """Why a conversion produced no PPTX."""

    INPUT_NOT_FOUND = "input_not_found"        # the SVG file is missing or unreadable
    INPUT_TOO_LARGE = "input_too_large"        # larger than ``ConverterConfig.max_svg_bytes``
    NOT_UTF8 = "not_utf8"                      # the SVG file is not UTF-8 text
    INVALID_SVG = "invalid_svg"                # not an SVG document at all
    EMPTY_SVG = "empty_svg"                    # nothing to draw: empty, truncated, or only definitions
    TOO_COMPLEX = "too_complex"                # more shapes than can be converted in reasonable time (see ``complexity``)
    NESTING_TOO_DEEP = "nesting_too_deep"      # elements nest too deeply (see ``nesting``): over 2000 levels, or over 200 that cannot be merged
    OUTPUT_NOT_WRITABLE = "output_not_writable"  # the target directory cannot be created or written
    CONVERSION_FAILED = "conversion_failed"    # the converter itself failed; see the message


class ConversionWarning(str, Enum):
    """Things worth telling the user about a PPTX that was produced."""

    XML_RECOVERED = "xml_recovered"                      # the SVG was not well-formed and was parsed leniently
    EXTERNAL_IMAGES_DROPPED = "external_images_dropped"  # images given by path/URL instead of embedded were removed
    UNREADABLE_BITMAPS = "unreadable_bitmaps"            # embedded bitmaps whose data is corrupt
    INVALID_GEOMETRY = "invalid_geometry"                # invalid shape/path/transform values: part of the drawing was dropped or left untransformed
    EXTERNAL_FONTS_DROPPED = "external_fonts_dropped"    # web fonts / @import style sheets are never downloaded: their text uses another font
    UNSUPPORTED_FEATURE = "unsupported_feature"          # the SVG uses features the converter cannot draw; see stats["unsupported"]


@dataclass(frozen=True)
class ConverterConfig:
    """Settings of a ``Converter``."""

    pixels_per_unit: float = 3.0   # embedded bitmap pixels kept per SVG user unit of display size
    jpeg_quality: int = 90         # quality of re-encoded JPEG bitmaps
    max_svg_bytes: int = 256 * 1024 * 1024  # larger inputs are refused


@dataclass(frozen=True)
class ConversionResult:
    """The outcome of converting one SVG."""

    name: str
    target: str
    ok: bool
    seconds: float
    source: Optional[str] = None
    error_code: Optional[ErrorCode] = None
    error_message: Optional[str] = None
    warnings: Tuple[ConversionWarning, ...] = ()
    stats: Mapping[str, Any] = field(default_factory=dict)

    def to_record(self) -> Dict[str, Any]:
        """A flat, JSON-serialisable record of the result."""
        return {
            "name": self.name, "source": self.source, "target": self.target, "ok": self.ok, "seconds": self.seconds,
            "error_code": self.error_code.value if self.error_code else None, "error_message": self.error_message,
            "warnings": [warning.value for warning in self.warnings], **self.stats,
        }


class _Failure(Exception):
    """A conversion that ends with an error code."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


def _warnings(stats: PrepareStats) -> Tuple[ConversionWarning, ...]:
    """The warnings a prepared SVG gives rise to."""
    found: List[ConversionWarning] = []
    if stats.xml_recovered:
        found.append(ConversionWarning.XML_RECOVERED)
    if stats.bitmaps.external_dropped:
        found.append(ConversionWarning.EXTERNAL_IMAGES_DROPPED)
    if stats.bitmaps.unreadable:
        found.append(ConversionWarning.UNREADABLE_BITMAPS)
    if stats.paths_truncated or stats.shapes_invalid or stats.transforms_ignored or stats.numbers_invalid:
        found.append(ConversionWarning.INVALID_GEOMETRY)
    if stats.external_dropped:
        found.append(ConversionWarning.EXTERNAL_FONTS_DROPPED)
    if stats.unsupported:
        found.append(ConversionWarning.UNSUPPORTED_FEATURE)
    return tuple(found)


class Converter:
    """Converts SVG documents to single-slide editable PPTX files."""

    def __init__(self, config: Optional[ConverterConfig] = None) -> None:
        self._config = config or ConverterConfig()
        self._bitmaps = BitmapConfig(pixels_per_unit=self._config.pixels_per_unit, jpeg_quality=self._config.jpeg_quality)
        self._lock = threading.Lock()
        self._exporter = SvgToPptxExporter()
        self._quirks = self._probe()

    @property
    def quirks(self) -> ConverterQuirks:
        """The defects found in the installed svg2ooxml (all True for 0.8.2)."""
        return self._quirks

    def _probe(self) -> ConverterQuirks:
        """Convert a probe SVG and see which defects the installed converter has."""
        with tempfile.TemporaryDirectory(prefix="svgpptx_probe_") as folder:
            probe = Path(folder) / "probe.pptx"
            self._exporter.convert_string(PROBE_SVG, probe)
            return detect_quirks(read_slide(probe))

    def convert_file(self, svg: Path, target: Path) -> ConversionResult:
        """Convert an SVG file (UTF-8) to ``target``; the record is named after the file."""
        started = time.monotonic()
        name, source = svg.stem, str(svg)
        try:
            try:
                data = svg.read_bytes()
            except OSError as error:
                raise _Failure(ErrorCode.INPUT_NOT_FOUND, f"cannot read {svg}: {error}") from error
            self._check_size(len(data))
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError as error:
                raise _Failure(ErrorCode.NOT_UTF8, f"{svg} is not UTF-8 text: {error}") from error
        except _Failure as failure:
            return self._failed(name, source, target, started, failure)
        return self._run(text, target, name, source, started)

    def convert_text(self, svg_text: str, target: Path, name: Optional[str] = None) -> ConversionResult:
        """Convert SVG markup to ``target``; ``name`` (default: the target's stem) labels the record."""
        started = time.monotonic()
        label = name or target.stem
        try:
            self._check_size(len(svg_text.encode("utf-8")))
        except _Failure as failure:
            return self._failed(label, None, target, started, failure)
        return self._run(svg_text, target, label, None, started)

    def _check_size(self, size: int) -> None:
        if size > self._config.max_svg_bytes:
            raise _Failure(ErrorCode.INPUT_TOO_LARGE,
                           f"the SVG is {size} bytes, over the limit of {self._config.max_svg_bytes}")

    def _failed(self, name: str, source: Optional[str], target: Path, started: float, failure: _Failure) -> ConversionResult:
        logger.error("%s FAILED [%s] %s", name, failure.code.value, failure)
        return ConversionResult(name=name, source=source, target=str(target), ok=False,
                                seconds=round(time.monotonic() - started, 2),
                                error_code=failure.code, error_message=str(failure)[:500])

    def _run(self, svg_text: str, target: Path, name: str, source: Optional[str], started: float) -> ConversionResult:
        try:
            with self._lock:  # svg2ooxml's exporter is not known to be thread-safe
                stats, warnings = self._convert(svg_text, target, source or name)
        except _Failure as failure:
            return self._failed(name, source, target, started, failure)
        seconds = round(time.monotonic() - started, 2)
        logger.info("%s ok %.1fs shapes=%d pictures=%d text=%d", name, seconds,
                    stats["shapes"], stats["pictures"], stats["text_shapes"])
        return ConversionResult(name=name, source=source, target=str(target), ok=True, seconds=seconds,
                                warnings=warnings, stats=MappingProxyType(stats))

    def _convert(self, svg_text: str, target: Path, label: str) -> Tuple[Dict[str, Any], Tuple[ConversionWarning, ...]]:
        """Prepare, convert, repair and check one SVG; the target appears only when all of it worked."""
        if not svg_text.strip():
            raise _Failure(ErrorCode.EMPTY_SVG, "the SVG is empty")
        try:
            prepared, prepare_stats = prepare_svg(svg_text, self._bitmaps)
        except InvalidSvgError as error:
            raise _Failure(ErrorCode.INVALID_SVG, str(error)) from error
        except TooComplexError as error:
            raise _Failure(ErrorCode.TOO_COMPLEX, str(error)) from error
        except NothingToDrawError as error:
            raise _Failure(ErrorCode.EMPTY_SVG, str(error)) from error
        except NestingTooDeepError as error:
            raise _Failure(ErrorCode.NESTING_TOO_DEEP, str(error)) from error
        except Exception as error:  # noqa: BLE001 - whatever a hostile document triggers must become a result
            raise _Failure(ErrorCode.CONVERSION_FAILED, f"preparing the SVG failed: {error!r}") from error
        if len(prepared) > DEFAULT_MAX_XML_BYTES // 4 and len(prepared.encode("utf-8")) > DEFAULT_MAX_XML_BYTES:
            raise _Failure(ErrorCode.INPUT_TOO_LARGE, f"the SVG is over {DEFAULT_MAX_XML_BYTES} bytes once its bitmaps are shrunk; "
                                                      "svg2ooxml refuses documents that large")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=f".{target.stem}.", suffix=".partial.pptx")
            os.close(handle)
        except OSError as error:
            raise _Failure(ErrorCode.OUTPUT_NOT_WRITABLE, f"cannot write to {target.parent}: {error}") from error
        partial = Path(temporary)
        try:
            with private_font_cache():  # svg2ooxml caches embedded fonts under ~/.cache otherwise
                self._exporter.convert_string(prepared, partial, source_path=label, policy_overrides=dict(POLICY_OVERRIDES))
            repairs = repair_package(partial, self._quirks, prepare_stats.text_plans)
            summary = summarize(partial)
            if summary.shapes == 0:
                raise _Failure(ErrorCode.EMPTY_SVG, "the SVG has nothing to draw (empty, truncated or only definitions)")
            os.chmod(partial, 0o666 & ~_umask())  # mkstemp creates the file private to the owner
            partial.replace(target)
        except _Failure:
            raise
        except OSError as error:
            raise _Failure(ErrorCode.OUTPUT_NOT_WRITABLE, f"cannot write {target}: {error}") from error
        except Exception as error:  # noqa: BLE001 - svg2ooxml raises many kinds of errors; all become a result
            raise _Failure(ErrorCode.CONVERSION_FAILED, repr(error)) from error
        finally:
            for leftover in (partial, partial.with_suffix(".trace.json"), partial.with_name(partial.name + ".repair")):
                leftover.unlink(missing_ok=True)  # the trace is svg2ooxml's debug output, written beside its file
        bitmaps = asdict(prepare_stats.bitmaps)
        stats: Dict[str, Any] = {
            "svg_bytes": prepare_stats.bytes_before, "prepared_bytes": prepare_stats.bytes_after,
            "pptx_bytes": target.stat().st_size,
            "images": bitmaps["images"], "images_cropped": bitmaps["cropped"], "images_shrunk": bitmaps["shrunk"],
            "image_uses_inlined": bitmaps["uses_inlined"], "images_baked": bitmaps["baked"],
            "images_external_dropped": bitmaps["external_dropped"], "images_unreadable": bitmaps["unreadable"],
            "css_styled": prepare_stats.css_styled, "markers_inherited": prepare_stats.markers_inherited,
            "texts_split": prepare_stats.texts_split, "texts_rotation_tagged": prepare_stats.texts_rotated,
            "script_runs_marked": prepare_stats.script_runs, "xml_recovered": prepare_stats.xml_recovered,
            "unsupported": list(prepare_stats.unsupported),
            "shapes_removed": prepare_stats.shapes_removed, "paths_truncated": prepare_stats.paths_truncated,
            "geometry_rewritten": prepare_stats.geometry_rewritten, "rects_as_paths": prepare_stats.rects_as_paths,
            "transforms_rewritten": prepare_stats.transforms_rewritten, "transforms_ignored": prepare_stats.transforms_ignored,
            "external_fonts_dropped": prepare_stats.external_dropped, "groups_collapsed": prepare_stats.groups_collapsed, "numbers_invalid": prepare_stats.numbers_invalid,
            "numbers_clamped": prepare_stats.numbers_clamped, "canvas_scaled": prepare_stats.canvas_scaled, "dashes_dropped": prepare_stats.dashes_dropped, "values_clamped": repairs.values_clamped, "shapes_invalid": prepare_stats.shapes_invalid, "unsupported_check_errors": prepare_stats.unsupported_check_errors,
            "root_rels_added": repairs.root_rels_added, **asdict(repairs.slides), **asdict(summary),
        }
        return stats, _warnings(prepare_stats)


def _umask() -> int:
    """The process umask (reading it requires setting it)."""
    current = os.umask(0)
    os.umask(current)
    return current

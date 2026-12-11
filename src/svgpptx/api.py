"""The public interface: build one ``Converter`` and call it once per SVG.

    from svgpptx import Converter
    converter = Converter()
    result = converter.convert_file(Path("figure.svg"), Path("out/figure.pptx"))
    if not result.ok:
        log.error("%s: %s", result.error_code, result.error_message)

Converting never raises for a bad input: every outcome is a ``ConversionResult``. Each conversion runs in a
worker process under a time and a memory limit (``isolation``); a converter may be shared between threads, and
as many conversions run at once as it has workers. Call ``close()`` (or use ``with``) to stop the workers.
"""
from __future__ import annotations

import logging
import os
import secrets
import threading
import time
import weakref
from pathlib import Path
from types import MappingProxyType, TracebackType
from typing import Any, Dict, Iterable, Optional, Type

from .config import ConverterConfig, IsolationConfig
from .engine import Engine, side_files
from .isolation import IsolationUnavailableError, WorkerPool
from .limits import Limits
from .precheck import markup_bytes, read_chunks
from .results import ConversionResult, ConversionWarning, ErrorCode, Failure
from .slide_fixes import ConverterQuirks

__all__ = ["ConversionResult", "ConversionWarning", "Converter", "ConverterConfig", "ErrorCode", "IsolationConfig",
           "IsolationUnavailableError", "Limits"]
logger = logging.getLogger(__name__)


class Converter:
    """Converts SVG documents to single-slide editable PPTX files."""

    def __init__(self, config: Optional[ConverterConfig] = None) -> None:
        """Start the conversion workers (or, with isolation switched off, load the converter into this process).

        Raises:
            IsolationUnavailableError: When the workers cannot be started with their limits in force.
        """
        self._config = config or ConverterConfig()
        self._umask = _umask()
        self._lock = threading.Lock()
        self._engine: Optional[Engine] = None
        self._pool: Optional[WorkerPool] = None
        if self._config.isolation.enabled:
            self._pool = WorkerPool(self._config)
            self._quirks = ConverterQuirks(**self._pool.quirks)
            self._finalizer = weakref.finalize(self, self._pool.close)
        else:
            logger.warning("process isolation is switched off: conversions run in this process without time or memory limits")
            self._engine = Engine(self._config)
            self._quirks = self._engine.quirks

    def __enter__(self) -> "Converter":
        return self

    def __exit__(self, kind: Optional[Type[BaseException]], error: Optional[BaseException], trace: Optional[TracebackType]) -> None:
        self.close()

    def close(self) -> None:
        """Stop the worker processes and remove their temporary directories; later conversions fail."""
        if self._pool is not None:
            self._finalizer()

    @property
    def quirks(self) -> ConverterQuirks:
        """The defects found in the installed svg2ooxml (all True for 0.8.2)."""
        return self._quirks

    def worker_pids(self) -> tuple[int, ...]:
        """The process ids of the conversion workers (empty without isolation)."""
        return tuple(self._pool.pids()) if self._pool is not None else ()

    def convert_file(self, svg: Path, target: Path) -> ConversionResult:
        """Convert an SVG file (UTF-8) to ``target``; the record is named after the file."""
        started = time.monotonic()
        name, source = svg.stem, str(svg)
        try:
            try:
                self._check_size(svg.stat().st_size)
                self._check_markup(read_chunks(svg))
                data = svg.read_bytes() if self._pool is None else None
            except OSError as error:
                raise Failure(ErrorCode.INPUT_NOT_FOUND, f"cannot read {svg}: {error}") from error
        except Failure as failure:
            return self._failed(name, source, target, started, failure.outcome())
        return self._run(data, os.path.abspath(svg), target, name, source, started)

    def convert_text(self, svg_text: str, target: Path, name: Optional[str] = None) -> ConversionResult:
        """Convert SVG markup to ``target``; ``name`` (default: the target's stem) labels the record."""
        started = time.monotonic()
        label = name or target.stem
        try:
            self._check_size(len(svg_text))  # characters never outnumber bytes: no copy is made of an oversized text
            try:
                data = svg_text.encode("utf-8")
            except UnicodeEncodeError as error:
                raise Failure(ErrorCode.NOT_UTF8, f"the SVG text cannot be written as UTF-8: {error}") from error
            self._check_size(len(data))
            self._check_markup((data,))
        except Failure as failure:
            return self._failed(label, None, target, started, failure.outcome())
        return self._run(data, None, target, label, None, started)

    def _check_size(self, size: int) -> None:
        if size > self._config.max_svg_bytes:
            raise Failure(ErrorCode.INPUT_TOO_LARGE, f"the SVG is {size} bytes, over the limit of {self._config.max_svg_bytes}")

    def _check_markup(self, chunks: Iterable[bytes]) -> None:
        """Refuse a document with more markup than any drawing needs, before anything parses it (``precheck``)."""
        limit = self._config.limits.max_markup_bytes
        if markup_bytes(chunks, limit) > limit:
            raise Failure(ErrorCode.INPUT_TOO_LARGE, f"the SVG has more than {limit} bytes of markup (not counting embedded "
                                                     "data: URIs); no drawing needs that much")

    def _failed(self, name: str, source: Optional[str], target: Path, started: float, outcome: Dict[str, Any]) -> ConversionResult:
        code = ErrorCode(outcome["code"])
        logger.error("%s FAILED [%s] %s", name, code.value, outcome["message"])
        return ConversionResult(name=name, source=source, target=str(target), ok=False,
                                seconds=round(time.monotonic() - started, 2), error_code=code,
                                error_message=str(outcome["message"])[:500])

    def _run(self, data: Optional[bytes], path: Optional[str], target: Path, name: str, source: Optional[str],
             started: float) -> ConversionResult:
        """Convert ``data`` (or the file at ``path``) beside the target and move the finished package into place."""
        place = Path(os.path.abspath(target))  # a worker has its own working directory
        partial = place.with_name(f".{place.stem}.{secrets.token_hex(8)}.partial.pptx")
        label = source or name
        try:
            if self._pool is not None:
                job = {"partial": str(partial), "label": label, **({"source": path} if data is None else {})}
                outcome = self._pool.run(job, data)
            else:
                assert self._engine is not None and data is not None
                with self._lock:  # svg2ooxml's exporter is not known to be thread-safe
                    outcome = self._engine.convert(data, partial, label)
            if outcome["ok"]:
                try:
                    os.chmod(partial, 0o666 & ~self._umask)  # the package is created private to the owner
                    partial.replace(place)
                except OSError as error:
                    outcome = Failure(ErrorCode.OUTPUT_NOT_WRITABLE, f"cannot write {target}: {error}").outcome()
        finally:
            for leftover in side_files(partial):  # also what a killed worker left beside the target
                try:
                    leftover.unlink(missing_ok=True)
                except OSError:
                    logger.warning("cannot remove %s", leftover)
        if not outcome["ok"]:
            return self._failed(name, source, target, started, outcome)
        stats = outcome["stats"]
        seconds = round(time.monotonic() - started, 2)
        logger.info("%s ok %.1fs shapes=%d pictures=%d text=%d", name, seconds,
                    stats["shapes"], stats["pictures"], stats["text_shapes"])
        return ConversionResult(name=name, source=source, target=str(target), ok=True, seconds=seconds,
                                warnings=tuple(ConversionWarning(value) for value in outcome["warnings"]),
                                stats=MappingProxyType(dict(stats)))


def _umask() -> int:
    """The process umask (reading it requires setting it)."""
    current = os.umask(0)
    os.umask(current)
    return current

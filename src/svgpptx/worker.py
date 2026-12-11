"""The worker process of ``isolation``: converts the documents its parent sends, under limits it cannot lift.

Started as ``python -m svgpptx.worker``. The parent writes one JSON line with the settings, then one JSON line per
job; the worker answers with JSON lines on what was its standard output: ``{"ready": ...}`` once, then for every
job any number of ``{"log": ...}`` and one ``{"result": ...}``. Only plain JSON crosses the boundary.

Limits (Linux): after the libraries are loaded and the probe is converted, ``RLIMIT_DATA`` is set to the data
size reached plus the memory allowance, so the kernel refuses any further growth (``RLIMIT_AS`` would not do: the
libraries reserve about 700 MB of address space they never touch); an alarm timer kills the process shortly after
the deadline of a job even if the parent is gone; core dumps are off. The parent additionally watches the clock
and the resident memory and kills the process itself (``isolation``).
"""
from __future__ import annotations

import json
import logging
import mmap
import os
import resource
import shutil
import signal
import sys
from dataclasses import asdict
from pathlib import Path
from typing import IO, Any, Dict, Optional

from .results import ErrorCode, Failure

FOLDER_PREFIX = "svgpptx_worker_"  # the private temporary folder the parent gives every worker (``isolation.Worker``)

PROBE_EXTRA = 1024 * 1024  # the test mapping is this much larger than the allowance


def data_bytes() -> int:
    """The size of this process's private writable memory, which is what ``RLIMIT_DATA`` limits (``VmData``), in bytes."""
    for line in Path("/proc/self/status").read_text(encoding="ascii").splitlines():
        if line.startswith("VmData:"):
            return int(line.split()[1]) * 1024
    raise RuntimeError("/proc/self/status has no VmData")


def apply_memory_limit(allowance: int) -> int:
    """Forbid this process to grow its data by more than ``allowance`` bytes from now on. Returns the limit set.

    Raises:
        RuntimeError: When the limit cannot be set or the kernel does not enforce it on anonymous memory.
    """
    limit = data_bytes() + allowance
    try:
        resource.setrlimit(resource.RLIMIT_DATA, (limit, limit))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ValueError, OSError) as error:
        raise RuntimeError(f"cannot set the memory limit: {error}") from error
    try:  # a mapping larger than the whole allowance must be refused (kernels before 4.7 only limited the heap)
        probe = mmap.mmap(-1, allowance + PROBE_EXTRA, flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
    except (OSError, MemoryError):
        return limit
    probe.close()
    raise RuntimeError("the kernel does not enforce RLIMIT_DATA on anonymous memory")


class _Relay(logging.Handler):
    """Sends log records to the parent as JSON lines."""

    def __init__(self, channel: IO[str]) -> None:
        super().__init__()
        self._channel = channel

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = record.getMessage()
            if record.exc_info:
                text += "\n" + logging.Formatter().formatException(record.exc_info)
            send(self._channel, {"log": {"name": record.name, "level": record.levelno, "message": text[:4000]}})
        except Exception:  # noqa: BLE001 - logging must never end a conversion
            self.handleError(record)


def send(channel: IO[str], message: Dict[str, Any]) -> None:
    """Write one message to the parent."""
    channel.write(json.dumps(message) + "\n")
    channel.flush()


def _run_job(engine: Any, job: Dict[str, Any], deadline: float) -> Dict[str, Any]:
    """Convert one document; the alarm ends the process if it is still at it after ``deadline`` seconds."""
    logging.disable(int(job.get("log_disable", 0)))
    logging.getLogger().setLevel(int(job.get("log_level", logging.WARNING)))
    signal.setitimer(signal.ITIMER_REAL, deadline)
    try:
        try:
            data = Path(job["source"]).read_bytes()
        except OSError as error:
            return Failure(ErrorCode.INPUT_NOT_FOUND, f"cannot read {job['label']}: {error}").outcome()
        outcome: Dict[str, Any] = engine.convert(data, Path(job["partial"]), job["label"])
        return outcome
    except MemoryError:
        return Failure(ErrorCode.OUT_OF_MEMORY, "the conversion ran out of memory").outcome()
    except Exception as error:  # noqa: BLE001 - the engine catches its own; this is the last line before the process dies
        return Failure(ErrorCode.CONVERSION_FAILED, repr(error)).outcome()
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def main(stdin: Optional[IO[str]] = None) -> None:
    """Serve conversions until the parent closes the pipe."""
    source = stdin or sys.stdin
    channel = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())  # whatever a library prints must not corrupt the protocol
    sys.stdout = sys.stderr  # and reaches the parent's log line by line
    signal.signal(signal.SIGALRM, signal.SIG_DFL)  # the default action ends the process without needing the interpreter
    try:
        settings = json.loads(source.readline())
        root = logging.getLogger()
        root.handlers[:] = [_Relay(channel)]
        root.setLevel(logging.WARNING)
        from .config import ConverterConfig  # noqa: PLC0415 - a failing import must reach the parent as a message
        from .engine import Engine  # noqa: PLC0415
        config = ConverterConfig.from_json(settings["config"])
        engine = Engine(config)
        limit = apply_memory_limit(config.isolation.memory_bytes)
    except Exception as error:  # noqa: BLE001 - the parent must learn why its worker cannot serve
        send(channel, {"fatal": f"{type(error).__name__}: {error}"})
        raise SystemExit(1) from error
    send(channel, {"ready": {"pid": os.getpid(), "quirks": asdict(engine.quirks), "data_limit": limit}})
    deadline = config.isolation.deadline_seconds + config.isolation.kill_grace_seconds
    for line in source:
        job = json.loads(line)
        outcome = _run_job(engine, job, deadline)
        send(channel, {"result": outcome, "id": job["id"]})
        if outcome.get("code") == "out_of_memory":
            break  # what state the libraries are in after a failed allocation is unknown: the parent starts a new worker
    _remove_own_folder()


def _remove_own_folder() -> None:
    """Remove this worker's private temporary folder on the way out: if the parent was killed, nobody else will."""
    folder = Path(os.environ.get("TMPDIR", ""))
    if folder.name.startswith(FOLDER_PREFIX) and folder.is_dir():
        os.chdir("/")
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    main()

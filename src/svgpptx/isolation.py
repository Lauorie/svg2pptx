"""Run every conversion in a child process that is killed when it takes too long or too much memory.

One broken or hostile document must not hang, exhaust or slow the service for everybody else, and no count of
shapes or bytes can promise that for a third-party converter. So the conversion itself happens in one of a few
pre-started worker processes (``worker``), and this module is the parent's side:

* time: the parent waits for the answer until the deadline, then kills the worker's process group;
* memory: while it waits it reads the worker's resident memory from ``/proc/<pid>/statm`` every few
  milliseconds and kills it above the allowance (what the user means by memory); the worker also lives under an
  ``RLIMIT_DATA`` the kernel enforces at once, for an allocation too sudden to be seen by polling;
* a killed or dead worker is replaced at once (the new one warms up in the background) and its temporary
  directory is removed; the caller gets ``timeout`` / ``out_of_memory`` / ``conversion_failed``.

Linux only: without ``/proc`` and ``resource`` the limits cannot be applied and ``WorkerPool`` refuses to start.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import queue
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .config import ConverterConfig
from .results import ErrorCode, Failure
from .worker import FOLDER_PREFIX

logger = logging.getLogger(__name__)
PAGE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
RELAYED_LOGGERS = ("", "svgpptx", "svg2ooxml")
STDERR_TAIL = 2000


class IsolationUnavailableError(RuntimeError):
    """The worker processes cannot be started with their limits in force."""


class _WorkerDied(Exception):
    """The worker process ended without answering."""


def _memory(pid: int) -> Tuple[int, int]:
    """(resident, data) bytes of a process; zeros when it is gone."""
    try:
        fields = Path(f"/proc/{pid}/statm").read_text(encoding="ascii").split()
    except OSError:
        return 0, 0
    return int(fields[1]) * PAGE, int(fields[5]) * PAGE


def _relay_level() -> int:
    """The lowest level at which any of the loggers the worker feeds would emit."""
    return min(logging.getLogger(name).getEffectiveLevel() for name in RELAYED_LOGGERS)


class Worker:
    """One child process and its private temporary directory; used by one thread at a time."""

    def __init__(self, config: ConverterConfig, number: int) -> None:
        self._isolation = config.isolation
        self.number = number
        self.folder = Path(tempfile.mkdtemp(prefix=FOLDER_PREFIX))
        self.ready: Optional[Dict[str, Any]] = None
        self._buffer = b""
        self._stderr: List[str] = []
        self._poll = select.poll()
        package_parent = str(Path(__file__).resolve().parents[1])
        environment = {**os.environ, "TMPDIR": str(self.folder), "PYTHONDONTWRITEBYTECODE": "1",
                       "PYTHONPATH": os.pathsep.join([package_parent, *(entry for entry in sys.path if entry)])}
        try:
            self._process = subprocess.Popen(  # noqa: S603 - our own module, no shell
                [self._isolation.python or sys.executable, "-m", "svgpptx.worker"], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environment, cwd=self.folder, start_new_session=True)
        except OSError:
            shutil.rmtree(self.folder, ignore_errors=True)
            raise
        if self._process.stdout is not None:
            self._poll.register(self._process.stdout.fileno(), select.POLLIN)  # poll, not select: descriptors above 1023 work
        self._reader = threading.Thread(target=self._drain_stderr, name=f"svgpptx-worker-{number}-stderr", daemon=True)
        self._reader.start()
        with contextlib.suppress(_WorkerDied):  # reported when the ready message is awaited
            self._write({"config": config.to_json()})

    @property
    def pid(self) -> int:
        """The process id of the worker."""
        return self._process.pid

    def alive(self) -> bool:
        """Whether the process is still running."""
        return self._process.poll() is None

    def _drain_stderr(self) -> None:
        """Pass what the worker (or a library in it) prints on to the log; keep the end for error messages."""
        stream = self._process.stderr
        if stream is None:
            return
        for raw in iter(stream.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                self._stderr = [*self._stderr[-20:], line]
                logger.warning("worker %d (pid %d): %s", self.number, self.pid, line)

    def _write(self, message: Dict[str, Any]) -> None:
        stream = self._process.stdin
        try:
            if stream is None:
                raise BrokenPipeError
            stream.write(json.dumps(message).encode("utf-8") + b"\n")
            stream.flush()
        except (BrokenPipeError, ValueError, OSError) as error:
            raise _WorkerDied(str(error)) from error

    def _next(self, wait: float) -> Optional[Dict[str, Any]]:
        """The next message of the worker, None when none arrives within ``wait`` seconds.

        Raises:
            _WorkerDied: When the worker closed its end (it is gone).
        """
        stream = self._process.stdout
        if stream is None:
            raise _WorkerDied("no pipe")
        while b"\n" not in self._buffer:
            if not self._poll.poll(max(wait, 0.0) * 1000.0):
                return None
            chunk = os.read(stream.fileno(), 65536)
            if not chunk:
                raise _WorkerDied("the worker closed its pipe")
            self._buffer += chunk
        line, self._buffer = self._buffer.split(b"\n", 1)
        try:
            message = json.loads(line)
        except ValueError as error:
            raise _WorkerDied(f"unreadable answer: {line[:80]!r}") from error
        if not isinstance(message, dict):
            raise _WorkerDied("unreadable answer")
        return message

    def wait_ready(self, deadline: float) -> Dict[str, Any]:
        """Wait until the worker has loaded its libraries and set its limits (at most until ``deadline``, monotonic).

        Raises:
            IsolationUnavailableError: When the worker does not come up, or cannot apply its limits.
        """
        while self.ready is None:
            try:
                message = self._next(min(1.0, deadline - time.monotonic()))
            except _WorkerDied as error:
                self._process.wait()
                self._reader.join(timeout=2.0)
                raise IsolationUnavailableError(f"a conversion worker did not start (exit {self._process.returncode}): "
                                                f"{' | '.join(self._stderr)[-STDERR_TAIL:] or error}") from error
            if message is None:
                if time.monotonic() >= deadline:
                    raise IsolationUnavailableError("a conversion worker was not ready in time")
                continue
            if "fatal" in message:
                raise IsolationUnavailableError(f"a conversion worker cannot apply its limits: {message['fatal']}")
            if "log" in message:
                _relay(message["log"])
            self.ready = message.get("ready")
        return self.ready

    def run(self, job: Dict[str, Any], data: Optional[bytes] = None) -> Tuple[Dict[str, Any], bool]:
        """Have the worker convert one document. Returns the outcome and whether the worker can be used again.

        Args:
            job: ``id``, ``partial``, ``label`` and, unless ``data`` is given, the ``source`` path.
            data: The document itself; it is handed over as a file in the worker's own directory.

        Raises:
            _WorkerDied: When the worker was already gone and never got the job.
        """
        started = time.monotonic()
        limit, deadline = self._isolation.memory_bytes, self._isolation.deadline_seconds
        if data is not None:
            job = {**job, "source": str(self.folder / "input.svg")}
            (self.folder / "input.svg").write_bytes(data)
        self._write({**job, "log_level": _relay_level(), "log_disable": logging.root.manager.disable})
        peak_data, next_check = 0, 0.0
        while True:
            elapsed = time.monotonic() - started
            if elapsed >= deadline:
                self.kill()
                return Failure(ErrorCode.TIMEOUT, f"the conversion took more than {deadline:g} seconds and was stopped").outcome(), False
            if elapsed >= next_check:
                next_check = elapsed + self._isolation.poll_seconds
                resident, held = _memory(self.pid)
                peak_data = max(peak_data, held)
                if resident > limit:
                    self.kill()
                    return Failure(ErrorCode.OUT_OF_MEMORY, f"the conversion needed more than {limit // 2**20} MiB of memory "
                                                            "and was stopped").outcome(), False
            try:
                message = self._next(min(deadline - elapsed, self._isolation.poll_seconds))
            except _WorkerDied:
                return self._died(time.monotonic() - started, peak_data), False
            if message is None:
                continue
            if "log" in message:
                _relay(message["log"])
            elif message.get("id") == job["id"] and isinstance(message.get("result"), dict):
                resident, held = _memory(self.pid)
                baseline = int((self.ready or {}).get("data_limit", limit)) - limit
                reusable = (message["result"].get("code") != ErrorCode.OUT_OF_MEMORY.value
                            and max(resident, held - baseline) <= self._isolation.recycle_bytes)
                return message["result"], reusable

    def _died(self, elapsed: float, peak_data: int) -> Dict[str, Any]:
        """The outcome for a worker that ended without an answer: why is told from how it ended."""
        self.kill()
        status = self._process.returncode
        allowance, deadline = self._isolation.memory_bytes, self._isolation.deadline_seconds
        data_limit = int((self.ready or {}).get("data_limit", 0))
        if status == -signal.SIGALRM or elapsed >= deadline:
            return Failure(ErrorCode.TIMEOUT, f"the conversion took more than {deadline:g} seconds and was stopped").outcome()
        if data_limit and peak_data >= data_limit - allowance // 5:
            return Failure(ErrorCode.OUT_OF_MEMORY, f"the conversion needed more than {allowance // 2**20} MiB of memory "
                                                    "and its process died").outcome()
        return Failure(ErrorCode.CONVERSION_FAILED, f"the conversion process died (exit status {status}): "
                                                    f"{' | '.join(self._stderr[-3:])[-300:]}").outcome()

    def clear_folder(self) -> None:
        """Remove whatever a conversion left in the worker's temporary directory."""
        for item in os.scandir(self.folder):
            if item.is_dir(follow_symlinks=False):
                shutil.rmtree(item.path, ignore_errors=True)
            else:
                Path(item.path).unlink(missing_ok=True)

    def kill(self) -> None:
        """End the process (and anything it started) and wait for it."""
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(self._process.pid, signal.SIGKILL)
        self._process.wait()

    def destroy(self) -> None:
        """Kill the worker, close its pipes and remove its temporary directory."""
        self.kill()
        for stream in (self._process.stdin, self._process.stdout):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass
        self._reader.join(timeout=2.0)
        if self._process.stderr is not None:
            self._process.stderr.close()
        shutil.rmtree(self.folder, ignore_errors=True)


def _relay(record: Dict[str, Any]) -> None:
    """Hand a worker's log record to the logger of the same name in this process."""
    target = logging.getLogger(str(record.get("name") or __name__))
    level = int(record.get("level", logging.INFO))
    if target.isEnabledFor(level):
        target.handle(logging.makeLogRecord({"name": target.name, "levelno": level, "levelname": logging.getLevelName(level),
                                             "msg": str(record.get("message", ""))}))


class WorkerPool:
    """A fixed number of workers shared by any number of threads."""

    def __init__(self, config: ConverterConfig) -> None:
        """Start the workers and wait until all are ready.

        Raises:
            IsolationUnavailableError: When the platform cannot apply the limits or a worker does not start.
        """
        if not sys.platform.startswith("linux") or not Path("/proc/self/statm").is_file():
            raise IsolationUnavailableError("process isolation needs Linux (/proc and resource limits); on another system "
                                            "pass IsolationConfig(enabled=False) and accept conversions without limits")
        self._config = config
        self._owner = os.getpid()
        self._lock = threading.Lock()
        self._closed = False
        self._numbers = 0
        self._workers: Set[Worker] = set()
        self._idle: "queue.Queue[Optional[Worker]]" = queue.Queue()
        self._jobs = 0
        try:
            started = [self._spawn() for _ in range(config.isolation.workers)]
            deadline = time.monotonic() + config.isolation.startup_seconds
            for worker in started:
                worker.wait_ready(deadline)
                self._idle.put(worker)
        except (IsolationUnavailableError, OSError) as error:
            self.close()
            raise IsolationUnavailableError(str(error)) from error
        self.quirks: Dict[str, Any] = dict((started[0].ready or {}).get("quirks", {}))

    def _spawn(self) -> Worker:
        with self._lock:
            if self._closed:
                raise IsolationUnavailableError("the converter is closed")
            self._numbers += 1
            worker = Worker(self._config, self._numbers)
            self._workers.add(worker)
        return worker

    def _retire(self, worker: Worker) -> None:
        with self._lock:
            self._workers.discard(worker)
        worker.destroy()

    def pids(self) -> List[int]:
        """The process ids of the workers alive now."""
        with self._lock:
            return sorted(worker.pid for worker in self._workers if worker.alive())

    def run(self, job: Dict[str, Any], data: Optional[bytes] = None) -> Dict[str, Any]:
        """Convert one document in a worker; blocks while all workers are busy. Never raises for a bad document.

        Args:
            job: ``partial`` and ``label``, and the ``source`` path unless ``data`` is given.
            data: The document itself when it is not a file.
        """
        if os.getpid() != self._owner:
            return Failure(ErrorCode.CONVERSION_FAILED, "this Converter was created in another process (before a fork); "
                                                        "create one Converter per process").outcome()
        worker = self._idle.get()  # None: a slot whose worker could not be replaced yet
        if self._closed:
            self._idle.put(worker)
            return Failure(ErrorCode.CONVERSION_FAILED, "the converter is closed").outcome()
        with self._lock:
            self._jobs += 1
            job = {**job, "id": self._jobs}
        reusable = False
        outcome = Failure(ErrorCode.CONVERSION_FAILED, "no conversion process available").outcome()
        try:
            for _ in range(2):  # a worker that died while idle is replaced and the job tried once more
                try:
                    if worker is None or not worker.alive():
                        if worker is not None:
                            self._retire(worker)
                        worker = None
                        worker = self._spawn()
                    worker.wait_ready(time.monotonic() + self._config.isolation.startup_seconds)  # a replacement may still be warming up
                    outcome, reusable = worker.run(job, data)
                    break
                except (IsolationUnavailableError, OSError) as error:
                    outcome = Failure(ErrorCode.CONVERSION_FAILED, f"no conversion process available: {error}").outcome()
                    break
                except _WorkerDied:
                    continue
            return outcome
        finally:
            self._release(worker, reusable)

    def _release(self, worker: Optional[Worker], reusable: bool) -> None:
        """Give the slot back: with the same worker, or with a new one that warms up while nobody waits for it."""
        if worker is not None and reusable and not self._closed:
            worker.clear_folder()
            self._idle.put(worker)
            return
        if worker is not None:
            self._retire(worker)
        replacement: Optional[Worker] = None
        if not self._closed:
            try:
                replacement = self._spawn()
            except (OSError, IsolationUnavailableError) as error:
                logger.error("cannot start a replacement conversion worker: %s", error)
        self._idle.put(replacement)

    def close(self) -> None:
        """Kill every worker and remove their temporary directories; conversions under way end as failed."""
        with self._lock:
            self._closed = True
            workers = list(self._workers)
            self._workers.clear()
        if os.getpid() != self._owner:
            return  # a forked copy must not kill its parent's workers
        for worker in workers:
            worker.destroy()
        for _ in range(len(workers) + 1):
            self._idle.put(None)  # wake whoever waits for a worker

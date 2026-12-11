"""Settings of a ``Converter``; plain frozen dataclasses that also travel to the worker processes as JSON."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Mapping, Optional

from .limits import Limits


@dataclass(frozen=True)
class IsolationConfig:
    """How conversions are kept from harming the process that asks for them (see ``isolation``).

    Every conversion runs in one of ``workers`` pre-started child processes. A conversion that runs longer than
    ``deadline_seconds`` or needs more memory than ``memory_bytes`` is killed with its process, the caller gets
    ``ErrorCode.TIMEOUT`` / ``ErrorCode.OUT_OF_MEMORY``, and a fresh process takes its place. The defaults leave
    the slowest and the hungriest real document more than five times their need (measured over the 50 development
    files: 2.6 s; 256 MB in a fresh worker, 310 MB in one that has converted the others before).
    """

    enabled: bool = True              # False converts inside the calling process, one at a time and WITHOUT limits
    workers: int = 2                  # child processes, which is also how many conversions run at the same time
    deadline_seconds: float = 30.0    # wall-clock limit of one conversion
    memory_bytes: int = 2048 * 1024 * 1024   # resident memory one conversion's process may reach
    recycle_bytes: int = 384 * 1024 * 1024   # a worker still holding more than this after a conversion is replaced
    startup_seconds: float = 120.0    # a worker that is not ready (libraries loaded, probe converted) by then failed to start
    poll_seconds: float = 0.05        # how often the memory of a busy worker is read
    kill_grace_seconds: float = 5.0   # a worker kills itself this long after the deadline should its parent be gone
    python: Optional[str] = None      # the interpreter of the workers; None is ``sys.executable``

    def __post_init__(self) -> None:
        if self.workers < 1 or self.deadline_seconds <= 0 or self.memory_bytes <= 0 or self.poll_seconds <= 0:
            raise ValueError("workers, deadline_seconds, memory_bytes and poll_seconds must be positive")


@dataclass(frozen=True)
class ConverterConfig:
    """Settings of a ``Converter``."""

    pixels_per_unit: float = 3.0   # embedded bitmap pixels kept per SVG user unit of display size
    jpeg_quality: int = 90         # quality of re-encoded JPEG bitmaps
    max_svg_bytes: int = 64 * 1024 * 1024  # larger inputs are refused unread (the largest development file is 44.9 MB of bitmaps)
    isolation: IsolationConfig = field(default_factory=IsolationConfig)
    limits: Limits = field(default_factory=Limits)   # what a document may ask for (see ``limits``)

    def to_json(self) -> Dict[str, Any]:
        """The settings as plain JSON-able values."""
        return asdict(self)

    @classmethod
    def from_json(cls, values: Mapping[str, Any]) -> "ConverterConfig":
        """The settings ``to_json`` wrote."""
        plain = dict(values)
        isolation = IsolationConfig(**plain.pop("isolation"))
        limits = Limits(**plain.pop("limits"))
        return cls(isolation=isolation, limits=limits, **plain)

"""Look at the bytes of an SVG before anything parses them: is there more markup than any drawing needs?

A file is mostly ``data:`` URIs (embedded bitmaps and fonts; the largest development file is 44.9 MB with 27 KB of
markup) or it is hostile: 50 MB of ``<g><rect/></g>`` took 1.7 GB to parse before it was refused. So the bytes
outside ``data:`` URIs are counted while the file streams by, a megabyte at a time and without building the
document, and a file over ``Limits.max_markup_bytes`` is refused before the parser sees it.

A ``data:`` URI is taken to run from ``data:`` to the next quote, parenthesis or angle bracket (base64 holds none
of them), wherever it stands; text that only looks like one is still bounded afterwards by the character and
element counts of ``complexity``.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, Iterator

CHUNK = 1024 * 1024
START = b"data:"
END = re.compile(rb"[\"'()<>]")


def markup_bytes(chunks: Iterable[bytes], limit: int) -> int:
    """The number of bytes outside ``data:`` URIs; counting stops once it is over ``limit``.

    Args:
        chunks: The document in pieces of any size, in order.
        limit: The count beyond which the exact number no longer matters.
    """
    count, inside, carry = 0, False, b""
    for chunk in chunks:
        buffer = carry + chunk
        carry, position = b"", 0
        while position < len(buffer):
            if inside:
                end = END.search(buffer, position)
                if end is None:
                    position = len(buffer)
                    break
                inside, position = False, end.start()
                continue
            start = buffer.find(START, position)
            if start < 0:
                keep = min(len(START) - 1, len(buffer) - position)  # the start of a ``data:`` cut by the chunk boundary
                count += len(buffer) - position - keep
                carry = buffer[len(buffer) - keep:] if keep else b""
                position = len(buffer)
                break
            count += start + len(START) - position
            inside, position = True, start + len(START)
        if count > limit:
            return count
    return count + len(carry)


def read_chunks(path: Path) -> Iterator[bytes]:
    """The bytes of a file, a megabyte at a time."""
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(CHUNK)
            if not chunk:
                return
            yield chunk

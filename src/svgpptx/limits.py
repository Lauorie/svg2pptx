"""Every bound on what one document may ask of the converter, in one place.

The time and memory limits of ``isolation`` stop whatever gets through; these bounds refuse the common shapes of an
oversized or hostile document at once and with a reason (``too_complex``, ``nesting_too_deep``, ``input_too_large``).
Each is at least five times the largest value found in the 50 development files (a test in
``tests/test_robustness_limits.py`` recomputes them), and each keeps svg2ooxml's worst accepted case within seconds.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Limits:
    """Bounds on one SVG document; each comment gives the largest development file and what svg2ooxml does at the bound."""

    # the file itself (checked on the bytes, before anything is parsed)
    max_markup_bytes: int = 4 * 1024 * 1024   # bytes outside ``data:`` URIs; largest 70.6 KB (59x)
    # embedded bitmaps, from their headers, before any is decoded (``bitmap_budget``)
    # decoding takes 12 ms and, for the one bitmap being decoded, 4.4 MB a megapixel (measured to 177 megapixels)
    max_image_pixels: int = 100_000_000      # width x height of one bitmap; largest 4.2 megapixels (24x); 1.2 s and 490 MB at the bound
    max_document_pixels: int = 1_000_000_000  # of all bitmaps together; largest 24.1 megapixels (41x; 60 pictures of 2048 x 1152 are 142); 12 s at the bound
    # counted on the parsed document, every ``<use>`` expanded
    max_elements: int = 300_000        # elements of any kind; largest 809 (370x)
    max_drawn: int = 4000              # shapes, texts and images drawn, before and after preparation; largest 782 (5.1x)
    max_path_cost: int = 100_000       # coordinate pairs of all outlines (drawn or not), those of curves and arcs five times; largest 6,571 (15.2x); 2 s
    max_text_runs: int = 4000          # tspans and listed positions of all texts (each may become a text box); largest 355 (11x)
    max_text_runs_per_text: int = 2000  # the same for one text; largest 11 (180x); 2,000 take 2.6 s
    max_text_characters: int = 1_000_000  # characters of all text content; largest 8,563 (116x)
    max_style_work: int = 3_000_000    # style rules times elements (the cascade is resolved rule by element); largest 9,708 (309x); 2 s
    max_inlined_elements: int = 50_000  # elements copied to write texts drawn through ``<use>`` as plain texts; largest 0
    # what a shape refers to, counted once for every shape that refers to it
    max_stops: int = 500               # colour stops one gradient ends up with, through ``href`` too; largest 7 (71x)
    max_stop_work: int = 10_000        # stops of all gradients, plus those behind every fill and stroke; largest 125 (80x); 1.2 s
    max_paint_servers: int = 400       # gradients and patterns defined (svg2ooxml is quadratic in them: 1,000 take 3.7 s)
    max_reference_work: int = 16_000   # shapes inside the clip paths, masks, patterns and markers behind every shape; largest 51 (313x); 3 s
    max_filter_work: int = 3000        # filter primitives behind every filtered element, a blur weighted by its radius
    max_dashes: int = 3000             # dashes of one stroke; a denser pattern is drawn solid; largest 558 (5.4x)
    # nesting
    max_parse_depth: int = 2000        # elements; lxml itself stops at 2048; largest 5
    max_depth: int = 200               # elements left after merging wrappers; svg2ooxml drops content from about 255 on
    keep_group_depth: int = 12         # groups nested this deep or less stay PowerPoint groups when the work allows; largest 4
    max_nesting_work: int = 2 ** 17    # shapes and groups, each times 2**(groups around it); largest 7,352 (17.8x); 0.1 to 3 s by kind of shape
    # svg2ooxml compares every pair of shapes in a group: more than ``max_siblings`` are put into groups of ``sibling_chunk``
    max_siblings: int = 1000           # largest group of the development files: 186 shapes (the file with 782 shapes has no group over 186)
    sibling_chunk: int = 250           # 3,990 shapes in one group take 10 s, in groups of 250 they take 2.3 s


DEFAULT_LIMITS = Limits()

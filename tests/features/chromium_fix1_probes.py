"""Chromium observations behind text fix round 1 (review findings T1-T14), kept reproducible like ``chromium_text_probes``.

Each probe is ``(name, svg body, expected)``; ``tests/test_chromium_probes.py`` lays them out again in headless
Chromium. Positions are per code point as ``SVGTextContentElement`` reports them; a code point that is not drawn
(off the end of a path) reports 0.
"""
from __future__ import annotations

from typing import List

from features.chromium_text_probes import TextProbe

T = 'y="50" font-size="20" font-family="Arial"'
E_ACUTE, FAMILY, SMILE, SCRIPT_A, JAMO, THAI = "e&#x301;", "&#x1F468;&#x200D;&#x1F469;&#x200D;&#x1F467;", "&#x263A;&#xFE0F;", "&#x1D4D0;", "&#x1112;&#x1161;&#x11AB;", "&#xE01;&#xE34;&#xE48;"

# --- T2: every chunk takes the anchor of the element that holds its first character ---------------------------
ANCHOR_PER_TSPAN = f'<text x="10" {T}><tspan x="200" text-anchor="middle">Title</tspan><tspan x="10" dy="30">left line</tspan></text>'
ANCHOR_LIST = f'<text x="10 200" {T} text-anchor="middle">ABC</text>'
ANCHOR_MIXED = f'<text {T}><tspan x="100" text-anchor="end">ab</tspan><tspan x="200 300" text-anchor="middle">cd</tspan></text>'
ANCHOR_TAIL = f'<text {T} text-anchor="end">a<tspan x="200" text-anchor="middle">cd</tspan>e<tspan x="300">f</tspan></text>'
# --- T9: positions count code points; a cluster keeps the position of its first one ----------------------------
ACCENT_X = f'<text x="20 60 100" {T}>{E_ACUTE}ab</text>'
ACCENT_DX = f'<text dx="0 10 20 30" {T}>{E_ACUTE}ab</text>'
ACCENT_DY = f'<text x="20" dy="0 3 4 5" {T}>{E_ACUTE}ab</text>'
SELECTOR_X = f'<text x="20 60 100 140" {T}>a{SMILE}bc</text>'
SURROGATE_X = f'<text x="20 60 100 140" {T}>a{SCRIPT_A}bc</text>'
THAI_X = f'<text x="20 60 100 140 180" {T}>a{THAI}bc</text>'
# --- T14: one rule for x / y / dy lists ---------------------------------------------------------------------------
Y_LIST = f'<text x="20" y="50 60 70" font-size="20" font-family="Arial">abc</text>'
Y_FAR = f'<text x="20" y="50 90" font-size="20" font-family="Arial">abc</text>'
DY_FAR = f'<text x="20" dy="0 10 20 30" {T}>abcd</text>'
Y_MIDDLE = f'<text x="100" y="50 60 70" font-size="20" font-family="Arial" text-anchor="middle">abc</text>'

FIX1_PROBES: List[TextProbe] = [
    ("anchor per tspan", ANCHOR_PER_TSPAN, {"x": [181.48, 192.95, 197.38, 202.95, 207.38, 10, 14.44, 25.56, 31.11, 36.67, 42.23, 46.67, 51.11, 62.23],
                                           "right": 218.52, "y": [50.0] * 5 + [80.0] * 9}),
    ("anchor with an x list", ANCHOR_LIST, {"x": [3.33, 186.1, 199.43], "right": 213.9}),
    ("anchors of two tspans", ANCHOR_MIXED, {"x": [77.75, 88.86, 195.0, 294.44], "end": [88.88, 100.0, 205.0, 305.56]}),
    ("anchor of the chunk's first element", ANCHOR_TAIL, {"x": [-11.12, 183.88, 193.88, 205.0, 294.44], "end": [0.0, 193.88, 205.0, 216.12, 300.0]}),
    ("accent keeps to its letter (x)", ACCENT_X, {"x": [20.0, 20.0, 100.0, 111.11]}),
    ("accent's dx goes to the next letter", ACCENT_DX, {"x": [0.0, 0.0, 41.12, 82.25]}),
    ("accent's dy goes to the next letter", ACCENT_DY, {"y": [50.0, 50.0, 57.0, 62.0]}),
    ("variation selector keeps to its symbol", SELECTOR_X, {"x": [20.0, 60.0, 60.0, 140.0, 151.11]}),
    ("positions count code points, not UTF-16 units", SURROGATE_X, {"x": [20.0, 60.0, 60.0, 100.0, 140.0]}),
    ("Thai marks keep to their consonant", THAI_X, {"x": [20.0, 60.0, 60.0, 60.0, 180.0, 191.11]}),
    ("y list, start anchored: the pen runs on", Y_LIST, {"x": [20.0, 31.12, 42.25], "y": [50.0, 60.0, 70.0]}),
    ("y far away: the pen runs on", Y_FAR, {"x": [20.0, 31.12, 42.23], "y": [50.0, 90.0, 90.0]}),
    ("dy adds up", DY_FAR, {"x": [20.0, 31.12, 42.25, 52.25], "y": [50.0, 60.0, 80.0, 110.0]}),
    ("y list, middle anchored: only the first chunk is centred", Y_MIDDLE, {"x": [94.44, 105.56, 117.25], "y": [50.0, 60.0, 70.0]}),
]

# --- T1: text in a <symbol> drawn through <use width height>: (name, symbol attributes, text x y, use attributes, equivalent transform) ---
# Chromium paints each symbol form exactly where the equivalent transform on a group paints the same text
# (``painted``: the box of the ink at 400 x 300, the same for both); ``tests/test_chromium_probes.py`` re-renders both.
SYMBOLS = [
    ("viewBox scaled by the use", 'viewBox="0 0 100 50"', (10, 30), 'width="200" height="100"', (2.0, 2.0, 0.0, 0.0), (22, 37, 49, 60)),
    ("use x y", 'viewBox="0 0 100 50"', (10, 30), 'x="50" y="20" width="200" height="100"', (2.0, 2.0, 50.0, 20.0), (72, 57, 99, 80)),
    ("preserveAspectRatio none", 'viewBox="0 0 100 50" preserveAspectRatio="none"', (10, 30), 'width="200" height="200"', (2.0, 4.0, 0.0, 0.0), (22, 73, 49, 120)),
    ("xMidYMid meet by default", 'viewBox="0 0 100 50"', (10, 30), 'width="200" height="200"', (2.0, 2.0, 0.0, 50.0), (22, 87, 49, 110)),
    ("xMinYMax meet", 'viewBox="0 0 100 50" preserveAspectRatio="xMinYMax meet"', (10, 30), 'width="200" height="200"', (2.0, 2.0, 0.0, 100.0), (22, 137, 49, 160)),
    ("xMaxYMid slice", 'viewBox="0 0 100 50" preserveAspectRatio="xMaxYMid slice"', (60, 30), 'width="200" height="200"', (4.0, 4.0, -200.0, 0.0), (45, 73, 97, 120)),
    ("the symbol's own width and height", 'viewBox="0 0 100 50" width="50" height="25"', (10, 30), 'x="100" y="100"', (0.5, 0.5, 100.0, 100.0), (105, 110, 113, 115)),
    ("no size anywhere: the whole viewport", 'viewBox="0 0 100 50"', (10, 30), "", (4.0, 4.0, 0.0, 50.0), (45, 123, 97, 170)),
    ("viewBox with an origin", 'viewBox="-50 -25 100 50"', (-40, 5), 'x="10" width="200" height="100"', (2.0, 2.0, 110.0, 50.0), (32, 37, 59, 60)),
    ("symbol x y", 'viewBox="0 0 100 50" x="30" y="40"', (10, 30), 'width="200" height="100"', (2.0, 2.0, 30.0, 40.0), (52, 77, 79, 100)),
    ("no viewBox: only moved", "", (10, 30), 'x="5" width="200" height="100"', (1.0, 1.0, 5.0, 0.0), (15, 18, 30, 30)),
    ("percentage width and a transform on the use", 'viewBox="0 0 100 50"', (10, 30), 'width="50%" height="100" transform="translate(10 10)"', (2.0, 2.0, 10.0, 10.0), (32, 47, 59, 70)),
]
NESTED_SYMBOLS = ('<symbol id="in" viewBox="0 0 100 50"><text x="10" y="30" font-family="Arial">Hi</text></symbol>'
                  '<symbol id="s" viewBox="0 0 200 100"><use href="#in" x="20" y="10" width="100" height="50"/></symbol><use href="#s" width="400" height="200"/>')
NESTED_PAINTED = (62, 57, 89, 80)   # = scale(2) translate(20 10) on the text
CLIPPED_SYMBOL = '<symbol id="s" viewBox="0 0 100 50"><text x="110" y="30" font-family="Arial">Hi</text></symbol><use href="#s" width="200" height="100"/>'   # nothing painted
OVERFLOWING_SYMBOL = CLIPPED_SYMBOL.replace('viewBox="0 0 100 50"', 'viewBox="0 0 100 50" overflow="visible"')
OVERFLOW_PAINTED = (222, 37, 249, 60)


def symbol_body(attributes: str, at: tuple, use: str) -> str:
    """A symbol holding the text 'Hi' and the use that draws it."""
    return f'<symbol id="s" {attributes}><text x="{at[0]}" y="{at[1]}" font-family="Arial">Hi</text></symbol><use href="#s" {use}/>'


def group_body(at: tuple, matrix: tuple) -> str:
    """The same text under the transform the symbol's viewport amounts to."""
    return f'<g transform="translate({matrix[2]} {matrix[3]}) scale({matrix[0]} {matrix[1]})"><text x="{at[0]}" y="{at[1]}" font-family="Arial">Hi</text></g>'


VIEW = "0 0 400 300"
PAINTED_PROBES = [(f"symbol: {name}", symbol_body(attributes, at, use), VIEW, 400, painted) for name, attributes, at, use, _, painted in SYMBOLS]
PAINTED_PROBES += [(f"group: {name}", group_body(at, matrix), VIEW, 400, painted) for name, _, at, _, matrix, painted in SYMBOLS]
PAINTED_PROBES += [("nested symbols", NESTED_SYMBOLS, VIEW, 400, NESTED_PAINTED), ("symbol clips", CLIPPED_SYMBOL, VIEW, 400, None),
                   ("symbol overflow visible", OVERFLOWING_SYMBOL, VIEW, 400, OVERFLOW_PAINTED)]

# --- T3: a baseline-shift inside a shifted tspan adds to it ---------------------------------------------------------
NESTED_SHIFTS = [   # (inner markup after "A", y of A B C D in Chromium at y = 50, 20 px Arial)
    ('<tspan baseline-shift="5">B<tspan baseline-shift="5">C</tspan></tspan>D', [50.0, 45.0, 40.0, 50.0]),
    ('<tspan baseline-shift="super">B<tspan baseline-shift="super">C</tspan></tspan>D', [50.0, 39.0, 28.0, 50.0]),
    ('<tspan baseline-shift="50%" font-size="10">B<tspan baseline-shift="sub">C</tspan></tspan>D', [50.0, 45.0, 50.5, 50.0]),
    ('<tspan baseline-shift="5">B<tspan>C</tspan></tspan>D', [50.0, 45.0, 45.0, 50.0]),
    ('<tspan baseline-shift="5">B<tspan baseline-shift="-2">C<tspan baseline-shift="1">D</tspan></tspan></tspan>', [50.0, 45.0, 47.0, 46.0]),
]
FIX1_PROBES += [(f"nested baseline-shift #{index}", f'<text x="10" {T}>A{inner}</text>', {"y": ys}) for index, (inner, ys) in enumerate(NESTED_SHIFTS)]
FIX1_PROBES += [("baseline-shift on the text and on a tspan", f'<text x="10" {T} baseline-shift="5">A<tspan baseline-shift="5">B</tspan></text>', {"y": [45.0, 40.0]})]

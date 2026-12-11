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

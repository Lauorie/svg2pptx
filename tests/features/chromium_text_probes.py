"""The Chromium text-layout observations the text tests cite as ground truth, kept reproducible.

``python -m tests.features.chromium_text_probes`` (or ``tests/test_chromium_probes.py``) lays every probe out in
headless Chromium and compares what the SVG DOM reports for its first ``<text>`` with the values recorded here
(measured with the Liberation fonts Chromium substitutes for Arial and Times on the build machine).
A probe is ``(name, svg body, expected)``; ``expected`` maps a measurement name (see ``measure``) to its value.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Dict, List, Mapping, Sequence, Tuple

TextProbe = Tuple[str, str, Mapping[str, object]]
VIEW = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 400 300" width="400" height="300">{}</svg>'
_MEASURE_JS = """() => {
  const t = document.querySelector('text');
  if (!t || !t.getNumberOfChars) return {chars: 0, texts: 0, foreign: !!t};
  const n = t.getNumberOfChars(), x = [], y = [], end = [], top = [], bottom = [], rotation = [];
  for (let i = 0; i < n; i++) {
    const p = t.getStartPositionOfChar(i), q = t.getEndPositionOfChar(i), e = t.getExtentOfChar(i);
    x.push(p.x); y.push(p.y); end.push(q.x); top.push(e.y); bottom.push(e.y + e.height); rotation.push(t.getRotationOfChar(i));
  }
  let b = {x: 0, y: 0, width: 0, height: 0};
  try { b = t.getBBox(); } catch (error) {}
  const style = getComputedStyle(t);
  return {chars: n, x0: x[0], y0: y[0], x: x, y: y, end: end, top: top, bottom: bottom, rotation: rotation, left: b.x, right: b.x + b.width,
          box_top: b.y, box_bottom: b.y + b.height, length: n ? t.getComputedTextLength() : 0, size: parseFloat(style.fontSize),
          weight: style.fontWeight, style: style.fontStyle, family: style.fontFamily, caps: style.fontVariantCaps,
          decoration: style.textDecorationLine, spacing: style.letterSpacing, fill: style.fill, visibility: style.visibility,
          texts: document.querySelectorAll('text').length};
}"""


def measure(bodies: Sequence[str]) -> List[Dict[str, object]]:
    """What Chromium's SVG DOM reports for the first text of each body (wrapped in a 400 x 300 px document)."""
    from playwright.sync_api import sync_playwright  # noqa: PLC0415 - only needed when probing

    found: List[Dict[str, object]] = []
    with sync_playwright() as playwright, tempfile.TemporaryDirectory() as folder:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 400, "height": 300}, device_scale_factor=1)
            for index, body in enumerate(bodies):
                svg = Path(folder) / f"t{index}.svg"
                svg.write_text(body if body.lstrip().startswith("<svg") else VIEW.format(body), encoding="utf-8")
                page.goto(svg.as_uri())
                found.append(page.evaluate(_MEASURE_JS))
        finally:
            browser.close()
    return found


def _close(found: object, expected: object, tolerance: float) -> bool:
    if isinstance(expected, (list, tuple)):
        return isinstance(found, list) and len(found) == len(expected) and all(_close(f, e, tolerance) for f, e in zip(found, expected))
    if isinstance(expected, float) or (isinstance(expected, int) and isinstance(found, float)):
        return isinstance(found, (int, float)) and abs(found - expected) <= tolerance
    return found == expected


def differences(probes: Sequence[TextProbe], tolerance: float = 0.6) -> List[str]:
    """One line per recorded value that Chromium does not reproduce."""
    wrong = []
    for (name, _, expected), found in zip(probes, measure([probe[1] for probe in probes])):
        wrong += [f"{name}: {key} is {found.get(key)!r}, recorded {value!r}" for key, value in expected.items()
                  if not _close(found.get(key), value, tolerance)]
    return wrong


def text(attributes: str = "", content: str = "Abc", x: float = 10, y: float = 50, size: int = 20) -> str:
    """A one-line text element as the feature tests write it."""
    return f'<text x="{x:g}" y="{y:g}" font-size="{size}" {attributes}>{content}</text>'


# --- white space: (markup, the characters a browser lays out) -----------------------------------------
# Chromium's getNumberOfChars() counts the characters after white-space processing; each case reproduces its length.
WHITE_SPACE: List[Tuple[str, str]] = [
    (text("", "a <tspan>b</tspan> c"), "a b c"),
    (text("", "a<tspan> b </tspan>c"), "a b c"),
    (text("", "a <tspan> b </tspan> c"), "a b c"),
    (text("", "  a   b\n   c  "), "a b c"),
    (text("", "a\tb\n\n\tc"), "a b c"),
    (text("", "\n    Reasoning:\n    <tspan font-weight=\"bold\">Let me</tspan>\n    think\n  "), "Reasoning: Let me think"),
    (text("", 'Pre <tspan font-size="30">mid <tspan font-size="10">inner</tspan> back</tspan> post'), "Pre mid inner back post"),
    (text("", '<tspan>mid <tspan font-weight="bold">inner</tspan></tspan> post'), "mid inner post"),
    (text("", "a<tspan> </tspan><tspan> </tspan>b"), "a b"),
    (text("", "\n  <tspan>one</tspan>\n  <tspan>two</tspan>\n"), "one two"),
    (text("", "a<title>tip</title> <desc>d</desc> b"), "a b"),
    (text('xml:space="preserve"', "a   b\n   c  "), "a   b    c  "),
    (text('xml:space="preserve"', "  lead   trail  "), "  lead   trail  "),
    (text('xml:space="preserve"', "a\tb\nc"), "a b c"),
    (text('xml:space="preserve"', '  a<tspan xml:space="default">  b   c  </tspan>  d'), "  a b c   d"),
    (text("", '  a<tspan xml:space="preserve">  b   c  </tspan>  d'), "a  b   c   d"),
    (text('xml:space="default"', "  lead   trail  "), "lead trail"),
    (text('style="white-space:pre"', "a   b\n  c"), "a   b   c"),
    (text('style="white-space:pre-wrap"', "a   b  c"), "a   b  c"),
    (text('style="white-space:break-spaces"', "a   b  c"), "a   b  c"),
    (text('style="white-space:pre-line"', "a   b\n  c"), "a b c"),
    (text('style="white-space:nowrap"', "a   b  c"), "a b c"),
    (text('white-space="pre"', "a   b  c"), "a b c"),  # not a presentation attribute
    (text('xml:space="preserve" style="white-space:normal"', "a   b  c"), "a b c"),
    (text('style="white-space:pre"', 'a<tspan style="white-space:normal">  b  </tspan>  c'), "a b   c"),
    ('<style>.keep{white-space:pre}</style>' + text('class="keep"', "a   b"), "a   b"),
    # Chromium's style sheet for SVG sets white-space on every <text>, so a value on a group never reaches the text
    # (SVG 1.1 lets xml:space inherit; Chromium is the reference).
    ('<g style="white-space:pre">' + text("", "a   b") + "</g>", "a b"),
    ('<g xml:space="preserve">' + text("", " a   b ") + "</g>", "a b"),
    ('<g xml:space="preserve">' + text('xml:space="preserve"', " a   b ") + "</g>", " a   b "),
    (text("", "A   B   C"), "A   B   C"),
    (text("", "A  B C　D"), "A  B C　D"),
    (text("", "1 000"), "1 000"),
    (text('text-anchor="middle"', "  mid  "), "mid"),
    (text('text-anchor="end" xml:space="preserve"', "  end  "), "  end  "),
]

# --- letter spacing: (markup of "Abc def" in 20 px Arial, space Chromium adds after every character in px) -------------
ARIAL = 'font-family="Arial"'
NATURAL_X = [10, 23.33, 34.45, 44.45, 50.02, 61.14, 72.27]  # start of each character of "Abc def" without spacing


def spaced(attributes: str = "", wrapper: str = "@@") -> str:
    return wrapper.replace("@@", text(f"{ARIAL} {attributes}", "Abc def"))


LETTER_SPACING: List[Tuple[str, float]] = [
    (spaced(), 0.0), (spaced('letter-spacing="3"'), 3.0), (spaced('letter-spacing="2px"'), 2.0), (spaced('letter-spacing="-1"'), -1.0),
    (spaced('letter-spacing="0.1em"'), 2.0), (spaced('letter-spacing="10%"'), 2.0), (spaced('letter-spacing="2pt"'), 8 / 3),
    (spaced('letter-spacing="1mm"'), 96 / 25.4), (spaced('letter-spacing="0"'), 0.0), (spaced('letter-spacing="normal"'), 0.0),
    (spaced('letter-spacing="bogus"'), 0.0), (spaced('style="letter-spacing:2pt"'), 8 / 3),
    (spaced('class="wide"', "<style>.wide{letter-spacing:0.25em}</style>@@"), 5.0),
    (spaced("", '<g letter-spacing="3">@@</g>'), 3.0),
    (spaced("", '<g letter-spacing="0.5em" font-size="10">@@</g>'), 5.0),       # em of the group that declares it
    (spaced('letter-spacing="bogus"', '<g letter-spacing="3">@@</g>'), 3.0),    # an invalid value is no declaration
    (spaced('letter-spacing="inherit"', '<g letter-spacing="3">@@</g>'), 3.0),
    (spaced('letter-spacing="normal"', '<g letter-spacing="3">@@</g>'), 0.0),
    (spaced("", '<g style="letter-spacing:1.5px"><g>@@</g></g>'), 1.5),
]
# Runs with their own spacing: Ab (3) cd (0) ef (1em of 10 px) gh (3); the starts Chromium reports.
SPACING_PER_RUN = text(f'{ARIAL} letter-spacing="3"', 'Ab<tspan letter-spacing="0">cd</tspan><tspan letter-spacing="1em" font-size="10">ef</tspan>gh')
SPACING_PER_RUN_X = [10, 26.33, 40.47, 50.47, 61.59, 77.14, 89.94, 104.05]
# dx: a gap in front of a character; in front of the first one it moves the text. Starts of A, B, C, D (E).
DX_GAPS: List[Tuple[str, List[float]]] = [
    (text(ARIAL, 'AB<tspan dx="30">CD</tspan>'), [10, 23.33, 66.69, 81.13]),
    (text(ARIAL, 'AB<tspan dx="-5">CD</tspan><tspan dx="2em">E</tspan>'), [10, 23.33, 31.69, 46.13, 100.58]),
    (text(f'{ARIAL} text-anchor="middle"', 'AB<tspan dx="30">CD</tspan>', x=100), [57.21, 70.54, 113.9, 128.34]),
    (text(f'{ARIAL} text-anchor="middle"', '<tspan dx="30">AB</tspan>CD', x=100), [102.21, 115.54, 128.9, 143.34]),
    (text(f'{ARIAL} dx="5 10 15"', "ABCD"), [15, 38.34, 66.69, 81.13]),
]

# --- baselines: how far below its alphabetic position Chromium draws a text, in em, per kind of face ------------------
# (family, ascent in em, {dominant-baseline: em}); the values the converter uses are svgpptx.text_baseline.BASELINES.
BASELINE_FACES: List[Tuple[str, float, Dict[str, float]]] = [
    ("Arial", 0.9, {"middle": 0.264, "central": 0.35, "hanging": 0.72, "mathematical": 0.45, "text-before-edge": 0.9,
                    "text-after-edge": -0.2, "ideographic": -0.2}),
    ("Times New Roman", 0.9, {"middle": 0.223, "central": 0.35, "hanging": 0.72, "mathematical": 0.45, "text-before-edge": 0.9,
                              "text-after-edge": -0.2, "ideographic": -0.2}),
    ("Courier New", 0.85, {"middle": 0.264, "central": 0.275, "hanging": 0.68, "mathematical": 0.425, "text-before-edge": 0.85,
                           "text-after-edge": -0.3, "ideographic": -0.3}),
]
ALPHABETIC = ("auto", "alphabetic", "text-top", "text-bottom", "use-script", "no-change", "reset-size", "bogus")  # no shift
# Inline runs of "A<tspan ...>B</tspan>C" in 20 px Arial: (attributes of the tspan, rise of B in px, rise of C in px).
INLINE_RISES: List[Tuple[str, float, float]] = [
    ('alignment-baseline="hanging"', -14.4, 0), ('alignment-baseline="middle"', -5.28, 0), ('alignment-baseline="central"', -7, 0),
    ('alignment-baseline="text-before-edge"', -18, 0), ('alignment-baseline="text-after-edge"', 4, 0),
    ('alignment-baseline="mathematical"', -9, 0), ('alignment-baseline="baseline"', 0, 0),
    ('dominant-baseline="hanging"', -14.4, 0), ('dominant-baseline="central"', -7, 0),
    ('baseline-shift="0.5em"', 10, 0), ('baseline-shift="sub"', -11, 0), ('baseline-shift="super"', 11, 0),
    ('baseline-shift="5"', 5, 0), ('baseline-shift="-5"', -5, 0), ('baseline-shift="50%"', 10, 0), ('baseline-shift="-50%"', -10, 0),
    ('baseline-shift="sub" font-size="10"', -5.5, 0), ('baseline-shift="super" font-size="10"', 5.5, 0),
    ('baseline-shift="50%" font-size="10"', 5, 0), ('baseline-shift="0"', 0, 0), ('baseline-shift="baseline"', 0, 0),
    ('dy="-8"', 8, 8), ('dy="0.5em" font-size="10"', -5, -5), ('dy="5" baseline-shift="super"', 6, -5),
]


def inline(attributes: str) -> str:
    return text(ARIAL, f"A<tspan {attributes}>B</tspan>C")


def _tops(attributes: str, rise: float, after: float) -> List[float]:
    """The tops of the cells of A, B and C: ascent 0.9 em of each run's size above its baseline."""
    size = 10 if 'font-size="10"' in attributes else 20
    return [32, 50 - rise - 0.9 * size, 32 - after]


TEXT_PROBES: List[TextProbe] = [(f"white space #{index}", body, {"chars": len(shown)}) for index, (body, shown) in enumerate(WHITE_SPACE)]
TEXT_PROBES += [(f"dominant-baseline {value} in {family}", text(f'font-family="{family}" dominant-baseline="{value}"', "Ax"),
                 {"top": [50 + (em - ascent) * 20] * 2})
                for family, ascent, table in BASELINE_FACES for value, em in [*table.items(), *((name, 0.0) for name in ALPHABETIC)]]
TEXT_PROBES += [(f"inline rise {attributes}", inline(attributes), {"top": _tops(attributes, rise, after)}) for attributes, rise, after in INLINE_RISES]
TEXT_PROBES += [
    ("dominant-baseline is inherited by a smaller run", text(f'{ARIAL} dominant-baseline="central"', 'A<tspan font-size="10">B</tspan>C'), {"top": [39, 44.5, 39]}),
    ("dominant-baseline from a group", f'<g dominant-baseline="central">{text(ARIAL, "ABC")}</g>', {"top": [39, 39, 39]}),
    ("alignment-baseline on the text", text(f'{ARIAL} alignment-baseline="central"', "ABC"), {"top": [39, 39, 39]}),
    ("baseline-shift on the text", text(f'{ARIAL} baseline-shift="super"', "ABC"), {"top": [21, 21, 21]}),
    ("a dy on the first characters moves the line", text(ARIAL, '<tspan dy="5">AB</tspan>C'), {"top": [37, 37, 37]}),
]
TEXT_PROBES += [(f"letter spacing #{index}", body, {"x": [x + position * space for position, x in enumerate(NATURAL_X)]})
                for index, (body, space) in enumerate(LETTER_SPACING)]
TEXT_PROBES += [("letter spacing per run", SPACING_PER_RUN, {"x": SPACING_PER_RUN_X})]
TEXT_PROBES += [(f"dx gap #{index}", body, {"x": starts}) for index, (body, starts) in enumerate(DX_GAPS)]
# The spacing after the last character counts for the anchor: in an end-anchored ABCD with 10 px spacing the advance of D
# (14.44 px of glyph + 10 px of spacing) ends on x, so its ink ends 10 px before x.
TEXT_PROBES += [("letter spacing and text-anchor end", text(f'{ARIAL} text-anchor="end" letter-spacing="10"', "ABCD", x=100),
                 {"x": [4.42, 27.75, 51.09, 75.53], "end": [27.77, 51.11, 75.55, 100.0]})]


# --- positions with units: (markup, x and y of the first character) -----------------------------------
POSITIONS: List[Tuple[str, float, float]] = [
    ('<text x="50%" y="50" font-size="20">Abc</text>', 200, 50), ('<text x="30pt" y="50" font-size="20">Abc</text>', 40, 50),
    ('<text x="2em" y="50" font-size="20">Abc</text>', 40, 50), ('<text x="1in" y="50" font-size="20">Abc</text>', 96, 50),
    ('<text x="10mm" y="50" font-size="20">Abc</text>', 37.8, 50), ('<text x="1cm" y="2pc" font-size="20">Abc</text>', 37.8, 32),
    ('<text x="10" y="50%" font-size="20">Abc</text>', 10, 150), ('<text x="10" y="3em" font-size="20">Abc</text>', 10, 60),
    ('<text x="10" y="60pt" font-size="20">Abc</text>', 10, 80), ('<text font-size="20">Abc</text>', 0, 0),
    ('<text y="50" font-size="20"><tspan x="25%" y="10%">Abc</tspan></text>', 100, 30),
    ('<text y="50" font-size="20"><tspan x="2em" font-size="30">Abc</tspan></text>', 60, 50),          # the em of the tspan
    ('<text x="10" y="50" dx="5" dy="1em" font-size="20">Abc</text>', 15, 70),
    ('<text x="10" y="50" dx="10%" dy="10%" font-size="20">Abc</text>', 50, 80),                        # shares of the viewport
    ('<g font-size="40"><text x="1em" y="1em" font-size="50%">Abc</text></g>', 20, 20),                 # the text's own size
    ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 600" width="400" height="300"><text x="50%" y="50%" font-size="20">Abc</text></svg>',
     400, 300),                                                                                         # of the viewBox
    ('<text x="2ex" y="50" font-size="20" font-family="Arial">Abc</text>', 21.13, 50),                  # Arial's x-height: 0.528 em
]
TEXT_PROBES += [(f"position #{index}", body, {"x0": float(x), "y0": float(y)}) for index, (body, x, y) in enumerate(POSITIONS)]
# A text drawn through <use>: the use's x / y and transform move it; a use of a group draws the group's text.
USED = '<defs><text id="tt" x="10" y="50" font-size="20">Used</text><g id="gg"><text x="10" y="50" font-size="20">Used</text></g></defs>'


def main() -> int:
    """Print every recorded value Chromium does not reproduce; exit 1 when there is any."""
    wrong = differences(TEXT_PROBES)
    for line in wrong:
        print(f"DIFFERS {line}")  # noqa: T201 - a command-line report
    print(f"{len(TEXT_PROBES)} probes, {len(wrong)} values differ")  # noqa: T201
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())

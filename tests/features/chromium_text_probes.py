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
  if (!t) return {chars: 0, texts: 0};
  const n = t.getNumberOfChars(), x = [], y = [], end = [], top = [], bottom = [], rotation = [];
  for (let i = 0; i < n; i++) {
    const p = t.getStartPositionOfChar(i), q = t.getEndPositionOfChar(i), e = t.getExtentOfChar(i);
    x.push(p.x); y.push(p.y); end.push(q.x); top.push(e.y); bottom.push(e.y + e.height); rotation.push(t.getRotationOfChar(i));
  }
  let b = {x: 0, y: 0, width: 0, height: 0};
  try { b = t.getBBox(); } catch (error) {}
  const style = getComputedStyle(t);
  return {chars: n, x: x, y: y, end: end, top: top, bottom: bottom, rotation: rotation, left: b.x, right: b.x + b.width,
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

TEXT_PROBES: List[TextProbe] = [(f"white space #{index}", body, {"chars": len(shown)}) for index, (body, shown) in enumerate(WHITE_SPACE)]
TEXT_PROBES += [(f"letter spacing #{index}", body, {"x": [x + position * space for position, x in enumerate(NATURAL_X)]})
                for index, (body, space) in enumerate(LETTER_SPACING)]
TEXT_PROBES += [("letter spacing per run", SPACING_PER_RUN, {"x": SPACING_PER_RUN_X})]
TEXT_PROBES += [(f"dx gap #{index}", body, {"x": starts}) for index, (body, starts) in enumerate(DX_GAPS)]
# The spacing after the last character counts for the anchor: in an end-anchored ABCD with 10 px spacing the advance of D
# (14.44 px of glyph + 10 px of spacing) ends on x, so its ink ends 10 px before x.
TEXT_PROBES += [("letter spacing and text-anchor end", text(f'{ARIAL} text-anchor="end" letter-spacing="10"', "ABCD", x=100),
                 {"x": [4.42, 27.75, 51.09, 75.53], "end": [27.77, 51.11, 75.55, 100.0]})]


def main() -> int:
    """Print every recorded value Chromium does not reproduce; exit 1 when there is any."""
    wrong = differences(TEXT_PROBES)
    for line in wrong:
        print(f"DIFFERS {line}")  # noqa: T201 - a command-line report
    print(f"{len(TEXT_PROBES)} probes, {len(wrong)} values differ")  # noqa: T201
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())

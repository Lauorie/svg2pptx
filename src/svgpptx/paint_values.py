"""Read the values of the paint properties the way a browser does: colours, paints, opacities and stroke lists.

A value a browser rejects reads as None, and the caller then uses the inherited value, as the browser does for an
invalid presentation attribute. Colours come out as ``#rrggbb`` plus an alpha in 0..1, whatever syntax they were
written in (names, hex with alpha, ``rgb()``, ``hsl()``, ``hwb()``, ``lab()``, ``lch()``, ``oklab()``, ``oklch()``,
``color()`` in sRGB, linear sRGB and Display P3): svg2ooxml drops the alpha channel, paints ``transparent`` black
and does not know the CSS Color 4 functions.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Callable, Dict, Optional, Sequence, Tuple

import tinycss2.color4

Colour = Tuple[str, float]  # "#rrggbb", alpha
BLACK: Colour = ("#000000", 1.0)
URL = re.compile(r"^url\(\s*(['\"]?)#([^'\")\s]+)\1\s*\)\s*(.*)$", re.IGNORECASE | re.DOTALL)
D50 = (0.3457 / 0.3585, 1.0, (1.0 - 0.3457 - 0.3585) / 0.3585)
XYZ_D50_TO_SRGB = ((3.1341359569958707, -1.6173863321612538, -0.4906619460083532),
                   (-0.978795502912089, 1.916254567259524, 0.03344273116131949),
                   (0.07195537988411677, -0.2289768264158322, 1.405386058324125))
OKLAB_TO_LMS = ((1.0, 0.3963377774, 0.2158037573), (1.0, -0.1055613458, -0.0638541728), (1.0, -0.0894841775, -1.2914855480))
LMS_TO_SRGB = ((4.0767416621, -3.3077115913, 0.2309699292), (-1.2684380046, 2.6097574011, -0.3413193965),
               (-0.0041960863, -0.7034186147, 1.7076147010))
P3_TO_SRGB = ((1.2249401762805598, -0.22494017628055996, 0.0), (-0.042056954709688163, 1.0420569547096881, 0.0),
              (-0.019637554590334432, -0.078636045550631889, 1.0982736001409663))
Triple = Tuple[float, float, float]


@dataclass(frozen=True)
class Paint:
    """A ``fill`` or ``stroke`` value: ``none``, a colour, ``currentColor``, a paint server or a context paint."""

    kind: str  # none / colour / current / url / context-fill / context-stroke
    colour: Colour = BLACK  # kind == "colour"
    target: str = ""  # kind == "url": the id referred to
    fallback: Optional["Paint"] = None  # kind == "url": what is painted when the server does not exist; None = nothing


NONE = Paint("none")


def _dot(matrix: Sequence[Triple], vector: Triple) -> Triple:
    return tuple(sum(row[i] * vector[i] for i in range(3)) for row in matrix)  # type: ignore[return-value]


def _encode(linear: float) -> float:
    """Linear light to the sRGB transfer curve."""
    magnitude = abs(linear)
    value = 12.92 * magnitude if magnitude <= 0.0031308 else 1.055 * magnitude ** (1 / 2.4) - 0.055
    return math.copysign(value, linear)


def _decode(encoded: float) -> float:
    """The sRGB transfer curve to linear light."""
    magnitude = abs(encoded)
    value = magnitude / 12.92 if magnitude <= 0.04045 else ((magnitude + 0.055) / 1.055) ** 2.4
    return math.copysign(value, encoded)


def _lab(coordinates: Triple) -> Triple:
    """CIE Lab (D50) to gamma-encoded sRGB."""
    lightness, a, b = coordinates
    fy = (lightness + 16.0) / 116.0
    fx, fz = fy + a / 500.0, fy - b / 200.0
    epsilon, kappa = 216.0 / 24389.0, 24389.0 / 27.0
    x = fx ** 3 if fx ** 3 > epsilon else (116.0 * fx - 16.0) / kappa
    y = fy ** 3 if lightness > kappa * epsilon else lightness / kappa
    z = fz ** 3 if fz ** 3 > epsilon else (116.0 * fz - 16.0) / kappa
    linear = _dot(XYZ_D50_TO_SRGB, (x * D50[0], y * D50[1], z * D50[2]))
    return tuple(_encode(v) for v in linear)  # type: ignore[return-value]


def _oklab(coordinates: Triple) -> Triple:
    """Oklab to gamma-encoded sRGB."""
    lms = tuple(v ** 3 for v in _dot(OKLAB_TO_LMS, coordinates))
    return tuple(_encode(v) for v in _dot(LMS_TO_SRGB, lms))  # type: ignore[return-value,arg-type]


def _polar(convert: Callable[[Triple], Triple]) -> Callable[[Triple], Triple]:
    """The cylindrical form (lightness, chroma, hue in degrees) of a Lab-like space."""
    def run(coordinates: Triple) -> Triple:
        lightness, chroma, hue = coordinates
        angle = math.radians(hue or 0.0)
        return convert((lightness, chroma * math.cos(angle), chroma * math.sin(angle)))
    return run


TO_SRGB: Dict[str, Callable[[Triple], Triple]] = {
    "lab": _lab, "lch": _polar(_lab), "oklab": _oklab, "oklch": _polar(_oklab),
    "srgb-linear": lambda c: tuple(_encode(v) for v in c),  # type: ignore[dict-item,return-value]
    "display-p3": lambda c: tuple(_encode(v) for v in _dot(P3_TO_SRGB, tuple(_decode(v) for v in c))),  # type: ignore[dict-item,return-value,arg-type]
}


def parse_colour(value: Optional[str]) -> Optional[Colour]:
    """A CSS colour as ``#rrggbb`` and alpha; None for ``currentColor`` and for anything that is not a colour."""
    parsed = tinycss2.color4.parse_color(value or "")
    if parsed is None or parsed == "currentcolor":
        return None
    try:
        if parsed.space in TO_SRGB:
            channels = TO_SRGB[parsed.space](tuple(0.0 if c is None else float(c) for c in parsed.coordinates))  # type: ignore[arg-type]
        else:
            channels = parsed.to("srgb").coordinates
    except (NotImplementedError, ValueError, TypeError, OverflowError):
        return None
    red, green, blue = (round(max(0.0, min(1.0, 0.0 if c is None or math.isnan(c) else c)) * 255) for c in channels)
    alpha = 1.0 if parsed.alpha is None else max(0.0, min(1.0, float(parsed.alpha)))
    return f"#{red:02x}{green:02x}{blue:02x}", alpha


def is_current_colour(value: Optional[str]) -> bool:
    """True for the ``currentColor`` keyword in any case."""
    return (value or "").strip().lower() == "currentcolor"


def parse_paint(value: Optional[str]) -> Optional[Paint]:
    """A ``fill`` / ``stroke`` value; None when a browser would reject it."""
    text = (value or "").strip()
    lowered = text.lower()
    if lowered == "none":
        return NONE
    if lowered == "currentcolor":
        return Paint("current")
    if lowered in ("context-fill", "context-stroke"):
        return Paint(lowered)
    match = URL.match(text)
    if match:
        rest = match.group(3).strip()
        fallback = parse_paint(rest) if rest else None
        if rest and (fallback is None or fallback.kind == "url"):
            return None
        return Paint("url", target=match.group(2), fallback=None if fallback is None or fallback.kind == "none" else fallback)
    colour = parse_colour(text)
    return Paint("colour", colour) if colour is not None else None


def parse_opacity(value: Optional[str]) -> Optional[float]:
    """An opacity (number or percentage) clamped to 0..1; None when it is not one."""
    text = (value or "").strip()
    try:
        number = float(text[:-1]) / 100.0 if text.endswith("%") else float(text)
    except ValueError:
        return None
    return None if math.isnan(number) else max(0.0, min(1.0, number))


def parse_keyword(allowed: Tuple[str, ...]) -> Callable[[Optional[str]], Optional[str]]:
    """A reader for a property whose values are the keywords ``allowed``."""
    def read(value: Optional[str]) -> Optional[str]:
        text = (value or "").strip().lower()
        return text if text in allowed else None
    return read


def parse_miter_limit(value: Optional[str]) -> Optional[float]:
    """``stroke-miterlimit``: a number of at least 1."""
    try:
        number = float((value or "").strip())
    except ValueError:
        return None
    return number if math.isfinite(number) and number >= 1.0 else None


def parse_paint_order(value: Optional[str]) -> Optional[str]:
    """``paint-order`` as ``normal`` or ``stroke`` (the stroke is painted under the fill); None when invalid."""
    words = (value or "").strip().lower().split()
    if not words or any(word not in ("normal", "fill", "stroke", "markers") for word in words) or len(set(words)) != len(words):
        return None
    if "normal" in words:
        return "normal" if len(words) == 1 else None
    order = [*words, *(name for name in ("fill", "stroke", "markers") if name not in words)]
    return "stroke" if order.index("stroke") < order.index("fill") else "normal"


def parse_marker(value: Optional[str]) -> Optional[str]:
    """A marker property as ``none`` or the id it refers to written ``url(#id)``; None when invalid."""
    text = (value or "").strip()
    if text.lower() == "none":
        return "none"
    match = URL.match(text)
    return f"url(#{match.group(2)})" if match and not match.group(3).strip() else None

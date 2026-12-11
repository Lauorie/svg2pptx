"""Find the SVG features the converter cannot draw, so a conversion reports them instead of dropping them silently.

Each detector answers whether a document uses one unsupported feature. ``prepare_svg`` runs every
detector twice: on the document as written (so a construct a later rewrite removes is still seen)
and again right after the CSS has been resolved into attributes (so a property set only by a style
sheet is seen without re-implementing the cascade). The ids found by either pass are reported.
Properties that are not presentation attributes stay in the element's ``style`` attribute after
resolution; detectors read properties through :func:`property_value` to see both forms.

The registry is keyed by the feature's id in the acceptance feature matrix
(``acceptance/features.toml``); a feature is registered here only once a test has shown that it
cannot be expressed in DrawingML.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from types import MappingProxyType
from typing import Optional, Tuple

import tinycss2
from lxml import etree

from . import css_geometry, transforms

logger = logging.getLogger(__name__)

Detector = Callable[[etree._Element], bool]

DETECTORS: Mapping[str, Detector] = MappingProxyType({
    "shapes.geometry-expression": css_geometry.unresolved,
    "transform.css-unresolved": transforms.unresolved,
})


def find_unsupported(root: etree._Element) -> Tuple[str, ...]:
    """Return the ids of the unsupported features one state of a document uses.

    Args:
        root: The parsed SVG root.

    Returns:
        Feature ids, sorted (each id once).
    """
    found = tuple(sorted(feature for feature, detect in DETECTORS.items() if detect(root)))
    logger.debug("detectors found: %s", found)
    return found


def merge(*found: Iterable[str]) -> Tuple[str, ...]:
    """The union of several detection results, sorted, each id once."""
    return tuple(sorted({feature for ids in found for feature in ids}))


def property_value(node: etree._Element, name: str) -> Optional[str]:
    """A property of an element as a detector should read it: the attribute, else the last declaration in ``style``."""
    value = node.get(name)
    if value is not None:
        return str(value)
    style = node.get("style")
    if not style:
        return None
    found: Optional[str] = None
    for item in tinycss2.parse_blocks_contents(str(style), skip_comments=True, skip_whitespace=True):
        if item.type == "declaration" and item.lower_name == name:
            found = tinycss2.serialize(item.value).strip()
    return found

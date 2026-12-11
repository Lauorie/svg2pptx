"""Find the SVG features the converter cannot draw, so a conversion reports them instead of dropping them silently.

Each detector answers, for the parsed and not yet rewritten document, whether it uses one
unsupported feature. The registry is keyed by the feature's id in the acceptance feature matrix
(``acceptance/features.toml``); a feature is registered here only once a test has shown that it
cannot be expressed in DrawingML.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Tuple

from lxml import etree

logger = logging.getLogger(__name__)

Detector = Callable[[etree._Element], bool]

DETECTORS: Mapping[str, Detector] = MappingProxyType({})


def find_unsupported(root: etree._Element) -> Tuple[str, ...]:
    """Return the ids of the unsupported features a document uses.

    Args:
        root: The parsed SVG root, before any rewrite.

    Returns:
        Feature ids, sorted (each id once).
    """
    found = tuple(sorted(feature for feature, detect in DETECTORS.items() if detect(root)))
    if found:
        logger.warning("unsupported SVG features: %s", ", ".join(found))
    return found

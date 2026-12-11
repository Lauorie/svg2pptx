"""Rounded rects that a non-uniform scale turns into elliptical corners become exact paths.

svg2ooxml writes a ``roundRect`` preset whose corners are circular arcs of one radius. Under ``scale(2 1)`` (or any
transform that is not a rotation with one uniform scale) the corners of the drawn rect are ellipse arcs, which the
preset cannot be. The rect is rewritten as the equivalent ``path`` (four lines and four elliptical arcs), which
svg2ooxml transforms vertex by vertex. A rect that is only defined (``defs``, ``symbol``, ``marker``, ``clipPath``,
``mask``, ``pattern``) is judged by the transforms of the elements that place or reference it; where the content is
also scaled by a viewBox or a bounding box it is converted, since the path is correct under any transform.
"""
from __future__ import annotations

import logging
import re
from typing import List, Optional

from lxml import etree

from .geometry import IDENTITY, XLINK_HREF, Matrix, element_matrix, multiply, tag
from .lengths import fmt_number, to_user_units
from .shape_rules import corner_radii

logger = logging.getLogger(__name__)

DEFINITIONS = tuple(tag(name) for name in ("symbol", "marker", "clipPath", "mask", "pattern"))
UNITS = ("clipPathUnits", "maskContentUnits", "patternContentUnits")
GEOMETRY = ("x", "y", "width", "height", "rx", "ry")


def is_similarity(matrix: Matrix, tolerance: float = 1e-9) -> bool:
    """True for a rotation and/or mirror with one uniform scale: circles stay circles."""
    a, b, c, d = matrix[:4]
    scale = max(a * a + b * b, c * c + d * d, 1e-300)
    return abs(a * a + b * b - c * c - d * d) <= tolerance * scale and abs(a * c + b * d) <= tolerance * scale


def _href(use: etree._Element) -> str:
    return use.get("href") or use.get(XLINK_HREF) or ""


def _referencers(container: etree._Element, root: etree._Element) -> List[etree._Element]:
    """The elements that place a definition: ``use`` elements by ``href``, anything else by a ``url(#id)`` property."""
    identifier = container.get("id")
    if not identifier:
        return []
    found = [use for use in root.iter(tag("use")) if _href(use) == f"#{identifier}"]
    pattern = re.compile(rf"url\(\s*['\"]?#{re.escape(identifier)}['\"]?\s*\)")
    found += [e for e in root.iter() if isinstance(e.tag, str) and any(pattern.search(v) for k, v in e.attrib.items() if k != "id")]
    return found


def _instance_matrices(node: etree._Element, root: etree._Element) -> Optional[List[Matrix]]:
    """The transforms the rect is drawn under; None when that cannot be told (the rect is converted to be safe)."""
    own = element_matrix(node)
    container = next((a for a in node.iterancestors() if a.tag in DEFINITIONS or a.tag == tag("defs")), None)
    if container is None:
        return [own]
    if container.tag != tag("defs") and (container.get("viewBox") or any(container.get(u) == "objectBoundingBox" for u in UNITS)):
        return None  # the content is scaled by the viewBox or the bounding box of the element it applies to
    if container.tag == tag("defs"):  # the rect itself, or a group around it, is what a use points to
        chain = [node, *node.iterancestors()]
        targets = [a for a in chain[:chain.index(container)] if a.get("id")]
    else:
        targets = [container]
    holders = [holder for target in targets for holder in _referencers(target, root)]
    matrices = []
    for holder in holders:
        offset = (1.0, 0.0, 0.0, 1.0, to_user_units(holder, holder.get("x"), "x") or 0.0, to_user_units(holder, holder.get("y"), "y") or 0.0)
        matrices.append(multiply(multiply(element_matrix(holder), offset if holder.tag == tag("use") else IDENTITY), own))
    return matrices


def _path_data(x: float, y: float, w: float, h: float, rx: float, ry: float) -> str:  # noqa: PLR0917
    f = fmt_number
    arc = f"A {f(rx)} {f(ry)} 0 0 1"
    return (f"M {f(x + rx)} {f(y)} H {f(x + w - rx)} {arc} {f(x + w)} {f(y + ry)} V {f(y + h - ry)} {arc} {f(x + w - rx)} {f(y + h)} "
            f"H {f(x + rx)} {arc} {f(x)} {f(y + h - ry)} V {f(y + ry)} {arc} {f(x + rx)} {f(y)} Z")


def rounded_rects_to_paths(root: etree._Element) -> int:
    """Rewrite the rounded rects drawn under a non-similarity transform as paths. Returns rects rewritten."""
    changed = 0
    for node in list(root.iter(tag("rect"))):
        if node.get("rx") is None and node.get("ry") is None:
            continue
        x, y, w, h = (to_user_units(node, node.get(name) or "0", "y" if name in ("y", "height") else "x") for name in GEOMETRY[:4])
        if None in (x, y, w, h) or w <= 0 or h <= 0:
            continue
        radii = corner_radii(node, w, h)  # type: ignore[arg-type]
        if radii is None:
            continue
        matrices = _instance_matrices(node, root)
        if matrices is not None and all(is_similarity(m) for m in matrices):
            continue
        node.tag = tag("path")
        for name in GEOMETRY:
            node.attrib.pop(name, None)
        node.set("d", _path_data(x, y, w, h, *radii))  # type: ignore[arg-type]
        for name in ("marker-start", "marker-mid", "marker-end"):
            node.set(name, "none")  # a rect has no markers; the path must not pick up inherited ones
        changed += 1
    if changed:
        logger.debug("rounded rects rewritten as paths: %d", changed)
    return changed

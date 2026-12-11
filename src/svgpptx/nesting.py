"""Deep nesting: collapse wrapper groups, refuse what stays too deep.

svg2ooxml's ``Group.bbox`` (``ir/scene.py:198``) recomputes the boxes of its children on every access
and reads each child twice (``hasattr(child, "bbox")``, then ``child.bbox``), so a chain of ``d``
nested ``<g>`` costs 2**d (d=22 takes 26 s, and conversions run one at a time). Its traversal also
silently drops everything below roughly 255 nested elements (Python's recursion limit).

Wrapper groups below ``KEEP_GROUP_DEPTH`` nested groups - a depth no real document reaches, and the
reason the groups of ordinary documents stay PowerPoint groups - are therefore merged into their
parent when that changes nothing that is drawn:

* ``transform`` is multiplied into the children's transforms (user space is unchanged);
* inherited properties (``fill``, ``stroke``, ``font-*`` ...) are copied onto children that do not set
  them (a child's own value always wins, ``inherit`` takes the group's);
* ``opacity`` is multiplied into the one child of a group that has only one (group opacity composites
  the group as a unit, which for a single element equals the element's own opacity);
* ``id`` / ``class`` / ``data-*`` go when nothing refers to them.

Anything else on a group (``clip-path``, ``mask``, ``filter``, ``display``, animation, ``style``...)
keeps the group. What remains is checked against ``MAX_DEPTH`` and the cost model of ``group_cost``;
a document over either is refused (``NestingTooDeepError``).
"""
from __future__ import annotations

import logging
import re
from typing import Dict, List, Optional, Set, Tuple

import tinycss2
from lxml import etree

from .geometry import IDENTITY, Matrix, format_matrix, multiply, tag
from .transforms import parse_attribute

logger = logging.getLogger(__name__)

MAX_PARSE_DEPTH = 2000   # elements; lxml itself stops at 2048
MAX_DEPTH = 200          # elements left after collapsing; svg2ooxml drops content from ~255 on, and a caller's own stack counts too
KEEP_GROUP_DEPTH = 12    # groups nested this deep or less are never collapsed (the real corpus reaches 4)
GROUP_COST_BUDGET = 2 ** 20  # sum of 2**depth over the groups left; ~3.5 s of svg2ooxml (measured: a chain of 20 costs 2**21, 7 s)

TRANSFORMABLE = frozenset("g use text image rect circle ellipse line polyline polygon path".split())
RENDERED = TRANSFORMABLE | {"a", "switch", "svg", "foreignObject"}
BLOCKING_CHILDREN = frozenset("title desc metadata script style animate animateTransform animateMotion animateColor set".split())
TEXT_PARENTS = frozenset("text tspan textPath switch".split())  # a switch picks one child: merging would change which
INHERITED = frozenset("""
    clip-rule color color-interpolation color-interpolation-filters color-rendering direction fill fill-opacity fill-rule
    font-family font-size font-size-adjust font-stretch font-style font-variant font-weight letter-spacing
    marker-end marker-mid marker-start paint-order pointer-events shape-rendering stroke stroke-dasharray
    stroke-dashoffset stroke-linecap stroke-linejoin stroke-miterlimit stroke-opacity stroke-width text-anchor
    text-rendering visibility word-spacing writing-mode
""".split())
INERT = frozenset("class role lang tabindex focusable".split())
NEUTRAL = {"opacity": "1", "clip-path": "none", "mask": "none", "filter": "none"}
CSS_TRANSFORM = ("style", "transform-origin", "transform-box", "translate", "rotate", "scale")
REFERENCE = re.compile(r"#([^\s)\"'#;,]+)")
TIMING = re.compile(r"([^\s;+\-.]+)\.[A-Za-z]")
XML_NS = "http://www.w3.org/XML/1998/namespace"


class NestingTooDeepError(ValueError):
    """The document nests deeper than the converter can handle."""


def _local(node: etree._Element) -> str:
    return etree.QName(node).localname


def depth_of(root: etree._Element) -> int:
    """The depth of the deepest element (the root is 0), found without recursion."""
    deepest, stack = 0, [(root, 0)]
    while stack:
        node, level = stack.pop()
        deepest = max(deepest, level)
        stack.extend((child, level + 1) for child in node if isinstance(child.tag, str))
    return deepest


def check_text_depth(root: etree._Element) -> None:
    """Refuse a ``<text>`` whose tspans nest deeper than ``MAX_DEPTH`` (the tspan walkers recurse)."""
    for text in root.iter(tag("text")):
        if depth_of(text) > MAX_DEPTH:
            raise NestingTooDeepError(f"text nested more than {MAX_DEPTH} elements deep")


def group_cost(root: etree._Element) -> int:
    """The work svg2ooxml spends on the groups: the sum over them of 2**(number of groups they sit in)."""
    cost, stack = 0, [(root, 0)]
    while stack:
        node, level = stack.pop()
        if node.tag == tag("g"):
            level += 1
            cost += 2 ** min(level, 64)
        stack.extend((child, level) for child in node if isinstance(child.tag, str))
    return cost


def check_limits(root: etree._Element) -> None:
    """Raise ``NestingTooDeepError`` when what remains of the nesting is too deep for the converter."""
    depth = depth_of(root)
    if depth > MAX_DEPTH:
        raise NestingTooDeepError(f"the SVG nests {depth} elements deep; more than {MAX_DEPTH} cannot be converted")
    cost = group_cost(root)
    if cost > GROUP_COST_BUDGET:
        raise NestingTooDeepError("the SVG nests groups (with clip paths, masks, filters or the like) too deeply to convert")


def referenced_ids(root: etree._Element) -> Set[str]:
    """Every id something might point at (``#id``, ``url(#id)``, SMIL ``begin="id.end"``); an over-approximation."""
    found: Set[str] = set()
    for node in root.iter():
        if not isinstance(node.tag, str):
            continue
        for name, value in node.attrib.items():
            if "#" in value:
                found.update(REFERENCE.findall(value))
            if name in ("begin", "end"):
                found.update(TIMING.findall(value))
        if node.tag == tag("style") and node.text:
            found.update(REFERENCE.findall(node.text))
    return found


def _opacity(value: Optional[str]) -> Optional[float]:
    try:
        number = float(value) if value is not None else 1.0
    except ValueError:
        return None
    return number if 0.0 <= number <= 1.0 else None


def _plan(group: etree._Element, ids: Set[str]) -> Optional[Tuple[Matrix, float, Dict[str, str]]]:
    """(transform, opacity, inherited properties) a group carries, None when it carries anything else."""
    matrix, opacity, inherited = IDENTITY, 1.0, {}
    for name, value in group.attrib.items():
        if name == "transform":
            parsed = parse_attribute(value)
            if parsed is None:
                return None
            matrix = parsed
        elif name == "opacity":
            parsed_opacity = _opacity(value)
            if parsed_opacity is None:
                return None
            opacity = parsed_opacity
        elif name in INHERITED:
            inherited[name] = value
        elif name == "id":
            if value in ids:
                return None
        elif name in NEUTRAL and value.strip() == NEUTRAL[name]:
            continue
        elif name in INERT or name.startswith(("data-", "aria-")) or name.startswith(f"{{{XML_NS}}}lang"):
            continue
        elif name.startswith("{") and not name.startswith(f"{{{XML_NS}}}"):
            continue  # a foreign namespace (inkscape:label ...)
        else:
            return None
    return matrix, opacity, inherited


def _unwrap(group: etree._Element, ids: Set[str]) -> bool:
    """Merge a group into its parent when nothing it carries is lost. Returns whether it was merged."""
    parent = group.getparent()
    if parent is None or not isinstance(parent.tag, str) or _local(parent) in TEXT_PARENTS:
        return False
    plan = _plan(group, ids)
    if plan is None:
        return False
    matrix, opacity, inherited = plan
    kids = [child for child in group if isinstance(child.tag, str)]
    if any(_local(kid) in BLOCKING_CHILDREN for kid in kids):
        return False
    rendered = [kid for kid in kids if _local(kid) in RENDERED]
    if opacity != 1.0 and (len(kids) != 1 or len(rendered) != 1 or _opacity(kids[0].get("opacity")) is None):
        return False
    new: Dict[int, Matrix] = {}
    if matrix != IDENTITY:
        for kid in rendered:
            if _local(kid) not in TRANSFORMABLE or any(kid.get(name) for name in CSS_TRANSFORM):
                return False
            own = parse_attribute(kid.get("transform")) if kid.get("transform") is not None else IDENTITY
            if own is None:
                return False
            new[id(kid)] = multiply(matrix, own)
    for kid in kids:
        if id(kid) in new:
            kid.set("transform", format_matrix(new[id(kid)]))
        for name, value in inherited.items():
            if kid.get(name) is None or kid.get(name).strip() == "inherit":
                kid.set(name, value)
        if opacity != 1.0:
            kid.set("opacity", format(opacity * float(kid.get("opacity", "1")), ".10g"))
    for child in list(group):
        group.addprevious(child)
    parent.remove(group)
    return True


def _rules_left(text: str) -> bool:
    """True when a style sheet still holds a style rule (``@font-face`` and ``@import`` do not depend on the structure)."""
    for item in tinycss2.parse_stylesheet(text, skip_comments=True, skip_whitespace=True):
        if item.type == "qualified-rule" or (item.type == "at-rule" and item.lower_at_keyword not in ("font-face", "import")):
            return True
    return False


def collapse_wrappers(root: etree._Element) -> int:
    """Merge the wrapper groups nested deeper than ``KEEP_GROUP_DEPTH`` into their parents. Returns how many went."""
    if any(_rules_left(sheet.text or "") for sheet in root.iter(tag("style"))):
        return 0  # a rule left in a style sheet (a selector css.py does not resolve) may depend on the structure
    candidates: List[etree._Element] = []
    stack: List[Tuple[etree._Element, int]] = [(root, 0)]
    while stack:
        node, level = stack.pop()
        if node.tag == tag("g"):
            level += 1
            if level > KEEP_GROUP_DEPTH:
                candidates.append(node)
        stack.extend((child, level) for child in reversed(list(node)) if isinstance(child.tag, str))
    if not candidates:
        return 0
    ids = referenced_ids(root)
    merged = sum(_unwrap(group, ids) for group in candidates)
    logger.info("collapsed %d of %d wrapper groups nested deeper than %d", merged, len(candidates), KEEP_GROUP_DEPTH)
    return merged

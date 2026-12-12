"""Walk an SVG the way it is rendered: every element once per *context* it is drawn in.

An element in ``<defs>`` has no style, opacity or transform of its own until a ``<use>`` draws it, and two uses may
draw it differently (``<use stroke="red">`` beside a plain one). A pass that writes what an element looks like onto
the element therefore needs one copy per context. ``Walker`` visits the document tree first, then the targets of the
uses it met, each with the context the use gives it; a target met again in another context (as told by ``key``) is
copied - as the document had it - into a ``<defs>`` at the end of the document and the use is pointed at the copy. Copies are bounded by
``max_copied`` elements and by what they hold in embedded bitmaps (``copy_allowance``); beyond that a target keeps
the look of the first context it was drawn in.
"""
from __future__ import annotations

import copy
import logging
from collections import deque
from typing import Callable, Deque, Dict, Generic, Hashable, List, Optional, Tuple, TypeVar

from lxml import etree

from .copy_allowance import BitmapAllowance
from .cost import children, href_target, index_ids, local
from .geometry import XLINK_HREF, tag

logger = logging.getLogger(__name__)
Context = TypeVar("Context")
INSTANTIABLE = frozenset("g svg symbol a switch rect circle ellipse line polyline polygon path text image use".split())
CLONE_SUFFIX = "-s2p"


class Walker(Generic[Context]):
    """Visits elements with their rendering context; see the module text.

    ``enter(node, context)`` is called once per element and context and returns the context of the element's
    children - for a ``<use>``, of its target - or None to stop there. ``key(node, context)`` is what makes two
    contexts of one element the same.
    """

    def __init__(self, root: etree._Element, enter: Callable[[etree._Element, Context], Optional[Context]],
                 key: Callable[[etree._Element, Context], Hashable], max_copied: int) -> None:
        self._root, self._enter, self._key = root, enter, key
        self._ids = index_ids(root)
        self._seen: Dict[etree._Element, Hashable] = {}
        self._written: Dict[etree._Element, Dict[str, str]] = {}  # the attributes of every visited element as they were
        self._uses: Deque[Tuple[etree._Element, Context]] = deque()
        self._budget = max_copied
        self._bitmaps = BitmapAllowance()
        self._holder: Optional[etree._Element] = None
        self.copied = 0  # use targets copied
        self._serial = 0

    def descend(self, start: etree._Element, context: Context) -> None:
        """Visit ``start`` and everything rendered below it; the uses met are queued for ``drain``."""
        stack: List[Tuple[etree._Element, Context]] = [(start, context)]
        while stack:
            node, here = stack.pop()
            self._seen[node] = self._key(node, here)
            for touched in (node.iter() if local(node) == "text" else (node,)):  # ``enter`` may rewrite a whole text
                if isinstance(touched.tag, str):
                    self._written.setdefault(touched, dict(touched.attrib))
            inner = self._enter(node, here)
            if inner is None:
                continue
            if local(node) == "use":
                self._uses.append((node, inner))
                continue
            stack.extend((child, inner) for child in reversed(children(node)))

    def drain(self) -> None:
        """Visit the targets of the queued uses (and of the uses inside them), copying a target drawn in a second context."""
        while self._uses:
            use, context = self._uses.popleft()
            target = href_target(use, self._ids)
            if target is None or local(target) not in INSTANTIABLE or target is use:
                continue
            if target in self._seen:
                if self._seen[target] == self._key(target, context):
                    continue
                copied = self._copy(target, use)
                if copied is None:
                    continue
                target = copied
            self.descend(target, context)

    def _copy(self, target: etree._Element, use: etree._Element) -> Optional[etree._Element]:
        """A copy of ``target`` in the document's last ``<defs>``, with ``use`` pointing at it; None when over the bound."""
        size = sum(1 for _ in target.iter())
        if size > self._budget:
            logger.warning("a <use> target drawn in several styles is not copied again: over the bound")
            return None
        if not self._bitmaps.take(target):
            logger.warning("a <use> target drawn in several styles is not copied again: its bitmaps are over the bound")
            return None
        self._budget -= size
        clone = copy.deepcopy(target)
        clone.tail = None
        for original, node in zip(target.iter(), clone.iter(), strict=True):
            if not isinstance(node.tag, str):
                continue
            if original in self._written:  # as the document had it, not as an earlier context left it
                node.attrib.clear()
                node.attrib.update(self._written[original])
            node.attrib.pop("id", None)
        self._serial += 1
        name = f"{target.get('id')}{CLONE_SUFFIX}{self._serial}"
        while name in self._ids:
            self._serial += 1
            name = f"{target.get('id')}{CLONE_SUFFIX}{self._serial}"
        clone.set("id", name)
        self._ids[name] = clone
        if self._holder is None:
            self._holder = etree.SubElement(self._root, tag("defs"))
        self._holder.append(clone)
        use.attrib.pop(XLINK_HREF, None)
        use.set("href", f"#{name}")
        self.copied += 1
        return clone

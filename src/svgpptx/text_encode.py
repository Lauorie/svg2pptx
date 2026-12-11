"""Write what svg2ooxml would lose of a text into its characters (the last text step of the preprocessing).

For every stretch of characters the properties the converter drops are worked out from the SVG (``RunPlan``,
``ParagraphPlan``) and written in front of it as a mark; ``text_runs`` reads them back out of the slide. See
``text_marks`` for the marks themselves.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import List, Optional, Tuple

from lxml import etree

from .lengths import font_size_px
from .text_baseline import SHIFT, rise_percent
from .text_fonts import east_asian_face, inherited
from .text_marks import EMPTY_PARAGRAPH, EMPTY_RUN, RESERVED, ParagraphPlan, Plan, PlanTable, RunPlan, protect
from .text_runs import SCRIPT_AUTO_SHRINK
from .text_spacing import GAP, spacing_ratio
from .text_tree import XML_SPACE, Slot, positions_glyphs, slots, texts

logger = logging.getLogger(__name__)
CONSUMED = ("letter-spacing", GAP, SHIFT)  # read into the plans here; svg2ooxml must not apply its own idea of them


@dataclass(frozen=True)
class EncodeStats:
    """What ``encode_texts`` wrote."""

    texts_marked: int = 0     # texts that carry at least one mark
    runs_planned: int = 0     # stretches of characters with a plan of their own
    plans: Tuple[Plan, ...] = ()  # the plan table the marks index (``text_runs`` needs it to read them)


def run_plan(slot: Slot) -> RunPlan:
    """The properties of one stretch of characters that svg2ooxml does not write."""
    own_text = slot.name == "text" and slot.holder is slot.styled
    return RunPlan(spacing=spacing_ratio(slot.styled, own_text), baseline=_rise(slot.styled) if own_text else None,
                   east_asian=east_asian_face(inherited(slot.styled, "font-family"), slot.characters))


def _rise(node: etree._Element) -> Optional[int]:
    """The ``baseline`` of a tspan that ``text_baseline`` raised or lowered."""
    try:
        rise = float(node.get(SHIFT) or 0.0)
    except ValueError:
        return None
    return rise_percent(rise, font_size_px(node), SCRIPT_AUTO_SHRINK) if rise else None


def paragraph_plan(text: etree._Element) -> ParagraphPlan:  # noqa: ARG001 - nothing at paragraph level yet
    """The paragraph properties of a text that svg2ooxml gets wrong."""
    return EMPTY_PARAGRAPH


def _strip_reserved(text: etree._Element) -> None:
    """Take the reserved characters out of a text whose glyphs are placed one by one (no mark can be written there)."""
    for slot in slots(text):
        if any(character in slot.characters for character in RESERVED):
            slot.write("".join(character for character in slot.characters if character not in RESERVED))


def encode_texts(root: etree._Element) -> EncodeStats:
    """Mark every text whose runs or paragraph need a correction after conversion.

    Args:
        root: The parsed SVG, after every other text rewrite.

    Returns:
        How many texts and runs were marked.
    """
    marked = planned = 0
    table = PlanTable()
    for text in texts(root):
        if positions_glyphs(text):
            _strip_reserved(text)
            continue
        filled: List[Tuple[Slot, RunPlan]] = [(slot, run_plan(slot)) for slot in slots(text) if slot.characters]
        paragraph = paragraph_plan(text)
        plain = paragraph == EMPTY_PARAGRAPH and all(plan == EMPTY_RUN for _, plan in filled)
        changed = False
        for index, (slot, plan) in enumerate(filled):
            mark = "" if plain else table.mark(plan, paragraph if index == 0 else EMPTY_PARAGRAPH)
            characters = mark + protect(slot.characters)  # the white space is final (``text_space``): the converter must not touch it
            changed = changed or characters != slot.characters
            slot.write(characters)
            planned += plan != EMPTY_RUN
        for node in text.iter():
            node.attrib.pop(XML_SPACE, None)  # nothing is left for the converter to preserve or collapse
            for name in CONSUMED:
                changed = node.attrib.pop(name, None) is not None or changed
        marked += changed
    logger.debug("text marks: %d texts, %d runs with a plan", marked, planned)
    return EncodeStats(marked, planned, table.plans if marked else ())

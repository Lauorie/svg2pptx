"""Rewrite an SVG into the form svg2ooxml converts correctly.

Parses the document once, looks for features the converter cannot draw (``unsupported``; on the
document as written and again once its CSS is resolved), resolves its CSS into attributes
(``css``), applies the bitmap rewrites (``bitmaps``), the marker rewrite (``markers``) and the
text rewrites (``text``), and serialises it again.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Tuple

from lxml import etree

from .bitmap_budget import check_pixels
from .bitmap_filters import drop_bitmap_filters
from .bitmap_swap import Swaps, count_certain, substitute
from .bitmaps import BitmapConfig, BitmapStats, rewrite_bitmaps
from .canvas import disable_empty_viewports, normalise_canvas
from .clip_shapes import polys_in_clips_to_paths
from .complexity import check_drawn, check_references, measure_structure
from .complexity import check_structure as check_complexity
from .css import inline_css, normalise_font_weights
from .css_geometry import apply_css_geometry
from .dashes import limit_dashes
from .external_resources import drop_external_resources
from .fill_rule import resolve_fill_rules
from .gradient_plans import PaintPlan, plan_gradients
from .lenient import parse_svg
from .limits import DEFAULT_LIMITS, Limits
from .marker_instances import draw_markers
from .markers import tag_marked_lines
from .nesting import NestingTooDeepError, check_limits, check_text_depth, collapse_wrappers, depth_of, split_wide_groups
from .numbers import sanitise_numbers
from .paint_cascade import resolve_paint
from .rounded_rects import rounded_rects_to_paths
from .shape_rules import apply_shape_rules
from .stroke_geometry import scale_dashes
from .text import split_stacked_texts, tag_rotated_texts
from .text_baseline import accumulate_baseline_shifts, resolve_baselines
from .text_bidi import write_bidi_controls
from .text_calc import resolve_font_size_expressions
from .text_chunks import split_positioned_texts
from .text_encode import encode_texts
from .text_flow import flatten_tspans
from .text_length import apply_text_lengths
from .text_marks import Plan
from .text_path_pieces import rewrite_text_paths
from .text_position import resolve_text_positions
from .text_space import drop_undrawn_children, normalise_whitespace
from .text_style import normalise_text_styles
from .text_uses import inline_text_uses
from .transforms import normalise_transforms
from .tspans import inherit_text_anchor
from .unsupported import merge, run_detectors
from .use_cycles import drop_circular_uses
from .use_inline import inline_uses

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PrepareStats:
    """What ``prepare_svg`` did to one SVG."""

    bitmaps: BitmapStats
    css_styled: int
    markers_inherited: int
    texts_split: int
    texts_rotated: int
    script_runs: int
    bytes_before: int
    bytes_after: int
    xml_recovered: bool
    unsupported: Tuple[str, ...] = ()  # ids of the features the converter cannot draw (``unsupported.DETECTORS``)
    shapes_removed: int = 0       # shapes (and what an emptied clip path clips) that a browser does not draw, taken out
    paths_truncated: int = 0      # paths with an error in their data, cut before it as a browser draws them
    geometry_rewritten: int = 0   # geometry attributes written (CSS geometry properties, units, radii, path data)
    rects_as_paths: int = 0       # rounded rects under a non-uniform transform, written as paths (elliptical corners)
    transforms_rewritten: int = 0  # elements whose transform became one matrix (CSS transform, origin, invalid attribute)
    transforms_ignored: int = 0   # ``transform`` attributes the grammar rejects, dropped as a browser ignores them
    shapes_invalid: int = 0       # shapes removed for an invalid value (bad token, negative size); zero sizes are not counted
    unsupported_check_errors: int = 0  # detectors that raised (their features may be used undetected)
    numbers_invalid: int = 0      # attributes removed for a number that is not a number or overflows (``numbers``, ``canvas``)
    numbers_clamped: int = 0      # absurdly large lengths clamped (``numbers``)
    dashes_dropped: int = 0       # strokes with too many dashes drawn solid (``complexity``)
    canvas_scaled: bool = False   # a canvas larger than any slide, shrunk to fit one (``canvas``)
    groups_collapsed: int = 0     # wrapper groups nested too deep for svg2ooxml, merged into their parents (``nesting``)
    text_plans: Tuple[Plan, ...] = ()  # not a count: the table the text marks in the prepared SVG index (``text_marks``)
    text_clipped: int = 0         # characters of texts on a path that lie off the path: a browser does not draw them, nor does the slide
    external_dropped: int = 0     # web fonts and @import rules removed (svg2ooxml would fetch them; see ``external_resources``)
    shapes_painted: int = 0       # shapes given their computed fill and stroke as attributes (``paint_cascade``)
    use_targets_copied: int = 0   # use targets copied because they are drawn in differently styled places (``render_walk``)
    uses_inlined: int = 0         # uses of gradient-painted, marked or dashed shapes written out as groups (``use_inline``)
    fill_rules_resolved: int = 0  # nonzero-filled shapes given the outline of what nonzero fills (``fill_rule``)
    markers_drawn: int = 0        # markers written as shapes because no native line end stands for them (``marker_instances``)
    dashes_scaled: int = 0        # dash patterns multiplied by the transform scale or ``pathLength`` (``stroke_geometry``)
    gradients_flattened: int = 0  # gradient paints that come to one colour or to nothing on their shape (``gradient_plans``)
    gradients_approximate: int = 0  # radial gradients drawn as the nearest circle round their focal point (``gradient_fill``)
    paint_plans: Tuple[PaintPlan, ...] = ()  # not a count: the fills the tagged shapes get after conversion (``gradient_plans``)
    drawn: int = 0                # pictures and non-empty texts the prepared document draws (an empty slide for them is a failure, not an empty SVG)
    swaps: Swaps = Swaps({})      # not a count: the large bitmaps kept out of the prepared SVG, to be put back into the package (``bitmap_swap``)


def prepare_svg(svg_text: str, cfg: BitmapConfig, limits: Limits = DEFAULT_LIMITS) -> Tuple[str, PrepareStats]:
    """Rewrite an SVG for conversion.

    Args:
        svg_text: The SVG document.
        cfg: Bitmap rewriting settings.
        limits: The bounds on what a document may ask for.

    Returns:
        The rewritten SVG (the input text itself when nothing changed) and statistics.

    Raises:
        InvalidSvgError: When the input is not an SVG document.
        TooComplexError: When the document asks for too much work (see ``complexity``).
        NothingToDrawError: When the canvas has zero width or height.
        NestingTooDeepError: When the nesting is too deep to convert (see ``nesting``).
    """
    before = len(svg_text.encode("utf-8"))
    root, recovered = parse_svg(svg_text)
    if depth_of(root) > limits.max_parse_depth:
        raise NestingTooDeepError(f"the SVG nests {depth_of(root):,} elements deep, over the limit of {limits.max_parse_depth:,} (max_parse_depth)")
    check_text_depth(root, limits)  # the tspan walkers below recurse
    check_complexity(root, limits)  # before any pass that is not linear
    check_pixels(root, limits)  # from the headers of the embedded bitmaps, before any is decoded
    circular = drop_circular_uses(root)  # before anything follows a <use>
    external = drop_external_resources(root)  # first: nothing below may see a reference the converter would fetch
    as_written, failed_first = run_detectors(root)  # before any rewrite: constructs a later step removes are still seen
    styled = inline_css(root)  # first: everything below reads plain attributes
    resolved, failed_second = run_detectors(root)  # again: properties set only by style sheets are attributes now
    unsupported = merge(as_written, resolved)
    check_errors = failed_first + failed_second
    if unsupported:
        logger.warning("unsupported SVG features: %s", ", ".join(unsupported))
    styled += resolve_font_size_expressions(root)  # calc() in font-size: before anything reads a font size
    sanitised = sanitise_numbers(root)  # after the CSS: style declarations are attributes now; before everything that reads numbers
    viewports = disable_empty_viewports(root)  # before anything divides by a viewBox
    check_references(root, limits)  # after the CSS (a clip-path may come from a style sheet) and the caps on filter numbers
    paint = resolve_paint(root)  # before anything reads a fill, a stroke or an opacity: every shape carries its computed paint from here on
    uses = inline_text_uses(root, limits)  # before anything reads a text: a text drawn through <use> is an ordinary text from here on
    uses += accumulate_baseline_shifts(root)  # before any step flattens nested tspans
    on_paths = rewrite_text_paths(root)  # a text on a path is a rotated text from here on
    uses += on_paths.rewritten
    styles = normalise_text_styles(root)  # font sizes in px first: an em position needs them
    uses += styles.removed + styles.rewritten + styles.transformed
    uses += resolve_text_positions(root)  # and its position is in plain user units
    canvas = normalise_canvas(root)
    geometry = apply_css_geometry(root)  # CSS geometry properties become attributes, before the shape rules read them
    shapes = apply_shape_rules(root)
    clipped = polys_in_clips_to_paths(root)  # after the shape rules have judged the points
    inlined = inline_uses(root)  # before the dashes and transforms are looked at: the copies are ordinary shapes
    drawn_markers = draw_markers(root)  # after the uses: every marked shape stands in the tree itself
    # after the markers: they are placed on the outline as written; a stroked shape is split in two only while there is room for one
    # more under the bound the last ``check_drawn`` applies (marker copies have a budget of their own)
    fill_rules = resolve_fill_rules(root, lambda: limits.max_drawn + drawn_markers.shapes - measure_structure(root).drawn)
    if fill_rules.unresolved:
        unsupported = merge(unsupported, ("fill.rule",))
    dashes = limit_dashes(root, limits)  # after the path data is normalised, before svg2ooxml expands the dashes
    transforms = normalise_transforms(root)
    elliptical = rounded_rects_to_paths(root)  # needs the final transforms
    scaled = scale_dashes(root)  # needs the final transforms too
    dashes += limit_dashes(root, limits) if scaled else 0  # a pattern scaled down is denser in the shape's own units
    styled += normalise_font_weights(root) + uses
    styled += drop_undrawn_children(root)  # before any text step: their characters are not text
    styled += normalise_whitespace(root)
    bitmaps = rewrite_bitmaps(root, cfg)
    markers = paint.markers_inherited
    tag_marked_lines(root)
    gradients = plan_gradients(root)  # after the transforms are final and the marked lines have their tags
    styled += split_positioned_texts(root)  # before the line and tspan steps: a chunk is an ordinary text
    split = split_stacked_texts(root)
    styled += inherit_text_anchor(root)  # after the splits: every chunk and line has taken the anchor of its own element chain
    styled += normalise_whitespace(root)  # the lines split off start and end clean
    styled += apply_text_lengths(root)  # before flattening: the tspan it adds is flattened with the rest
    styled += flatten_tspans(root)  # after splitting: the lines' inline tspans become flat runs
    baselines = resolve_baselines(root)  # before tagging: a shifted tspan would break the text into several boxes, and y moves
    scripts = baselines.runs_shifted
    rotated = tag_rotated_texts(root)  # after splitting, so every line carries its own anchor
    styled += write_bidi_controls(root)  # unicode-bidi as formatting characters: after the cuts, before the marks
    encoded = encode_texts(root)  # after every text rewrite: what svg2ooxml loses is written into the characters
    collapsed = collapse_wrappers(root, limits)  # last: every step above read the groups as written
    # every piece of text is a shape of its own by now; marker copies have a budget of their own (``marker_instances.MAX_INSTANCES``)
    check_drawn(root, replace(limits, max_drawn=limits.max_drawn + drawn_markers.shapes))
    drawn = count_certain(root)
    unfiltered, lost = drop_bitmap_filters(root)  # svg2ooxml would replace the picture by a grey square
    unsupported = merge(unsupported, lost)
    swaps = substitute(root, cfg.stand_in_bytes)  # last of the bitmap steps: svg2ooxml places bitmaps, it does not read them
    chunked = split_wide_groups(root, limits)
    check_limits(root, limits)
    if not (styled or bitmaps.changed or markers or split or rotated or scripts or recovered or geometry or shapes.rewritten
            or baselines.rewritten or shapes.removed or transforms.changed or elliptical or external.total or collapsed or encoded.texts_marked
            or dashes or sanitised.invalid or sanitised.clamped or canvas.invalid or canvas.scaled or viewports or chunked or circular or clipped
            or swaps or unfiltered
            or paint.changed or inlined or drawn_markers.drawn or drawn_markers.dropped or fill_rules.resolved or scaled or gradients.planned or gradients.flattened):
        return svg_text, PrepareStats(bitmaps, 0, 0, 0, 0, 0, before, before, False, unsupported,
                                                   unsupported_check_errors=check_errors, drawn=drawn)  # nothing changed: external_dropped is 0
    text = etree.tostring(root, encoding="unicode")
    return text, PrepareStats(bitmaps, styled, markers, split, rotated, scripts, before, len(text.encode("utf-8")), recovered,
                              unsupported, shapes.removed + viewports + circular, shapes.truncated, shapes.rewritten + geometry + clipped,
                              rects_as_paths=elliptical, transforms_rewritten=transforms.changed,
                              transforms_ignored=transforms.ignored, shapes_invalid=shapes.invalid,
                              unsupported_check_errors=check_errors, external_dropped=external.total, groups_collapsed=collapsed,
                              numbers_invalid=sanitised.invalid + canvas.invalid, numbers_clamped=sanitised.clamped, canvas_scaled=canvas.scaled, dashes_dropped=dashes,
                              text_plans=encoded.plans, text_clipped=on_paths.clipped, shapes_painted=paint.shapes_painted,
                              use_targets_copied=paint.targets_copied + gradients.targets_copied, uses_inlined=inlined, dashes_scaled=scaled, markers_drawn=drawn_markers.drawn, fill_rules_resolved=fill_rules.resolved,
                              gradients_flattened=gradients.flattened, gradients_approximate=gradients.approximate, paint_plans=gradients.plans, drawn=drawn, swaps=swaps)

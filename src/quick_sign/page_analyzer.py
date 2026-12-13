"""Smart PDF page layout analyzer for automatic font matching and underline snapping."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Iterable

from pdfminer.high_level import extract_pages
from pdfminer.layout import (
    LAParams,
    LTChar,
    LTCurve,
    LTFigure,
    LTLine,
    LTPage,
    LTRect,
    LTTextContainer,
    LTTextLine,
)

from .font_resolver import FontResolver, normalize_pdf_color
from .models import FillField, PageLayout, SnapResult, TextSpan, TextStyle


RULE_CHARS = frozenset({"_", ".", "…", "-", "–", "—", "·", "•"})
SIGNATURE_LABEL_HINTS = (
    "firma",
    "sottoscri",
    "sign",
    "delegat",
    "dichiarante",
    "interessato",
    "autorizz",
    "sicurezza",
)


def _iter_elements(container: Iterable) -> Iterable:
    """Recursively yield layout elements including those nested inside LTFigure."""
    for el in container:
        yield el
        if isinstance(el, LTFigure):
            yield from _iter_elements(el)


def _char_visual_coords(
    ch: LTChar,
    px0: float,
    py1: float,
) -> tuple[float, float, float, float, float]:
    """Convert an LTChar's bbox and baseline matrix into visual top-left PDF points."""
    x0 = float(ch.x0) - px0
    x1 = float(ch.x1) - px0
    y0 = py1 - float(ch.y1)
    y1 = py1 - float(ch.y0)

    # ch.matrix = (a, b, c, d, e, f) where f is the exact PDF text baseline Y
    baseline_y = y1 - max(1.0, float(ch.size) * 0.2)
    try:
        mat = ch.matrix
        if mat and len(mat) >= 6 and abs(mat[0]) >= abs(mat[1]):
            candidate = py1 - float(mat[5])
            if y0 - 4.0 <= candidate <= y1 + 4.0:
                baseline_y = candidate
    except Exception:
        pass
    return x0, y0, x1, y1, baseline_y


def _style_from_char(ch: LTChar, resolver: FontResolver) -> TextStyle:
    family, bold, italic = resolver.resolve(getattr(ch, "fontname", ""))
    size = max(5.0, min(72.0, round(float(getattr(ch, "size", 11.0)), 1)))
    ncolor = getattr(getattr(ch, "graphicstate", None), "ncolor", None)
    color = normalize_pdf_color(ncolor)
    return TextStyle(
        font_family=family,
        font_size=size,
        bold=bold,
        italic=italic,
        color=color,
    )


def _is_rule_char(char: str) -> bool:
    return len(char) == 1 and char in RULE_CHARS


def _extract_spans_and_text_rules(
    lt_page: LTPage,
    resolver: FontResolver,
) -> tuple[list[TextSpan], list[FillField]]:
    """Extract normalized TextSpans and text-based fill rules ('____', '....', '----')."""
    px0, _py0, _px1, py1 = lt_page.bbox
    spans: list[TextSpan] = []
    raw_rules: list[tuple[float, float, float, str, TextStyle]] = []

    for el in _iter_elements(lt_page):
        if not isinstance(el, LTTextContainer):
            continue
        for line in el:
            if not isinstance(line, LTTextLine):
                continue
            chars = [ch for ch in line if isinstance(ch, LTChar)]
            if not chars:
                continue

            # Walk characters left-to-right and partition into text segments and rule runs
            i = 0
            n = len(chars)
            while i < n:
                ch = chars[i]
                txt = ch.get_text()

                # Check if starting a rule run (3+ consecutive same-kind rule characters,
                # or 2+ ellipsis '…')
                if _is_rule_char(txt):
                    j = i
                    rule_chars_list: list[LTChar] = []
                    # Allow single thin spaces inside dotted rules like ". . . . ."
                    while j < n:
                        cur = chars[j].get_text()
                        if _is_rule_char(cur):
                            rule_chars_list.append(chars[j])
                            j += 1
                        elif (
                            cur == " "
                            and j + 1 < n
                            and _is_rule_char(chars[j + 1].get_text())
                            and chars[j + 1].x0 - chars[j - 1].x1 < max(8.0, chars[j - 1].size * 0.8)
                        ):
                            j += 1
                        else:
                            break

                    rule_str = "".join(c.get_text() for c in rule_chars_list)
                    is_valid_rule = (
                        len(rule_chars_list) >= 3
                        or (len(rule_chars_list) >= 2 and "…" in rule_str)
                    )
                    if is_valid_rule:
                        first_box = _char_visual_coords(rule_chars_list[0], px0, py1)
                        last_box = _char_visual_coords(rule_chars_list[-1], px0, py1)
                        rx0 = first_box[0]
                        rx1 = last_box[2]
                        rbase = sum(_char_visual_coords(c, px0, py1)[4] for c in rule_chars_list) / len(
                            rule_chars_list
                        )
                        rstyle = _style_from_char(rule_chars_list[0], resolver)
                        if rx1 - rx0 >= 12.0:
                            raw_rules.append((rx0, rx1, rbase, rule_str[0], rstyle))
                        i = j
                        continue

                # Accumulate normal text span (grouped by compatible style & no big horizontal gap)
                seg_chars: list[LTChar] = [ch]
                j = i + 1
                prev_x1 = ch.x1
                base_font = ch.fontname
                base_size = ch.size
                while j < n:
                    nxt = chars[j]
                    nxt_txt = nxt.get_text()
                    # Stop if a new rule run begins here
                    if _is_rule_char(nxt_txt):
                        look = j
                        rcount = 0
                        while look < n and _is_rule_char(chars[look].get_text()):
                            rcount += 1
                            look += 1
                        if rcount >= 3 or (rcount >= 2 and nxt_txt == "…"):
                            break
                    # Stop on large horizontal gap (column/field break) or significant style change
                    gap = nxt.x0 - prev_x1
                    if gap > max(14.0, base_size * 1.4):
                        break
                    if nxt_txt.strip() and (
                        nxt.fontname != base_font or abs(nxt.size - base_size) > 0.6
                    ):
                        break
                    seg_chars.append(nxt)
                    prev_x1 = nxt.x1
                    j += 1

                # Trim leading/trailing whitespace from span bbox for accurate label ending!
                while seg_chars and not seg_chars[0].get_text().strip():
                    seg_chars.pop(0)
                while seg_chars and not seg_chars[-1].get_text().strip():
                    seg_chars.pop()

                if seg_chars:
                    boxes = [_char_visual_coords(c, px0, py1) for c in seg_chars]
                    sx0 = min(b[0] for b in boxes)
                    sy0 = min(b[1] for b in boxes)
                    sx1 = max(b[2] for b in boxes)
                    sy1 = max(b[3] for b in boxes)
                    sbase = sum(b[4] for b in boxes) / len(boxes)
                    st = _style_from_char(seg_chars[0], resolver)
                    text_val = "".join(c.get_text() for c in seg_chars)
                    spans.append(
                        TextSpan(
                            text=text_val,
                            x0=sx0,
                            y0=sy0,
                            x1=sx1,
                            y1=sy1,
                            baseline_y=sbase,
                            font_name=st.font_family,
                            font_size=st.font_size,
                            bold=st.bold,
                            italic=st.italic,
                            color=st.color,
                        )
                    )
                i = j

    # Convert raw text rules into FillFields, linking each to its preceding label if present
    fields: list[FillField] = []
    for rx0, rx1, rbase, rule_kind, rstyle in raw_rules:
        label = _find_preceding_label(spans, rx0, rbase, rstyle.font_size)
        if label is not None:
            style = TextStyle(
                font_family=label.font_name,
                font_size=label.font_size,
                bold=False,  # Typed form input looks cleaner non-bold/non-italic
                italic=False,
                color=label.color,
            )
            label_text = label.text
            gap = max(3.5, style.font_size * 0.30)
            # Align right after the label without colliding with ':' or trailing word
            snap_x = max(rx0 + 2.0, label.x1 + gap) if (rx0 - label.x1) < gap else (rx0 + 2.0)
            ref_baseline = label.baseline_y
        else:
            below_label = _find_label_below(spans, rx0, rx1, rbase)
            style = TextStyle(
                font_family=rstyle.font_family,
                font_size=rstyle.font_size,
                bold=False,
                italic=False,
                color=rstyle.color,
            )
            label_text = below_label.text if below_label is not None else ""
            snap_x = rx0 + 2.0
            ref_baseline = rbase

        if rule_kind == "_":
            # Underscore ink sits below the baseline; keep baseline aligned with label & slightly crisp
            line_y = rbase + max(1.2, style.font_size * 0.14)
            snap_baseline_y = min(ref_baseline, line_y - 1.4)
        elif rule_kind in (".", "…", "·", "•"):
            # Dots sit right on the baseline; float typed text cleanly just above them
            line_y = rbase
            snap_baseline_y = rbase - max(2.0, style.font_size * 0.20)
        else:
            # Dashes sit slightly above baseline
            line_y = rbase - style.font_size * 0.15
            snap_baseline_y = line_y - max(2.0, style.font_size * 0.18)

        # Ensure snap_x never overflows past the end of short rules (e.g. "___/___/____")
        if snap_x >= rx1 - 4.0:
            snap_x = rx0 + 1.5

        fields.append(
            FillField(
                x0=rx0,
                x1=rx1,
                line_y=line_y,
                snap_x=snap_x,
                snap_baseline_y=snap_baseline_y,
                source="text_rule",
                style=style,
                label_text=label_text,
            )
        )

    return spans, fields


def _merge_collinear_segments(
    segments: list[tuple[float, float, float]],
    coord_tol: float = 2.0,
    gap_tol: float = 2.5,
) -> list[tuple[float, float, float]]:
    """Cluster segments by fixed coordinate (y for hlines, x for vlines) and merge touching spans.

    Each tuple is (fixed_coord, span_start, span_end).
    """
    if not segments:
        return []
    ordered = sorted(segments, key=lambda s: (s[0], s[1]))
    clusters: list[list[tuple[float, float, float]]] = []
    for seg in ordered:
        if clusters and abs(seg[0] - clusters[-1][0][0]) <= coord_tol:
            clusters[-1].append(seg)
        else:
            clusters.append([seg])

    merged: list[tuple[float, float, float]] = []
    for group in clusters:
        avg_c = sum(s[0] for s in group) / len(group)
        group.sort(key=lambda s: s[1])
        cur_a, cur_b = group[0][1], group[0][2]
        for _, a, b in group[1:]:
            if a <= cur_b + gap_tol:
                cur_b = max(cur_b, b)
            else:
                merged.append((avg_c, cur_a, cur_b))
                cur_a, cur_b = a, b
        merged.append((avg_c, cur_a, cur_b))
    return merged


def _is_visible_pdf_color(color: object) -> bool:
    """Return False for white/near-white colors (e.g. invisible paper-white background rects)."""
    if color is None:
        return True
    if isinstance(color, (int, float)):
        return float(color) < 0.92
    if isinstance(color, (list, tuple)):
        vals = [float(v) for v in color if isinstance(v, (int, float))]
        if len(vals) == 1:
            return vals[0] < 0.92
        if len(vals) == 3:
            lum = 0.299 * vals[0] + 0.587 * vals[1] + 0.114 * vals[2]
            return lum < 0.92
        if len(vals) == 4:
            c, m, y, k = vals
            r = (1.0 - c) * (1.0 - k)
            g = (1.0 - m) * (1.0 - k)
            b = (1.0 - y) * (1.0 - k)
            return (0.299 * r + 0.587 * g + 0.114 * b) < 0.92
    return True


def _extract_table_cells_and_vector_lines(
    lt_page: LTPage,
    spans: list[TextSpan],
    default_style: TextStyle,
) -> tuple[list[FillField], list[FillField]]:
    """Extract empty table cells (reconstructed from vector grids) and standalone horizontal rules."""
    px0, py0, px1, py1 = lt_page.bbox
    page_w = px1 - px0
    page_h = py1 - py0

    raw_h: list[tuple[float, float, float]] = []  # (y, x0, x1)
    raw_v: list[tuple[float, float, float]] = []  # (x, y0, y1)

    for el in _iter_elements(lt_page):
        if isinstance(el, LTLine):
            if not getattr(el, "stroke", True) or not _is_visible_pdf_color(getattr(el, "stroking_color", 0)):
                continue
            x0, x1 = float(el.x0) - px0, float(el.x1) - px0
            y0, y1 = py1 - float(el.y1), py1 - float(el.y0)
            if abs(y1 - y0) <= 2.5 and (x1 - x0) >= 8.0:
                raw_h.append(((y0 + y1) / 2.0, x0, x1))
            elif abs(x1 - x0) <= 2.5 and (y1 - y0) >= 8.0:
                raw_v.append(((x0 + x1) / 2.0, y0, y1))
        elif isinstance(el, LTRect):
            has_visible_stroke = bool(getattr(el, "stroke", False)) and _is_visible_pdf_color(
                getattr(el, "stroking_color", 0)
            )
            has_visible_fill = bool(getattr(el, "fill", False)) and _is_visible_pdf_color(
                getattr(el, "non_stroking_color", 0)
            )
            x0, x1 = float(el.x0) - px0, float(el.x1) - px0
            y0, y1 = py1 - float(el.y1), py1 - float(el.y0)
            w, h = x1 - x0, y1 - y0
            if h <= 3.0 and w >= 10.0 and (has_visible_stroke or has_visible_fill):
                raw_h.append(((y0 + y1) / 2.0, x0, x1))
            elif w <= 3.0 and h >= 8.0 and (has_visible_stroke or has_visible_fill):
                raw_v.append(((x0 + x1) / 2.0, y0, y1))
            elif w >= 16.0 and h >= 10.0 and has_visible_stroke:
                # 4-sided stroked rectangle box can form a table cell
                raw_h.append((y0, x0, x1))
                raw_h.append((y1, x0, x1))
                raw_v.append((x0, y0, y1))
                raw_v.append((x1, y0, y1))
        elif isinstance(el, LTCurve) and len(getattr(el, "pts", ())) == 2:
            if not getattr(el, "stroke", True) or not _is_visible_pdf_color(getattr(el, "stroking_color", 0)):
                continue
            x0, x1 = float(el.x0) - px0, float(el.x1) - px0
            y0, y1 = py1 - float(el.y1), py1 - float(el.y0)
            if abs(y1 - y0) <= 2.5 and (x1 - x0) >= 8.0:
                raw_h.append(((y0 + y1) / 2.0, x0, x1))
            elif abs(x1 - x0) <= 2.5 and (y1 - y0) >= 8.0:
                raw_v.append(((x0 + x1) / 2.0, y0, y1))

    h_segs = _merge_collinear_segments(raw_h)
    v_segs = _merge_collinear_segments(raw_v)

    # --- 1. Reconstruct elementary rectangular table cells ---
    tol = 2.5

    def has_h(y: float, xa: float, xb: float) -> bool:
        for hy, hx0, hx1 in h_segs:
            if abs(hy - y) <= tol and hx0 <= xa + tol and hx1 >= xb - tol:
                return True
        return False

    def has_v(x: float, ya: float, yb: float) -> bool:
        for vx, vy0, vy1 in v_segs:
            if abs(vx - x) <= tol and vy0 <= ya + tol and vy1 >= yb - tol:
                return True
        return False

    # Unique sorted grid coordinates
    def _unique_coords(vals: list[float]) -> list[float]:
        out: list[float] = []
        for v in sorted(vals):
            if not out or abs(v - out[-1]) > tol:
                out.append(v)
        return out

    xs = _unique_coords([vx for vx, _, _ in v_segs])
    ys = _unique_coords([hy for hy, _, _ in h_segs])

    all_cells: list[tuple[float, float, float, float]] = []
    if len(xs) >= 2 and len(ys) >= 2:
        for j, y_top in enumerate(ys[:-1]):
            for i, x_left in enumerate(xs[:-1]):
                # Must have a vertical edge going down from (x_left, y_top)
                if not any(
                    abs(vx - x_left) <= tol and vy0 <= y_top + tol and vy1 >= y_top + 9.0
                    for vx, vy0, vy1 in v_segs
                ):
                    continue
                # Find nearest x_right that forms the top edge and has a downward vertical edge
                x_right: float | None = None
                for xr in xs[i + 1 :]:
                    if not has_h(y_top, x_left, xr):
                        break
                    if any(
                        abs(vx - xr) <= tol and vy0 <= y_top + tol and vy1 >= y_top + 9.0
                        for vx, vy0, vy1 in v_segs
                    ):
                        x_right = xr
                        break
                if x_right is None:
                    continue

                # Find nearest y_bot closing the cell on bottom, left, and right
                y_bot: float | None = None
                for yb in ys[j + 1 :]:
                    if not (has_v(x_left, y_top, yb) and has_v(x_right, y_top, yb)):
                        break
                    if has_h(yb, x_left, x_right):
                        y_bot = yb
                        break
                if y_bot is None:
                    continue

                cw = x_right - x_left
                ch = y_bot - y_top
                if 18.0 <= cw <= page_w * 0.88 and 11.0 <= ch <= 120.0:
                    all_cells.append((x_left, y_top, x_right, y_bot))

    # Classify cells into occupied (labels/headers) vs empty (fillable table cells)
    def _spans_in_box(bx0: float, by0: float, bx1: float, by1: float) -> list[TextSpan]:
        inside: list[TextSpan] = []
        for sp in spans:
            if not sp.text.strip():
                continue
            cx = (sp.x0 + sp.x1) / 2.0
            cy = (sp.y0 + sp.y1) / 2.0
            if (bx0 - 1.0) <= cx <= (bx1 + 1.0) and (by0 - 1.0) <= cy <= (by1 + 1.0):
                inside.append(sp)
        return inside

    cell_spans_map: dict[tuple[float, float, float, float], list[TextSpan]] = {
        cell: _spans_in_box(*cell) for cell in all_cells
    }

    table_fields: list[FillField] = []
    for cell in all_cells:
        if cell_spans_map[cell]:
            continue  # Already has text (header/label cell)
        cx0, cy0, cx1, cy1 = cell
        cw = cx1 - cx0
        ch = cy1 - cy0

        # Infer label & font style from adjacent left cell on the same row, or header cell above
        ref_spans: list[TextSpan] = []
        label_text = ""

        # 1) Check immediate left neighbor cell on the same row
        left_neighbors = [
            c
            for c in all_cells
            if abs(c[2] - cx0) <= tol + 1.0
            and abs(c[1] - cy0) <= tol + 2.0
            and abs(c[3] - cy1) <= tol + 2.0
            and cell_spans_map[c]
        ]
        if left_neighbors:
            left_text = " ".join(sp.text.strip() for sp in cell_spans_map[left_neighbors[0]])
            # Skip pure row-index cells like "1", "2", "3" so we fall back to column header above
            if not left_text.isdigit():
                ref_spans = cell_spans_map[left_neighbors[0]]
                label_text = left_text

        # 2) Otherwise look up the column for the nearest occupied header cell above
        if not ref_spans:
            above_candidates = [
                c
                for c in all_cells
                if c[3] <= cy0 + tol
                and (cy0 - c[3]) <= 180.0
                and min(cx1, c[2]) - max(cx0, c[0]) >= min(cw, c[2] - c[0]) * 0.5
                and cell_spans_map[c]
            ]
            if above_candidates:
                nearest_above = max(above_candidates, key=lambda c: c[3])
                ref_spans = cell_spans_map[nearest_above]
                label_text = " ".join(sp.text.strip() for sp in ref_spans)

        if ref_spans:
            # Prefer primary (largest non-superscript) span in the reference cell
            primary = max(ref_spans, key=lambda sp: sp.font_size)
            base_family = primary.font_name
            base_size = primary.font_size
            base_color = primary.color
        else:
            base_family = default_style.font_family
            base_size = default_style.font_size
            base_color = default_style.color

        # Keep table text crisp and comfortably sized for the cell height
        comfortable_size = max(base_size, 9.0) if ch >= 16.0 else base_size
        font_size = round(min(comfortable_size, max(7.0, ch * 0.58)), 1)
        style = TextStyle(
            font_family=base_family,
            font_size=font_size,
            bold=False,
            italic=False,
            color=base_color,
        )

        # Clean left padding and optical vertical centering inside the cell
        snap_x = cx0 + min(5.0, cw * 0.12)
        mid_y = (cy0 + cy1) / 2.0
        snap_baseline_y = mid_y + font_size * 0.34
        snap_baseline_y = max(cy0 + font_size + 1.0, min(cy1 - 2.5, snap_baseline_y))

        table_fields.append(
            FillField(
                x0=cx0,
                x1=cx1,
                line_y=cy1,
                snap_x=snap_x,
                snap_baseline_y=snap_baseline_y,
                source="table_cell",
                style=style,
                label_text=label_text,
                y0=cy0,
                y1=cy1,
            )
        )

    # --- 2. Extract standalone horizontal vector rules (excluding table cell borders!) ---
    def _is_table_border(ly: float, x0: float, x1: float) -> bool:
        for cx0, cy0, cx1, cy1 in all_cells:
            if (abs(ly - cy0) <= tol or abs(ly - cy1) <= tol) and min(x1, cx1) - max(x0, cx0) > 6.0:
                return True
        return False

    vector_fields: list[FillField] = []
    for ly, x0, x1 in h_segs:
        width = x1 - x0
        if width < 18.0 or width > page_w * 0.90:
            continue
        if ly < 14.0 or ly > page_h - 14.0:
            continue
        if _is_table_border(ly, x0, x1):
            continue

        # Skip decorative header/section divider rules that already have text sitting directly above them
        covered_width = 0.0
        for sp in spans:
            if not sp.text.strip():
                continue
            if (ly - max(22.0, sp.font_size * 1.4)) <= sp.baseline_y <= (ly + 2.0):
                overlap = min(x1, sp.x1) - max(x0, sp.x0)
                if overlap > 0:
                    covered_width += overlap
        if covered_width > width * 0.25:
            continue

        label = _find_preceding_label(spans, x0, ly - 2.0, default_style.font_size)
        if label is not None:
            style = TextStyle(
                font_family=label.font_name,
                font_size=label.font_size,
                bold=False,
                italic=False,
                color=label.color,
            )
            label_text = label.text
            gap = max(3.5, style.font_size * 0.30)
            snap_x = max(x0 + 2.0, label.x1 + gap) if (x0 - label.x1) < gap else (x0 + 2.0)
            if abs(label.baseline_y - (ly - 2.0)) <= 4.0:
                snap_baseline_y = min(label.baseline_y, ly - 1.8)
            else:
                snap_baseline_y = ly - 2.0
        else:
            below_label = _find_label_below(spans, x0, x1, ly)
            style = default_style.clone()
            label_text = below_label.text if below_label is not None else ""
            snap_x = x0 + 2.0
            snap_baseline_y = ly - 2.0

        if snap_x >= x1 - 4.0:
            snap_x = x0 + 1.5

        vector_fields.append(
            FillField(
                x0=x0,
                x1=x1,
                line_y=ly,
                snap_x=snap_x,
                snap_baseline_y=snap_baseline_y,
                source="vector_line",
                style=style,
                label_text=label_text,
            )
        )

    return table_fields, vector_fields


def _find_label_below(
    spans: list[TextSpan],
    rule_x0: float,
    rule_x1: float,
    line_y: float,
) -> TextSpan | None:
    """Find a caption directly beneath a standalone underline (e.g. 'Firma del richiedente')."""
    best: TextSpan | None = None
    best_dist = 9999.0
    for sp in spans:
        if not sp.text.strip():
            continue
        dy = sp.y0 - line_y
        if -1.0 <= dy <= 16.0:
            overlap = min(rule_x1, sp.x1) - max(rule_x0, sp.x0)
            if overlap > 8.0 and dy < best_dist:
                best_dist = dy
                best = sp
    return best


def _find_preceding_label(
    spans: list[TextSpan],
    rule_x0: float,
    ref_baseline_y: float,
    ref_size: float,
) -> TextSpan | None:
    """Find the closest non-empty text span immediately to the left on the same horizontal line."""
    best: TextSpan | None = None
    best_dist = 9999.0
    v_tol = max(6.0, ref_size * 0.75)

    for sp in spans:
        if not sp.text.strip():
            continue
        if abs(sp.baseline_y - ref_baseline_y) > v_tol:
            continue
        # Label ends before (or very slightly overlapping) the start of the rule
        dx = rule_x0 - sp.x1
        if -6.0 <= dx <= 40.0:
            dist = abs(dx) + abs(sp.baseline_y - ref_baseline_y) * 1.5
            if dist < best_dist:
                best_dist = dist
                best = sp
    return best


def _compute_modal_style(spans: list[TextSpan], resolver: FontResolver) -> TextStyle:
    """Compute the dominant body-text style on the page, ignoring giant titles/tiny footnotes."""
    if not spans:
        return TextStyle(font_family=resolver.default_sans(), font_size=11.0)

    def _tally(candidates: list[TextSpan]) -> TextStyle | None:
        counter: Counter[tuple[str, float, bool, tuple[float, float, float]]] = Counter()
        for sp in candidates:
            weight = len(sp.text.strip())
            if weight <= 0:
                continue
            key = (sp.font_name, round(sp.font_size * 2.0) / 2.0, sp.italic, sp.color)
            counter[key] += weight
        if not counter:
            return None
        (family, size, italic, color), _ = counter.most_common(1)[0]
        return TextStyle(
            font_family=family,
            font_size=size,
            bold=False,
            italic=italic,
            color=color,
        )

    body_spans = [sp for sp in spans if 7.5 <= sp.font_size <= 15.0]
    chosen = _tally(body_spans) or _tally(spans)
    return chosen or TextStyle(font_family=resolver.default_sans(), font_size=11.0)


def analyze_page(
    pdf_path: Path,
    page_index: int,
    resolver: FontResolver | None = None,
) -> PageLayout:
    """Analyze one PDF page to extract text spans, modal font style, and fillable underlines."""
    resolver = resolver or FontResolver()
    laparams = LAParams(
        char_margin=2.0,
        line_margin=0.4,
        word_margin=0.15,
        detect_vertical=False,
    )

    lt_page: LTPage | None = None
    for page in extract_pages(str(pdf_path), page_numbers=[page_index], laparams=laparams):
        lt_page = page
        break

    if lt_page is None:
        return PageLayout(
            page_index=page_index,
            width=595.0,
            height=842.0,
            is_scanned=True,
            default_style=TextStyle(font_family=resolver.default_sans(), font_size=11.0),
        )

    px0, py0, px1, py1 = lt_page.bbox
    width = float(px1 - px0)
    height = float(py1 - py0)

    spans, text_fields = _extract_spans_and_text_rules(lt_page, resolver)
    is_scanned = len(spans) == 0
    default_style = _compute_modal_style(spans, resolver)
    table_fields, vector_fields = _extract_table_cells_and_vector_lines(lt_page, spans, default_style)

    # Combine fields: table cells + text rules + non-overlapping standalone vector rules
    all_fields = list(table_fields) + list(text_fields)
    for vf in vector_fields:
        overlaps_existing = any(
            abs(vf.line_y - tf.line_y) <= 4.0 and vf.x0 <= tf.x1 and vf.x1 >= tf.x0
            for tf in text_fields
        )
        if not overlaps_existing:
            all_fields.append(vf)

    return PageLayout(
        page_index=page_index,
        width=width,
        height=height,
        is_scanned=is_scanned,
        default_style=default_style,
        spans=spans,
        fill_fields=all_fields,
    )


def find_snap_target(
    layout: PageLayout | None,
    x: float,
    y: float,
    allow_snap: bool = True,
    fallback_style: TextStyle | None = None,
) -> SnapResult:
    """Resolve the best insertion coordinates and typography near cursor (x, y) in PDF points."""
    if layout is None:
        style = fallback_style.clone() if fallback_style else TextStyle(font_family="Sans", font_size=11.0)
        return SnapResult(x=x, baseline_y=y, style=style, snapped=False)

    # 1. Check table cells and fillable underline/rule fields when snapping is enabled
    if allow_snap and layout.fill_fields:
        # 1a. Exact containment inside an empty table cell takes highest priority
        matching_cells = [
            f
            for f in layout.fill_fields
            if f.source == "table_cell"
            and f.y0 is not None
            and f.y1 is not None
            and f.x0 <= x <= f.x1
            and f.y0 <= y <= f.y1
        ]
        if matching_cells:
            cell = min(matching_cells, key=lambda c: c.width * c.height)
            # Snap X to clean left padding (or respect deliberate far-right clicks in very wide cells)
            if cell.width <= 200.0 or (x - cell.x0) <= max(65.0, cell.width * 0.45):
                target_x = cell.snap_x
            else:
                target_x = max(cell.snap_x, x)
            return SnapResult(
                x=target_x,
                baseline_y=cell.snap_baseline_y,
                style=cell.style.clone(),
                snapped=True,
                field=cell,
                guide_x0=cell.x0,
                guide_x1=cell.x1,
                guide_y=cell.line_y,
            )

        # 1b. Check underline / dotted / vector-line fields
        best_field: FillField | None = None
        best_score = 9999.0
        for field in layout.fill_fields:
            if field.source == "table_cell":
                continue
            above_tol = max(20.0, field.style.font_size * 1.8)
            below_tol = 9.0
            if (field.x0 - 10.0) <= x <= (field.x1 + 8.0) and (
                field.line_y - above_tol
            ) <= y <= (field.line_y + below_tol):
                score = abs(y - field.snap_baseline_y)
                if score < best_score:
                    best_score = score
                    best_field = field

        if best_field is not None:
            # Snap X to right after preceding label if clicking in the left zone (or on compact fields)
            snap_start_zone = max(55.0, best_field.width * 0.42)
            if best_field.width <= 180.0 or (x - best_field.x0) <= snap_start_zone:
                target_x = best_field.snap_x
            else:
                target_x = max(best_field.snap_x, x)
            return SnapResult(
                x=target_x,
                baseline_y=best_field.snap_baseline_y,
                style=best_field.style.clone(),
                snapped=True,
                field=best_field,
                guide_x0=best_field.x0,
                guide_x1=best_field.x1,
                guide_y=best_field.line_y,
            )

    # 2. Check nearby text span to the left on the same line (for style + soft baseline snap)
    nearest_left: TextSpan | None = None
    nearest_dist = 9999.0
    for sp in layout.spans:
        if abs(sp.baseline_y - y) <= max(11.0, sp.font_size * 1.1):
            dx = x - sp.x1
            if -4.0 <= dx <= 90.0:
                score = abs(dx) + abs(sp.baseline_y - y) * 2.5
                if score < nearest_dist:
                    nearest_dist = score
                    nearest_left = sp

    if nearest_left is not None:
        style = TextStyle(
            font_family=nearest_left.font_name,
            font_size=nearest_left.font_size,
            bold=False,
            italic=nearest_left.italic,
            color=nearest_left.color,
        )
        if allow_snap and abs(y - nearest_left.baseline_y) <= 8.0:
            gap = max(3.5, style.font_size * 0.30)
            target_x = max(x, nearest_left.x1 + gap) if (x - nearest_left.x1) < gap + 12.0 else x
            return SnapResult(
                x=target_x,
                baseline_y=nearest_left.baseline_y,
                style=style,
                snapped=True,
                field=None,
                guide_x0=target_x,
                guide_x1=target_x + 70.0,
                guide_y=nearest_left.baseline_y + 1.5,
            )
        return SnapResult(x=x, baseline_y=y, style=style, snapped=False)

    # 3. Fallback to modal page style (or user's last style on scanned pages)
    if layout.is_scanned and fallback_style is not None:
        style = fallback_style.clone()
    else:
        style = layout.default_style.clone()
    return SnapResult(x=x, baseline_y=y, style=style, snapped=False)


def find_signature_snap(
    layout: PageLayout | None,
    x: float,
    y: float,
    width: float,
    height: float,
    baseline_ratio: float = 0.88,
) -> tuple[float, float, FillField | None]:
    """Softly snap a signature being dragged onto a nearby signature underline."""
    if layout is None or not layout.fill_fields:
        return x, y, None

    ratio = max(0.40, min(1.15, float(baseline_ratio)))
    sig_cx = x + width / 2.0
    sig_baseline = y + height * ratio

    best_field: FillField | None = None
    best_dist = 9999.0
    for field in layout.fill_fields:
        if field.source == "table_cell":
            continue
        if field.width < 45.0:
            continue
        in_x = (field.x0 - 20.0) <= sig_cx <= (field.x1 + 20.0)
        dy = abs(sig_baseline - field.line_y)
        is_sig_hint = any(h in field.label_text.lower() for h in SIGNATURE_LABEL_HINTS)
        threshold = 18.0 if is_sig_hint else 10.0
        if in_x and dy <= threshold and dy < best_dist:
            best_dist = dy
            best_field = field

    if best_field is None:
        return x, y, None

    snapped_y = best_field.line_y - height * ratio
    field_cx = (best_field.x0 + best_field.x1) / 2.0
    snapped_x = (field_cx - width / 2.0) if abs(sig_cx - field_cx) <= 16.0 else x
    return snapped_x, snapped_y, best_field

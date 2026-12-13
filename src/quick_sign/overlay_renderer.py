"""Shared WYSIWYG Cairo + PangoCairo renderer for GTK Canvas and PDF Exporter."""

from __future__ import annotations

from pathlib import Path
import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402

from .models import Annotation, PlacedCheck, PlacedSignature, PlacedText, TextStyle


class SurfaceCache:
    """Caches Cairo PNG ImageSurfaces for signature files."""

    def __init__(self) -> None:
        self._cache: dict[tuple[str, float], cairo.ImageSurface] = {}

    def get(self, path: Path) -> cairo.ImageSurface | None:
        if not path.exists():
            return None
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return None
        key = (str(path), mtime)
        surf = self._cache.get(key)
        if surf is not None:
            return surf
        try:
            surf = cairo.ImageSurface.create_from_png(str(path))
        except (cairo.Error, OSError):
            return None
        self._cache[key] = surf
        return surf

    def clear(self) -> None:
        self._cache.clear()


def build_pango_layout(
    cr: cairo.Context,
    text: str,
    style: TextStyle,
) -> Pango.Layout:
    """Create a Pango.Layout sized in exact user units (PDF points), independent of screen DPI."""
    layout = PangoCairo.create_layout(cr)
    font_desc = Pango.FontDescription()
    font_desc.set_family(style.font_family or "Sans")
    font_desc.set_absolute_size(max(4.0, float(style.font_size)) * Pango.SCALE)
    font_desc.set_weight(Pango.Weight.BOLD if style.bold else Pango.Weight.NORMAL)
    font_desc.set_style(Pango.Style.ITALIC if style.italic else Pango.Style.NORMAL)
    layout.set_font_description(font_desc)
    layout.set_text(text if text else " ", -1)
    return layout


def measure_text_bbox(
    cr: cairo.Context,
    ann: PlacedText,
) -> tuple[float, float, float, float]:
    """Return visual bounding box (x0, y0, x1, y1) in PDF points for a PlacedText."""
    layout = build_pango_layout(cr, ann.text or "Testo", ann.style)
    baseline_offset = layout.get_baseline() / Pango.SCALE
    ink_rect, logical_rect = layout.get_extents()
    width = max(12.0, logical_rect.width / Pango.SCALE)
    height = max(ann.style.font_size, logical_rect.height / Pango.SCALE)
    x0 = ann.x
    y0 = ann.baseline_y - baseline_offset
    return (x0, y0, x0 + width, y0 + height)


def measure_annotation_bbox(
    cr: cairo.Context,
    ann: Annotation,
) -> tuple[float, float, float, float]:
    """Return visual bounding box (x0, y0, x1, y1) in PDF points for any annotation."""
    if isinstance(ann, PlacedSignature):
        return (ann.x, ann.y, ann.x + ann.width, ann.y + ann.height)
    if isinstance(ann, PlacedText):
        return measure_text_bbox(cr, ann)
    if isinstance(ann, PlacedCheck):
        half = ann.size * 0.65
        return (ann.cx - half, ann.cy - half, ann.cx + half, ann.cy + half)
    return (0.0, 0.0, 0.0, 0.0)


def draw_signature(
    cr: cairo.Context,
    ann: PlacedSignature,
    surface_cache: SurfaceCache | None = None,
) -> None:
    """Draw a PlacedSignature into Cairo context in PDF point coordinates."""
    surf = (
        surface_cache.get(ann.image_path)
        if surface_cache is not None
        else (
            cairo.ImageSurface.create_from_png(str(ann.image_path))
            if ann.image_path.exists()
            else None
        )
    )
    if surf is None:
        return
    img_w = surf.get_width()
    img_h = surf.get_height()
    if img_w <= 0 or img_h <= 0:
        return

    cr.save()
    cr.translate(ann.x, ann.y)
    cr.scale(ann.width / img_w, ann.height / img_h)
    cr.set_source_surface(surf, 0, 0)
    pattern = cr.get_source()
    pattern.set_filter(cairo.FILTER_BEST)
    if ann.opacity < 0.999:
        cr.paint_with_alpha(ann.opacity)
    else:
        cr.paint()
    cr.restore()


def draw_text(cr: cairo.Context, ann: PlacedText) -> None:
    """Draw a PlacedText anchored at (ann.x, ann.baseline_y)."""
    if not ann.text:
        return
    cr.save()
    layout = build_pango_layout(cr, ann.text, ann.style)
    baseline_offset = layout.get_baseline() / Pango.SCALE
    r, g, b = ann.style.color
    cr.set_source_rgb(r, g, b)
    cr.move_to(ann.x, ann.baseline_y - baseline_offset)
    PangoCairo.show_layout(cr, layout)
    cr.restore()


def draw_check(cr: cairo.Context, ann: PlacedCheck) -> None:
    """Draw a crisp vector checkmark ('✓') or cross ('✗') centered at (cx, cy)."""
    cr.save()
    r, g, b = ann.color
    cr.set_source_rgb(r, g, b)
    s = ann.size
    cr.set_line_width(max(1.2, s * 0.14))
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)

    if ann.symbol == "✗":
        half = s * 0.36
        cr.move_to(ann.cx - half, ann.cy - half)
        cr.line_to(ann.cx + half, ann.cy + half)
        cr.move_to(ann.cx + half, ann.cy - half)
        cr.line_to(ann.cx - half, ann.cy + half)
        cr.stroke()
    else:
        # Clean checkmark proportions
        cr.move_to(ann.cx - s * 0.38, ann.cy + s * 0.02)
        cr.line_to(ann.cx - s * 0.10, ann.cy + s * 0.34)
        cr.line_to(ann.cx + s * 0.42, ann.cy - s * 0.34)
        cr.stroke()
    cr.restore()


def draw_annotation(
    cr: cairo.Context,
    ann: Annotation,
    surface_cache: SurfaceCache | None = None,
) -> None:
    """Draw any supported annotation onto a Cairo context in visual PDF point coordinates."""
    if isinstance(ann, PlacedSignature):
        draw_signature(cr, ann, surface_cache=surface_cache)
    elif isinstance(ann, PlacedText):
        draw_text(cr, ann)
    elif isinstance(ann, PlacedCheck):
        draw_check(cr, ann)

"""Adw.Dialog for editing a saved signature's settings (name and visual baseline offset)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ..i18n import _
from ..models import SignatureItem


ACCENT_RGB = (0.208, 0.518, 0.894)


def draw_signature_baseline_preview(
    cr: cairo.Context,
    width: int,
    height: int,
    surface: cairo.ImageSurface | None,
    baseline_ratio: float,
    checkerboard: bool = False,
) -> None:
    """Draw a signature preview with a live horizontal baseline guide line."""
    if checkerboard:
        tile = 10
        for y in range(0, height, tile):
            for x in range(0, width, tile):
                light = ((x // tile) + (y // tile)) % 2 == 0
                c = 0.96 if light else 0.89
                cr.set_source_rgb(c, c, c)
                cr.rectangle(x, y, tile, tile)
                cr.fill()
    else:
        cr.set_source_rgb(0.98, 0.98, 0.98)
        cr.paint()

    if surface is None:
        return
    sw, sh = surface.get_width(), surface.get_height()
    if sw <= 0 or sh <= 0:
        return

    pad_x = 24
    pad_y = 22
    avail_w = max(1, width - pad_x * 2)
    avail_h = max(1, height - pad_y * 2)
    scale = min(avail_w / sw, avail_h / sh)
    draw_w = sw * scale
    draw_h = sh * scale
    ox = (width - draw_w) / 2.0
    oy = (height - draw_h) / 2.0

    # Draw baseline guide behind/across the signature
    line_y = oy + draw_h * baseline_ratio
    cr.save()
    r, g, b = ACCENT_RGB
    cr.set_source_rgba(r, g, b, 0.85)
    cr.set_line_width(1.6)
    cr.set_dash([6.0, 4.0])
    cr.move_to(14, line_y)
    cr.line_to(width - 14, line_y)
    cr.stroke()
    cr.restore()

    # Draw the signature itself
    cr.save()
    cr.translate(ox, oy)
    cr.scale(scale, scale)
    cr.set_source_surface(surface, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_BEST)
    cr.paint()
    cr.restore()


class SignatureSettingsDialog(Adw.Dialog):
    """Settings dialog for an existing signature: rename and calibrate baseline offset."""

    def __init__(
        self,
        item: SignatureItem,
        image_path: Path,
        on_save: Callable[[str, float], None],
    ) -> None:
        super().__init__()
        self.set_title(_("Signature Settings"))
        self.set_content_width(460)
        self.set_content_height(430)

        self._item = item
        self._on_save = on_save
        self._baseline_ratio = item.baseline_ratio
        self._surface: cairo.ImageSurface | None = None
        if image_path.exists():
            try:
                self._surface = cairo.ImageSurface.create_from_png(str(image_path))
            except (cairo.Error, OSError):
                self._surface = None

        self._build_ui()

    def _build_ui(self) -> None:
        toolbar_view = Adw.ToolbarView()

        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(False)
        header.set_show_start_title_buttons(False)

        cancel_btn = Gtk.Button(label=_("Cancel"))
        cancel_btn.connect("clicked", lambda *_: self.close())
        header.pack_start(cancel_btn)

        save_btn = Gtk.Button(label=_("Save"))
        save_btn.add_css_class("suggested-action")
        save_btn.connect("clicked", self._on_save_clicked)
        header.pack_end(save_btn)

        toolbar_view.add_top_bar(header)

        clamp = Adw.Clamp()
        clamp.set_maximum_size(440)
        clamp.set_margin_top(12)
        clamp.set_margin_bottom(18)
        clamp.set_margin_start(16)
        clamp.set_margin_end(16)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)

        # Live baseline preview
        frame = Gtk.Frame()
        frame.add_css_class("card")
        self._preview_area = Gtk.DrawingArea()
        self._preview_area.set_content_height(150)
        self._preview_area.set_hexpand(True)
        self._preview_area.set_draw_func(self._draw_preview)
        frame.set_child(self._preview_area)
        box.append(frame)

        group = Adw.PreferencesGroup()

        self._name_row = Adw.EntryRow(title=_("Signature Name"))
        self._name_row.set_text(self._item.name)
        self._name_row.connect("entry-activated", self._on_save_clicked)
        group.add(self._name_row)

        # Baseline offset slider (-15% above line to +55% below line)
        offset_pct = round((1.0 - self._baseline_ratio) * 100.0)
        baseline_row = Adw.ActionRow(
            title=_("Baseline Offset"),
            subtitle=_("Align the dashed line with where your signature rests"),
        )
        ctrl_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        ctrl_box.set_valign(Gtk.Align.CENTER)

        self._offset_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -15, 55, 1)
        self._offset_scale.set_value(offset_pct)
        self._offset_scale.set_size_request(140, -1)
        self._offset_scale.connect("value-changed", self._on_offset_changed)
        ctrl_box.append(self._offset_scale)

        self._offset_label = Gtk.Label(label=f"{offset_pct:+d}%" if offset_pct != 0 else "0%")
        self._offset_label.set_width_chars(5)
        self._offset_label.add_css_class("dim-label")
        ctrl_box.append(self._offset_label)

        baseline_row.add_suffix(ctrl_box)
        group.add(baseline_row)

        box.append(group)
        clamp.set_child(box)
        toolbar_view.set_content(clamp)
        self.set_child(toolbar_view)

    def _on_offset_changed(self, scale: Gtk.Scale) -> None:
        pct = int(round(scale.get_value()))
        self._baseline_ratio = max(0.40, min(1.15, 1.0 - pct / 100.0))
        self._offset_label.set_label(f"{pct:+d}%" if pct != 0 else "0%")
        self._preview_area.queue_draw()

    def _draw_preview(
        self,
        _area: Gtk.DrawingArea,
        cr: cairo.Context,
        width: int,
        height: int,
    ) -> None:
        draw_signature_baseline_preview(
            cr,
            width,
            height,
            self._surface,
            self._baseline_ratio,
            checkerboard=False,
        )

    def _on_save_clicked(self, *_args) -> None:
        name = self._name_row.get_text().strip() or self._item.name
        ratio = self._baseline_ratio
        self.close()
        self._on_save(name, ratio)

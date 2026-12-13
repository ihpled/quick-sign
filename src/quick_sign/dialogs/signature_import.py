"""Adw.Dialog for importing a signature image with live background cleanup preview."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import cairo
import gi
from PIL import Image

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ..i18n import _
from ..image_cleanup import (
    CleanupOptions,
    InkColor,
    has_significant_transparency,
    load_signature_image,
    process_signature_image,
)
from .signature_settings import draw_signature_baseline_preview


def pil_to_cairo_surface(image: Image.Image) -> cairo.ImageSurface:
    """Convert a PIL RGBA image to a premultiplied ARGB32 Cairo ImageSurface."""
    rgba = image.convert("RGBA")
    w, h = rgba.size
    # Cairo ARGB32 on little-endian stores bytes as B, G, R, A premultiplied
    raw = rgba.tobytes()
    out = bytearray(len(raw))
    for i in range(0, len(raw), 4):
        r, g, b, a = raw[i], raw[i + 1], raw[i + 2], raw[i + 3]
        if a == 255:
            out[i] = b
            out[i + 1] = g
            out[i + 2] = r
            out[i + 3] = 255
        elif a == 0:
            out[i] = out[i + 1] = out[i + 2] = out[i + 3] = 0
        else:
            out[i] = (b * a + 127) // 255
            out[i + 1] = (g * a + 127) // 255
            out[i + 2] = (r * a + 127) // 255
            out[i + 3] = a
    stride = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_ARGB32, w)
    return cairo.ImageSurface.create_for_data(out, cairo.FORMAT_ARGB32, w, h, stride)


class SignatureImportDialog(Adw.Dialog):
    """Interactive import & cleanup dialog for adding a signature to the library."""

    def __init__(
        self,
        source_path: Path,
        on_confirm: Callable[[str, Image.Image, float], None],
    ) -> None:
        super().__init__()
        self.set_title(_("Import Signature"))
        self.set_content_width(480)
        self.set_content_height(660)

        self._source_path = Path(source_path)
        self._on_confirm = on_confirm
        self._raw_image = load_signature_image(self._source_path)
        self._baseline_ratio: float = 0.88

        # Smart default: auto-enable background removal only if image isn't already transparent
        already_transparent = has_significant_transparency(self._raw_image)
        self._options = CleanupOptions(
            remove_background=not already_transparent,
            threshold=215,
            autocrop=True,
            ink_color="original",
        )
        self._processed_image: Image.Image = self._raw_image
        self._preview_surface: cairo.ImageSurface | None = None

        self._build_ui()
        self._update_preview()

    def _build_ui(self) -> None:
        toolbar_view = Adw.ToolbarView()

        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(False)
        header.set_show_start_title_buttons(False)

        cancel_btn = Gtk.Button(label=_("Cancel"))
        cancel_btn.connect("clicked", lambda *_: self.close())
        header.pack_start(cancel_btn)

        self._save_btn = Gtk.Button(label=_("Save Signature"))
        self._save_btn.add_css_class("suggested-action")
        self._save_btn.connect("clicked", self._on_save_clicked)
        header.pack_end(self._save_btn)

        toolbar_view.add_top_bar(header)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        clamp = Adw.Clamp()
        clamp.set_maximum_size(460)
        clamp.set_margin_top(12)
        clamp.set_margin_bottom(18)
        clamp.set_margin_start(16)
        clamp.set_margin_end(16)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)

        # Live preview area on checkerboard background
        frame = Gtk.Frame()
        frame.add_css_class("card")
        self._preview_area = Gtk.DrawingArea()
        self._preview_area.set_content_height(145)
        self._preview_area.set_hexpand(True)
        self._preview_area.set_draw_func(self._draw_preview)
        frame.set_child(self._preview_area)
        box.append(frame)

        # Metadata group
        name_group = Adw.PreferencesGroup()
        self._name_row = Adw.EntryRow(title=_("Signature Name"))
        default_name = self._source_path.stem.replace("_", " ").replace("-", " ").strip().title()
        self._name_row.set_text(default_name or _("My Signature"))
        self._name_row.connect("entry-activated", self._on_save_clicked)
        name_group.add(self._name_row)
        box.append(name_group)

        # Cleanup options group
        cleanup_group = Adw.PreferencesGroup(title=_("Automatic Cleanup"))

        self._bg_switch = Adw.SwitchRow(
            title=_("Remove Light Background"),
            subtitle=_("Makes white paper from scans or photos transparent"),
        )
        self._bg_switch.set_active(self._options.remove_background)
        self._bg_switch.connect("notify::active", self._on_options_changed)
        cleanup_group.add(self._bg_switch)

        # Threshold slider row
        threshold_row = Adw.ActionRow(
            title=_("Background Sensitivity"),
            subtitle=_("Lower for shaded photos, higher for faint strokes"),
        )
        self._threshold_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 130, 250, 5
        )
        self._threshold_scale.set_value(self._options.threshold)
        self._threshold_scale.set_size_request(150, -1)
        self._threshold_scale.set_valign(Gtk.Align.CENTER)
        self._threshold_scale.set_sensitive(self._options.remove_background)
        self._threshold_scale.connect("value-changed", self._on_options_changed)
        threshold_row.add_suffix(self._threshold_scale)
        cleanup_group.add(threshold_row)

        self._crop_switch = Adw.SwitchRow(
            title=_("Auto-Crop Margins"),
            subtitle=_("Trims empty space around the signature"),
        )
        self._crop_switch.set_active(self._options.autocrop)
        self._crop_switch.connect("notify::active", self._on_options_changed)
        cleanup_group.add(self._crop_switch)

        # Ink color selector
        ink_row = Adw.ComboRow(title=_("Ink Color"))
        ink_model = Gtk.StringList.new([_("Original"), _("Black"), _("Ink Blue")])
        ink_row.set_model(ink_model)
        ink_row.set_selected(0)
        ink_row.connect("notify::selected", self._on_options_changed)
        self._ink_row = ink_row
        cleanup_group.add(ink_row)

        # Baseline offset slider with live dashed line on preview
        baseline_row = Adw.ActionRow(
            title=_("Baseline Offset"),
            subtitle=_("Align the dashed line with where your signature rests"),
        )
        ctrl_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        ctrl_box.set_valign(Gtk.Align.CENTER)
        self._baseline_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -15, 55, 1)
        self._baseline_scale.set_value(12)
        self._baseline_scale.set_size_request(130, -1)
        self._baseline_scale.connect("value-changed", self._on_baseline_changed)
        ctrl_box.append(self._baseline_scale)
        self._baseline_label = Gtk.Label(label="+12%")
        self._baseline_label.set_width_chars(5)
        self._baseline_label.add_css_class("dim-label")
        ctrl_box.append(self._baseline_label)
        baseline_row.add_suffix(ctrl_box)
        cleanup_group.add(baseline_row)

        box.append(cleanup_group)
        clamp.set_child(box)
        scroll.set_child(clamp)
        toolbar_view.set_content(scroll)
        self.set_child(toolbar_view)

    def _on_options_changed(self, *_args) -> None:
        self._options.remove_background = self._bg_switch.get_active()
        self._threshold_scale.set_sensitive(self._options.remove_background)
        self._options.threshold = int(self._threshold_scale.get_value())
        self._options.autocrop = self._crop_switch.get_active()
        ink_map: list[InkColor] = ["original", "black", "blue"]
        idx = self._ink_row.get_selected()
        self._options.ink_color = ink_map[idx] if 0 <= idx < len(ink_map) else "original"
        self._update_preview()

    def _update_preview(self) -> None:
        # Process a preview-sized copy quickly
        preview_opts = CleanupOptions(
            remove_background=self._options.remove_background,
            threshold=self._options.threshold,
            softness=self._options.softness,
            autocrop=self._options.autocrop,
            ink_color=self._options.ink_color,
            max_dimension=700,
        )
        preview_img = process_signature_image(self._raw_image, preview_opts)
        self._preview_surface = pil_to_cairo_surface(preview_img)
        self._preview_area.queue_draw()

    def _on_baseline_changed(self, scale: Gtk.Scale) -> None:
        pct = int(round(scale.get_value()))
        self._baseline_ratio = max(0.40, min(1.15, 1.0 - pct / 100.0))
        self._baseline_label.set_label(f"{pct:+d}%" if pct != 0 else "0%")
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
            self._preview_surface,
            self._baseline_ratio,
            checkerboard=True,
        )

    def _on_save_clicked(self, *_args) -> None:
        name = self._name_row.get_text().strip() or _("Signature")
        final_image = process_signature_image(self._raw_image, self._options)
        ratio = self._baseline_ratio
        self.close()
        self._on_confirm(name, final_image, ratio)

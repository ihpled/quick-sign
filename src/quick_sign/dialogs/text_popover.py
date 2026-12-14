"""Contextual floating popover for editing placed text content and typography."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from ..i18n import _
from ..models import PlacedText


def N_(message: str) -> str:
    return message


COLOR_PRESETS: list[tuple[str, tuple[float, float, float]]] = [
    (N_("Black"), (0.0, 0.0, 0.0)),
    (N_("Ink Blue"), (0.06, 0.20, 0.58)),
    (N_("Dark Gray"), (0.22, 0.22, 0.25)),
    (N_("Red"), (0.72, 0.12, 0.12)),
]

FONT_PRESETS: list[str] = [
    "Sans",
    "Liberation Sans",
    "Cantarell",
    "Liberation Serif",
    "Carlito",
    "Liberation Mono",
]


class TextEditPopover(Gtk.Popover):
    """Lightweight inline editor popover anchored directly above a PlacedText."""

    def __init__(
        self,
        parent: Gtk.Widget,
        annotation: PlacedText,
        on_changed: Callable[[PlacedText], None],
        on_delete: Callable[[str], None],
        on_closed_commit: Callable[[PlacedText], None],
    ) -> None:
        super().__init__()
        self.set_parent(parent)
        self.set_has_arrow(True)
        self.set_position(Gtk.PositionType.TOP)
        self.set_autohide(True)

        self._ann = annotation
        self._on_changed = on_changed
        self._on_delete = on_delete
        self._on_closed_commit = on_closed_commit
        self._updating = False
        self._deleted = False

        self._build_ui()
        self.connect("closed", self._handle_closed)

    def _build_ui(self) -> None:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        root.set_margin_top(8)
        root.set_margin_bottom(8)
        root.set_margin_start(8)
        root.set_margin_end(8)

        # Text input entry
        self._entry = Gtk.Entry()
        self._entry.set_text(self._ann.text)
        self._entry.set_placeholder_text(_("Type text…"))
        self._entry.set_width_chars(24)
        self._entry.connect("changed", self._on_entry_changed)
        self._entry.connect("activate", lambda *_: self.popdown())

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self._entry.add_controller(key_ctrl)
        root.append(self._entry)

        # Typography toolbar row
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)

        # Font selector
        fonts = list(FONT_PRESETS)
        if self._ann.style.font_family and self._ann.style.font_family not in fonts:
            fonts.insert(0, self._ann.style.font_family)
        self._fonts = fonts
        self._font_dropdown = Gtk.DropDown.new_from_strings(fonts)
        self._font_dropdown.set_selected(
            fonts.index(self._ann.style.font_family)
            if self._ann.style.font_family in fonts
            else 0
        )
        self._font_dropdown.set_tooltip_text(_("Font"))
        self._font_dropdown.connect("notify::selected", self._on_style_changed)
        bar.append(self._font_dropdown)

        # Font size spinbutton
        adj = Gtk.Adjustment(
            value=round(self._ann.style.font_size, 1),
            lower=5.0,
            upper=72.0,
            step_increment=0.5,
            page_increment=2.0,
        )
        self._size_spin = Gtk.SpinButton(adjustment=adj, climb_rate=0.5, digits=1)
        self._size_spin.set_width_chars(4)
        self._size_spin.set_tooltip_text(_("Font Size (pt)"))
        self._size_spin.connect("value-changed", self._on_style_changed)
        bar.append(self._size_spin)

        # Bold / Italic toggles
        style_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        style_box.add_css_class("linked")

        self._bold_btn = Gtk.ToggleButton(label=_("B"))
        self._bold_btn.set_tooltip_text(_("Bold"))
        self._bold_btn.set_active(self._ann.style.bold)
        self._bold_btn.connect("toggled", self._on_style_changed)
        style_box.append(self._bold_btn)

        self._italic_btn = Gtk.ToggleButton(label=_("I"))
        self._italic_btn.set_tooltip_text(_("Italic"))
        self._italic_btn.set_active(self._ann.style.italic)
        self._italic_btn.connect("toggled", self._on_style_changed)
        style_box.append(self._italic_btn)
        bar.append(style_box)

        # Color selector
        color_names = [_(name) for name, _rgb in COLOR_PRESETS]
        self._color_dropdown = Gtk.DropDown.new_from_strings(color_names)
        self._color_dropdown.set_selected(self._closest_color_index(self._ann.style.color))
        self._color_dropdown.set_tooltip_text(_("Text Color"))
        self._color_dropdown.connect("notify::selected", self._on_style_changed)
        bar.append(self._color_dropdown)

        # Delete button
        del_btn = Gtk.Button.new_from_icon_name("user-trash-symbolic")
        del_btn.add_css_class("destructive-action")
        del_btn.set_tooltip_text(_("Delete Text"))
        del_btn.connect("clicked", self._on_delete_clicked)
        bar.append(del_btn)

        root.append(bar)
        self.set_child(root)

    @staticmethod
    def _closest_color_index(rgb: tuple[float, float, float]) -> int:
        best_idx = 0
        best_dist = 999.0
        for idx, (_cname, preset) in enumerate(COLOR_PRESETS):
            dist = sum((a - b) ** 2 for a, b in zip(rgb, preset))
            if dist < best_dist:
                best_dist = dist
                best_idx = idx
        return best_idx

    @property
    def annotation(self) -> PlacedText:
        return self._ann

    def focus_entry(self) -> None:
        self._entry.grab_focus()
        self._entry.select_region(0, -1)

    def _on_key_pressed(self, _ctrl, keyval: int, _keycode: int, _state) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.popdown()
            return True
        return False

    def _on_entry_changed(self, entry: Gtk.Entry) -> None:
        if self._updating:
            return
        self._ann.text = entry.get_text()
        self._on_changed(self._ann)

    def _on_style_changed(self, *_args) -> None:
        if self._updating:
            return
        font_idx = self._font_dropdown.get_selected()
        if 0 <= font_idx < len(self._fonts):
            self._ann.style.font_family = self._fonts[font_idx]
        self._ann.style.font_size = float(self._size_spin.get_value())
        self._ann.style.bold = self._bold_btn.get_active()
        self._ann.style.italic = self._italic_btn.get_active()
        c_idx = self._color_dropdown.get_selected()
        if 0 <= c_idx < len(COLOR_PRESETS):
            self._ann.style.color = COLOR_PRESETS[c_idx][1]
        self._on_changed(self._ann)

    def _on_delete_clicked(self, *_args) -> None:
        self._deleted = True
        ann_id = self._ann.id
        self.popdown()
        self._on_delete(ann_id)

    def _handle_closed(self, *_args) -> None:
        if not self._deleted:
            self._on_closed_commit(self._ann)
        self.unparent()

"""Regression tests for canvas viewport scroll-to-focus and text popover anchoring."""

from __future__ import annotations

import gi
import pytest

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gtk  # noqa: E402

from quick_sign.models import PlacedText, TextStyle  # noqa: E402
from quick_sign.window import QuickSignWindow  # noqa: E402


def _require_display() -> None:
    if not Gtk.init_check() or Gdk.Display.get_default() is None:
        pytest.skip("No graphical display available for GTK4 widget tests")


def test_canvas_viewport_disables_scroll_to_focus() -> None:
    """PdfCanvas must sit in a Viewport with scroll-to-focus disabled.

    Otherwise clicking a zoomed page (calling PdfCanvas.grab_focus) or closing
    the inline TextEditPopover (Esc/Enter returning focus to PdfCanvas) causes
    GtkViewport to jump the scroll position back to (0, 0).
    """
    _require_display()
    app = Adw.Application(application_id="io.github.ihpled.QuickSign.TestScroll")
    win = QuickSignWindow(app)
    try:
        viewport = win._scrolled.get_child()
        assert isinstance(viewport, Gtk.Viewport)
        assert viewport.get_scroll_to_focus() is False
        assert viewport.get_child() is win._canvas
    finally:
        win.destroy()


def test_text_popover_pointing_rect_scales_with_zoom() -> None:
    """Text popover anchor rectangle scales proportionally with canvas zoom."""
    _require_display()
    app = Adw.Application(application_id="io.github.ihpled.QuickSign.TestRect")
    win = QuickSignWindow(app)
    try:
        ann = PlacedText(page_index=0, text="Test", x=100.0, baseline_y=400.0, style=TextStyle())
        win._canvas.set_zoom(1.0)
        rect_1x = win._canvas._pointing_rect_for_text(ann)
        win._canvas.set_zoom(3.0)
        rect_3x = win._canvas._pointing_rect_for_text(ann)
        assert rect_3x.y > rect_1x.y
        assert rect_3x.width > rect_1x.width
    finally:
        win.destroy()

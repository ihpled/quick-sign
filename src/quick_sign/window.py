"""Main GNOME ApplicationWindow for Quick Sign (GTK 4 + libadwaita)."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import threading

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk  # noqa: E402

from . import APP_ID, APP_NAME, VERSION
from .canvas import PdfCanvas, ToolMode
from .dialogs.signature_import import SignatureImportDialog
from .dialogs.signature_settings import SignatureSettingsDialog
from .font_resolver import FontResolver
from .history import HistoryManager
from .i18n import _, ngettext
from .models import Annotation, PageLayout, SignatureItem
from .overlay_renderer import SurfaceCache
from .page_analyzer import analyze_page
from .pdf_document import PdfDocument
from .pdf_exporter import (
    export_pdf,
    load_editable_pdf,
    suggested_output_path,
)
from .signature_store import SignatureStore


class QuickSignWindow(Adw.ApplicationWindow):
    """Primary window integrating the signature library sidebar and interactive PDF canvas."""

    def __init__(self, application: Adw.Application, initial_pdf: Path | None = None) -> None:
        super().__init__(application=application)
        self.set_title(APP_NAME)
        self.set_default_size(1160, 780)
        self.set_size_request(680, 480)

        self._store = SignatureStore()
        self._font_resolver = FontResolver()
        self._thumb_cache = SurfaceCache()
        self._history = HistoryManager()

        self._doc: PdfDocument | None = None
        self._source_pdf_path: Path | None = None
        self._work_dir: tempfile.TemporaryDirectory | None = None
        self._opened_with_metadata: bool = False
        self._page_index: int = 0
        self._annotations: list[Annotation] = []
        self._layout_cache: dict[tuple[str, int], PageLayout] = {}
        self._active_sig_id: str | None = None
        self._text_hover_select: bool = False
        self._updating_tool_buttons: bool = False
        self._dirty: bool = False

        self.connect("close-request", self._on_close_request)

        self._setup_actions()
        self._build_ui()
        self._setup_window_drop_target()
        self._refresh_signature_list()
        self._update_ui_state()

        if initial_pdf is not None:
            GLib.idle_add(self._load_pdf_idle, initial_pdf)

    def _load_pdf_idle(self, path: Path) -> bool:
        self.open_pdf(path)
        return GLib.SOURCE_REMOVE

    # --- Actions ---

    def _setup_actions(self) -> None:
        actions = [
            ("open-pdf", self._action_open_pdf),
            ("add-signature", self._action_add_signature),
            ("save-copy", self._action_open_save_menu),
            ("save-final", lambda *_: self._prompt_save_copy(embed_metadata=False)),
            ("save-editable", lambda *_: self._prompt_save_copy(embed_metadata=True)),
            ("undo", self._action_undo),
            ("redo", self._action_redo),
            ("zoom-in", lambda *_: self._adjust_zoom(1.15)),
            ("zoom-out", lambda *_: self._adjust_zoom(1.0 / 1.15)),
            ("zoom-fit", lambda *_: self._fit_zoom_to_width()),
            ("prev-page", lambda *_: self._go_page(self._page_index - 1)),
            ("next-page", lambda *_: self._go_page(self._page_index + 1)),
            ("toggle-sidebar", self._action_toggle_sidebar),
            ("toggle-check-symbol", self._action_toggle_check_symbol),
            ("show-shortcuts", self._action_show_shortcuts),
            ("show-about", self._action_show_about),
        ]
        for name, cb in actions:
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self.add_action(act)

    # --- UI construction ---

    def _build_ui(self) -> None:
        self._split_view = Adw.OverlaySplitView()
        self._split_view.set_min_sidebar_width(240)
        self._split_view.set_max_sidebar_width(320)
        self._split_view.set_sidebar_width_fraction(0.24)
        self._split_view.set_show_sidebar(True)

        self._split_view.set_sidebar(self._build_sidebar())
        self._split_view.set_content(self._build_content())

        # Responsive collapse on narrow screens
        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 820sp"))
        bp.add_setter(self._split_view, "collapsed", True)
        self.add_breakpoint(bp)

        self.set_content(self._split_view)

    def _build_sidebar(self) -> Gtk.Widget:
        sidebar_view = Adw.ToolbarView()

        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(False)
        title = Adw.WindowTitle(title=_("Signature Library"), subtitle="")
        header.set_title_widget(title)

        add_btn = Gtk.Button.new_from_icon_name("list-add-symbolic")
        add_btn.set_tooltip_text(_("Add signature from image…"))
        add_btn.set_action_name("win.add-signature")
        header.pack_end(add_btn)
        sidebar_view.add_top_bar(header)

        # Stack between empty signature library and list
        self._sig_stack = Gtk.Stack()
        self._sig_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)

        empty_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        empty_box.set_valign(Gtk.Align.CENTER)
        empty_box.set_margin_start(20)
        empty_box.set_margin_end(20)

        empty_icon = Gtk.Image.new_from_icon_name("document-edit-symbolic")
        empty_icon.set_pixel_size(40)
        empty_icon.add_css_class("dim-label")
        empty_box.append(empty_icon)

        empty_title = Gtk.Label(label=_("No saved signatures"))
        empty_title.add_css_class("title-4")
        empty_box.append(empty_title)

        empty_desc = Gtk.Label(
            label=_("Import a PNG, JPG, or SVG image of your signature: you can remove the white background in one click.")
        )
        empty_desc.set_wrap(True)
        empty_desc.set_justify(Gtk.Justification.CENTER)
        empty_desc.add_css_class("dim-label")
        empty_box.append(empty_desc)

        empty_add_btn = Gtk.Button(label=_("Add Signature…"))
        empty_add_btn.add_css_class("pill")
        empty_add_btn.add_css_class("suggested-action")
        empty_add_btn.set_halign(Gtk.Align.CENTER)
        empty_add_btn.set_action_name("win.add-signature")
        empty_box.append(empty_add_btn)

        self._sig_stack.add_named(empty_box, "empty")

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        list_wrapper = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        list_wrapper.set_margin_top(10)
        list_wrapper.set_margin_bottom(12)
        list_wrapper.set_margin_start(10)
        list_wrapper.set_margin_end(10)

        self._sig_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        list_wrapper.append(self._sig_list_box)

        tip_label = Gtk.Label(
            label=_("Click or drag a signature onto the PDF.\nHold Alt to place without snapping.")
        )
        tip_label.set_wrap(True)
        tip_label.set_xalign(0.0)
        tip_label.add_css_class("dim-hint")
        tip_label.set_margin_top(6)
        tip_label.set_margin_start(4)
        list_wrapper.append(tip_label)

        scroll.set_child(list_wrapper)
        self._sig_stack.add_named(scroll, "list")

        sidebar_view.set_content(self._sig_stack)
        return sidebar_view

    def _build_content(self) -> Gtk.Widget:
        self._toast_overlay = Adw.ToastOverlay()
        toolbar_view = Adw.ToolbarView()

        # HeaderBar
        header = Adw.HeaderBar()

        # Start: sidebar toggle, open PDF, tool switcher
        self._sidebar_btn = Gtk.ToggleButton()
        self._sidebar_btn.set_icon_name("sidebar-show-symbolic")
        self._sidebar_btn.set_tooltip_text(_("Show/hide signature library (F9)"))
        self._sidebar_btn.set_active(True)
        self._sidebar_btn.bind_property(
            "active",
            self._split_view,
            "show-sidebar",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )
        header.pack_start(self._sidebar_btn)

        open_btn = Gtk.Button.new_from_icon_name("document-open-symbolic")
        open_btn.set_tooltip_text(_("Open PDF (Ctrl+O)"))
        open_btn.set_action_name("win.open-pdf")
        header.pack_start(open_btn)

        self._tools_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self._tools_box.add_css_class("linked")

        self._btn_select = Gtk.ToggleButton()
        self._btn_select.set_icon_name("pointer-primary-click-symbolic")
        # Fallback if icon isn't in icon theme
        if not Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).has_icon(
            "pointer-primary-click-symbolic"
        ):
            self._btn_select.set_icon_name("edit-select-all-symbolic")
        self._btn_select.set_tooltip_text(_("Select and move (Esc)"))
        self._btn_select.set_active(True)
        self._btn_select.connect("toggled", self._on_tool_btn_toggled, "select")
        self._tools_box.append(self._btn_select)

        self._btn_text = Gtk.ToggleButton(label="T")
        self._btn_text.set_tooltip_text(_("Insert text with automatic font and alignment"))
        self._btn_text.connect("toggled", self._on_tool_btn_toggled, "text")
        self._tools_box.append(self._btn_text)

        self._btn_date = Gtk.ToggleButton()
        self._btn_date.set_icon_name("x-office-calendar-symbolic")
        self._btn_date.set_tooltip_text(_("Insert today's date"))
        self._btn_date.connect("toggled", self._on_tool_btn_toggled, "date")
        self._tools_box.append(self._btn_date)

        self._btn_check = Gtk.ToggleButton(label="✓")
        self._btn_check.set_tooltip_text(_("Insert checkmark (✓ / ✗)"))
        self._btn_check.connect("toggled", self._on_tool_btn_toggled, "check")
        self._tools_box.append(self._btn_check)

        header.pack_start(self._tools_box)

        # Center: document title or page/zoom controls
        self._title_widget = Adw.WindowTitle(title=APP_NAME, subtitle="")
        header.set_title_widget(self._title_widget)

        # End: Undo/Redo, Save MenuButton, Primary Menu
        menu_model = Gio.Menu()
        opts_sec = Gio.Menu()
        opts_sec.append(_("Switch Checkmark Symbol (✓ / ✗)"), "win.toggle-check-symbol")
        menu_model.append_section(None, opts_sec)

        app_sec = Gio.Menu()
        app_sec.append(_("Keyboard Shortcuts"), "win.show-shortcuts")
        app_sec.append(_("About Quick Sign"), "win.show-about")
        menu_model.append_section(None, app_sec)

        menu_btn = Gtk.MenuButton()
        menu_btn.set_icon_name("open-menu-symbolic")
        menu_btn.set_menu_model(menu_model)
        menu_btn.set_tooltip_text(_("Main Menu"))
        header.pack_end(menu_btn)

        self._save_btn = Gtk.MenuButton()
        self._save_btn.set_label(_("Save…"))
        self._save_btn.add_css_class("suggested-action")
        self._save_btn.set_tooltip_text(_("Save PDF options (Ctrl+S)"))
        self._save_btn.set_popover(self._build_save_popover())
        header.pack_end(self._save_btn)

        undo_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        undo_box.add_css_class("linked")
        self._undo_btn = Gtk.Button.new_from_icon_name("edit-undo-symbolic")
        self._undo_btn.set_tooltip_text(_("Undo (Ctrl+Z)"))
        self._undo_btn.set_action_name("win.undo")
        undo_box.append(self._undo_btn)

        self._redo_btn = Gtk.Button.new_from_icon_name("edit-redo-symbolic")
        self._redo_btn.set_tooltip_text(_("Redo (Ctrl+Shift+Z)"))
        self._redo_btn.set_action_name("win.redo")
        undo_box.append(self._redo_btn)
        header.pack_end(undo_box)

        toolbar_view.add_top_bar(header)

        # Main stack: Empty welcome page vs PDF Document view
        self._content_stack = Gtk.Stack()
        self._content_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)

        empty_status = Adw.StatusPage()
        empty_status.set_icon_name("x-office-document-symbolic")
        empty_status.set_title(_("Sign a PDF in seconds"))
        empty_status.set_description(
            _(
                "Drag a PDF file here or open one from your computer.\n"
                "You can add signatures, auto-aligned text, dates, and checkmarks."
            )
        )
        open_pill = Gtk.Button(label=_("Open PDF…"))
        open_pill.add_css_class("pill")
        open_pill.add_css_class("suggested-action")
        open_pill.set_halign(Gtk.Align.CENTER)
        open_pill.set_action_name("win.open-pdf")
        empty_status.set_child(open_pill)
        self._content_stack.add_named(empty_status, "empty")

        # Document canvas inside ScrolledWindow
        self._doc_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        self._editable_banner = Adw.Banner(
            title=_("Editable Quick Sign data restored — previous items can be moved or edited")
        )
        self._editable_banner.set_revealed(False)
        self._doc_box.append(self._editable_banner)

        self._scrolled = Gtk.ScrolledWindow()
        self._scrolled.set_hexpand(True)
        self._scrolled.set_vexpand(True)
        self._scrolled.add_css_class("canvas-backdrop")

        self._canvas = PdfCanvas(
            on_annotations_changed=self._on_annotations_changed,
            on_push_history=self._on_push_history,
            on_signature_resized=self._on_signature_resized,
            on_tool_changed=self._on_canvas_tool_changed,
            on_zoom_requested=self._set_zoom,
            on_signature_dropped=self._on_signature_dropped,
            on_text_hover_select_changed=self._on_text_hover_select_changed,
        )
        # Disable GtkViewport's default scroll-to-focus so clicking the zoomed
        # canvas or closing the text popover (Esc/Enter) never jumps to (0, 0).
        viewport = Gtk.Viewport()
        viewport.set_scroll_to_focus(False)
        viewport.set_child(self._canvas)
        self._scrolled.set_child(viewport)
        self._doc_box.append(self._scrolled)

        # Compact bottom bar: page navigation, zoom controls, smart analysis status
        self._bottom_bar = self._build_bottom_bar()
        self._doc_box.append(self._bottom_bar)

        self._content_stack.add_named(self._doc_box, "document")

        toolbar_view.set_content(self._content_stack)
        self._toast_overlay.set_child(toolbar_view)
        return self._toast_overlay

    def _build_save_popover(self) -> Gtk.Popover:
        popover = Gtk.Popover()
        popover.set_has_arrow(True)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.set_margin_top(6)
        box.set_margin_bottom(6)
        box.set_margin_start(6)
        box.set_margin_end(6)

        def _make_item(icon_name: str, title: str, subtitle: str, callback) -> Gtk.Button:
            btn = Gtk.Button()
            btn.add_css_class("flat")
            btn.add_css_class("save-menu-item")

            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            icon = Gtk.Image.new_from_icon_name(icon_name)
            icon.set_valign(Gtk.Align.CENTER)
            row.append(icon)

            text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            lbl_title = Gtk.Label(label=title)
            lbl_title.set_xalign(0.0)
            lbl_title.add_css_class("heading")
            text_box.append(lbl_title)

            lbl_sub = Gtk.Label(label=subtitle)
            lbl_sub.set_xalign(0.0)
            lbl_sub.add_css_class("caption")
            lbl_sub.add_css_class("dim-label")
            text_box.append(lbl_sub)

            row.append(text_box)
            btn.set_child(row)

            def _on_clicked(_b) -> None:
                popover.popdown()
                callback()

            btn.connect("clicked", _on_clicked)
            return btn

        box.append(
            _make_item(
                "document-save-symbolic",
                _("Save Final Copy…"),
                _("Clean PDF without metadata, ready to share"),
                lambda: self._prompt_save_copy(embed_metadata=False),
            )
        )
        box.append(
            _make_item(
                "document-edit-symbolic",
                _("Save Editable Copy…"),
                _("Includes metadata to edit later in Quick Sign"),
                lambda: self._prompt_save_copy(embed_metadata=True),
            )
        )

        popover.set_child(box)
        return popover

    def _build_bottom_bar(self) -> Gtk.Widget:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        bar.add_css_class("status-bar")

        # Page navigation
        nav_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self._prev_page_btn = Gtk.Button.new_from_icon_name("go-previous-symbolic")
        self._prev_page_btn.add_css_class("flat")
        self._prev_page_btn.set_tooltip_text(_("Previous page (Page Up)"))
        self._prev_page_btn.set_action_name("win.prev-page")
        nav_box.append(self._prev_page_btn)

        self._page_label = Gtk.Label(label="1 / 1")
        self._page_label.set_width_chars(7)
        nav_box.append(self._page_label)

        self._next_page_btn = Gtk.Button.new_from_icon_name("go-next-symbolic")
        self._next_page_btn.add_css_class("flat")
        self._next_page_btn.set_tooltip_text(_("Next page (Page Down)"))
        self._next_page_btn.set_action_name("win.next-page")
        nav_box.append(self._next_page_btn)
        bar.append(nav_box)

        # Status text (center, expands)
        self._status_label = Gtk.Label(label="")
        self._status_label.set_hexpand(True)
        self._status_label.set_ellipsize(3)  # PANGO_ELLIPSIZE_END
        self._status_label.set_xalign(0.5)
        bar.append(self._status_label)

        # Zoom controls
        zoom_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        zoom_out_btn = Gtk.Button.new_from_icon_name("zoom-out-symbolic")
        zoom_out_btn.add_css_class("flat")
        zoom_out_btn.set_tooltip_text(_("Zoom out (Ctrl+-)"))
        zoom_out_btn.set_action_name("win.zoom-out")
        zoom_box.append(zoom_out_btn)

        self._zoom_btn = Gtk.Button(label="100%")
        self._zoom_btn.add_css_class("flat")
        self._zoom_btn.set_tooltip_text(_("Fit to width (Ctrl+0)"))
        self._zoom_btn.set_action_name("win.zoom-fit")
        zoom_box.append(self._zoom_btn)

        zoom_in_btn = Gtk.Button.new_from_icon_name("zoom-in-symbolic")
        zoom_in_btn.add_css_class("flat")
        zoom_in_btn.set_tooltip_text(_("Zoom in (Ctrl++)"))
        zoom_in_btn.set_action_name("win.zoom-in")
        zoom_box.append(zoom_in_btn)
        bar.append(zoom_box)

        return bar

    def _setup_window_drop_target(self) -> None:
        drop = Gtk.DropTarget.new(Gio.File, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_file_dropped)
        self.add_controller(drop)

    def _on_file_dropped(self, _target, gfile: Gio.File, _x: float, _y: float) -> bool:
        path_str = gfile.get_path()
        if not path_str:
            return False
        path = Path(path_str)
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            self.open_pdf(path)
            return True
        if suffix in (".png", ".jpg", ".jpeg", ".webp", ".svg", ".bmp", ".tif", ".tiff"):
            self._open_signature_import_dialog(path)
            return True
        self._show_toast(_("Unsupported format: drop a PDF or a signature image."))
        return False

    # --- Signature library UI ---

    def _refresh_signature_list(self) -> None:
        # Clear existing children
        child = self._sig_list_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._sig_list_box.remove(child)
            child = nxt

        items = self._store.list_items()
        if not items:
            self._sig_stack.set_visible_child_name("empty")
            return

        self._sig_stack.set_visible_child_name("list")
        for item in items:
            self._sig_list_box.append(self._create_signature_card(item))

    def _create_signature_card(self, item: SignatureItem) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.add_css_class("card")
        card.add_css_class("sig-card")
        if self._canvas.tool == "place_signature" and self._active_sig_id == item.id:
            card.add_css_class("sig-card-active")

        # White-paper thumbnail area (always readable in Dark Mode)
        thumb = Gtk.DrawingArea()
        thumb.set_content_height(68)
        thumb.set_hexpand(True)
        thumb.add_css_class("sig-preview-paper")
        sig_path = self._store.image_path(item)
        thumb.set_draw_func(self._draw_sig_thumbnail, sig_path)
        card.append(thumb)

        # Bottom row: name + default star + context menu button
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        name_lbl = Gtk.Label(label=item.name)
        name_lbl.set_hexpand(True)
        name_lbl.set_xalign(0.0)
        name_lbl.set_ellipsize(3)
        name_lbl.add_css_class("heading")
        row.append(name_lbl)

        if item.is_default:
            star = Gtk.Image.new_from_icon_name("starred-symbolic")
            star.set_tooltip_text(_("Default signature"))
            star.add_css_class("accent")
            row.append(star)

        menu_btn = Gtk.MenuButton()
        menu_btn.set_icon_name("view-more-symbolic")
        menu_btn.add_css_class("flat")
        menu_btn.set_tooltip_text(_("Signature actions"))

        pop_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        pop_box.set_margin_top(4)
        pop_box.set_margin_bottom(4)
        pop_box.set_margin_start(4)
        pop_box.set_margin_end(4)

        popover = Gtk.Popover()
        popover.set_child(pop_box)
        menu_btn.set_popover(popover)

        def _make_menu_btn(label: str, cb, destructive: bool = False) -> Gtk.Button:
            b = Gtk.Button(label=label)
            b.add_css_class("flat")
            if destructive:
                b.add_css_class("destructive-action")
            b.get_first_child().set_xalign(0.0) if isinstance(b.get_first_child(), Gtk.Label) else None

            def _clicked(_btn):
                popover.popdown()
                cb()

            b.connect("clicked", _clicked)
            return b

        if not item.is_default:
            pop_box.append(_make_menu_btn(_("Set as Default"), lambda sid=item.id: self._set_default_sig(sid)))
        pop_box.append(_make_menu_btn(_("Signature Settings…"), lambda it=item: self._open_signature_settings(it)))
        pop_box.append(_make_menu_btn(_("Delete"), lambda it=item: self._confirm_delete_sig(it), destructive=True))

        row.append(menu_btn)
        card.append(row)

        # Click on card activates signature placement tool
        click = Gtk.GestureClick()
        click.set_button(1)
        click.connect("released", self._on_sig_card_clicked, item)
        thumb.add_controller(click)

        # DragSource on thumbnail to drag straight onto the PDF
        drag_src = Gtk.DragSource()
        drag_src.set_actions(Gdk.DragAction.COPY)
        drag_src.connect("prepare", self._on_sig_drag_prepare, item)
        thumb.add_controller(drag_src)

        thumb.set_cursor(Gdk.Cursor.new_from_name("pointer", None))
        thumb.set_tooltip_text(_("Click or drag “{name}” onto the PDF").format(name=item.name))
        return card

    def _draw_sig_thumbnail(
        self,
        _area: Gtk.DrawingArea,
        cr: cairo.Context,
        width: int,
        height: int,
        sig_path: Path,
    ) -> None:
        surf = self._thumb_cache.get(sig_path)
        if surf is None:
            return
        sw, sh = surf.get_width(), surf.get_height()
        if sw <= 0 or sh <= 0:
            return
        pad = 8
        scale = min(max(1, width - pad * 2) / sw, max(1, height - pad * 2) / sh)
        dw, dh = sw * scale, sh * scale
        ox = (width - dw) / 2.0
        oy = (height - dh) / 2.0
        cr.save()
        cr.translate(ox, oy)
        cr.scale(scale, scale)
        cr.set_source_surface(surf, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_BEST)
        cr.paint()
        cr.restore()

    def _on_sig_drag_prepare(self, _src, _x: float, _y: float, item: SignatureItem) -> Gdk.ContentProvider:
        val = GObject.Value(GObject.TYPE_STRING, f"quick-sign-sig:{item.id}")
        return Gdk.ContentProvider.new_for_value(val)

    def _on_sig_card_clicked(self, _gesture, _n_press: int, _x: float, _y: float, item: SignatureItem) -> None:
        if self._doc is None:
            self._show_toast(_("Open a PDF first to place this signature."))
            return
        self._active_sig_id = item.id
        self._set_tool_buttons_active("place_signature")
        self._canvas.set_tool("place_signature", item, self._store.image_path(item))
        self._refresh_signature_list()
        self._update_status_text()

    def _on_signature_dropped(self, sig_id: str, px: float, py: float) -> None:
        if self._doc is None:
            return
        item = self._store.get(sig_id)
        if item is None:
            return
        self._canvas.place_signature_at(item, self._store.image_path(item), px, py)
        self._set_tool_buttons_active("select")
        self._canvas.set_tool("select")

    def _set_default_sig(self, sig_id: str) -> None:
        self._store.set_default(sig_id)
        self._refresh_signature_list()

    def _open_signature_settings(self, item: SignatureItem) -> None:
        def _on_save(new_name: str, new_baseline_ratio: float) -> None:
            if self._store.update_settings(item.id, name=new_name, baseline_ratio=new_baseline_ratio):
                # Keep already-placed instances of this signature in sync for future dragging
                for ann in self._annotations:
                    if getattr(ann, "signature_id", None) == item.id:
                        ann.baseline_ratio = new_baseline_ratio
                self._refresh_signature_list()
                self._show_toast(_("Signature settings updated."))

        dlg = SignatureSettingsDialog(item, self._store.image_path(item), on_save=_on_save)
        dlg.present(self)

    def _confirm_delete_sig(self, item: SignatureItem) -> None:
        dialog = Adw.AlertDialog(
            heading=_("Delete “{name}”?").format(name=item.name),
            body=_("The signature will be removed from the local library."),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("delete", _("Delete"))
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

        def _on_resp(dlg: Adw.AlertDialog, res: Gio.AsyncResult) -> None:
            if dlg.choose_finish(res) == "delete":
                self._store.remove(item.id)
                if self._active_sig_id == item.id:
                    self._active_sig_id = None
                    self._canvas.set_tool("select")
                    self._set_tool_buttons_active("select")
                self._refresh_signature_list()

        dialog.choose(self, None, _on_resp)

    # --- PDF opening & navigation ---

    def _cleanup_work_dir(self) -> None:
        if self._work_dir is not None:
            try:
                self._work_dir.cleanup()
            except OSError:
                pass
            self._work_dir = None

    def _on_close_request(self, *_args) -> bool:
        self._cleanup_work_dir()
        return False

    def open_pdf(self, path: Path) -> None:
        path = Path(path).resolve()
        new_work_dir = tempfile.TemporaryDirectory(prefix="quick-sign-")
        payload = load_editable_pdf(path, Path(new_work_dir.name))

        render_path = payload.base_pdf_path if payload is not None else path
        try:
            doc = PdfDocument(render_path)
        except Exception as exc:
            new_work_dir.cleanup()
            self._show_toast(_("Could not open PDF: {error}").format(error=exc))
            return

        self._cleanup_work_dir()
        if payload is not None:
            self._work_dir = new_work_dir
            self._annotations = payload.annotations
            self._opened_with_metadata = True
        else:
            new_work_dir.cleanup()
            self._annotations = []
            self._opened_with_metadata = False

        self._doc = doc
        self._source_pdf_path = path
        self._page_index = 0
        self._history.clear()
        self._layout_cache.clear()
        self._dirty = False

        self._canvas.set_document(doc, 0)
        self._canvas.set_annotations(self._annotations)
        self._content_stack.set_visible_child_name("document")
        self._title_widget.set_title(path.name)
        self._title_widget.set_subtitle(str(path.parent))

        GLib.idle_add(self._fit_zoom_once)
        self._ensure_page_analyzed(0)
        self._update_ui_state()

    def _fit_zoom_once(self) -> bool:
        self._fit_zoom_to_width()
        return GLib.SOURCE_REMOVE

    def _go_page(self, new_index: int) -> None:
        if self._doc is None:
            return
        clamped = max(0, min(self._doc.page_count - 1, new_index))
        if clamped == self._page_index:
            return
        self._page_index = clamped
        self._canvas.set_page_index(clamped)
        self._ensure_page_analyzed(clamped)
        self._update_ui_state()

    def _ensure_page_analyzed(self, page_index: int) -> None:
        if self._doc is None:
            return
        pdf_path = self._doc.path
        key = (str(pdf_path), page_index)
        cached = self._layout_cache.get(key)
        if cached is not None:
            self._canvas.set_page_layout(cached)
            self._update_status_text()
            return

        self._status_label.set_label(_("Analyzing page layout…"))

        def _worker() -> None:
            try:
                layout = analyze_page(pdf_path, page_index, resolver=self._font_resolver)
            except Exception:
                layout = None
            GLib.idle_add(self._on_page_analyzed, key, layout)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_page_analyzed(self, key: tuple[str, int], layout: PageLayout | None) -> bool:
        if layout is not None:
            self._layout_cache[key] = layout
            if self._doc is not None and (str(self._doc.path), self._page_index) == key:
                self._canvas.set_page_layout(layout)
        self._update_status_text()
        return GLib.SOURCE_REMOVE

    # --- Zoom ---

    def _set_zoom(self, zoom: float) -> None:
        if self._doc is None:
            return
        clamped = max(0.35, min(3.5, zoom))
        self._canvas.set_zoom(clamped)
        self._zoom_btn.set_label(f"{int(round(clamped * 100))}%")

    def _adjust_zoom(self, factor: float) -> None:
        self._set_zoom(self._canvas.zoom * factor)

    def _fit_zoom_to_width(self) -> None:
        if self._doc is None:
            return
        alloc_w = self._scrolled.get_width()
        if alloc_w < 100:
            alloc_w = 780
        page_w_pt, _page_h_pt = self._doc.get_page_size(self._page_index)
        target_zoom = max(0.5, min(2.0, (alloc_w - 72.0) / max(1.0, page_w_pt)))
        self._set_zoom(target_zoom)

    # --- Tool management ---

    def _set_tool_buttons_active(self, tool: ToolMode) -> None:
        self._updating_tool_buttons = True
        self._btn_select.set_active(tool == "select")
        self._btn_text.set_active(tool == "text")
        self._btn_date.set_active(tool == "date")
        self._btn_check.set_active(tool == "check")
        self._updating_tool_buttons = False

    def _on_tool_btn_toggled(self, btn: Gtk.ToggleButton, mode: ToolMode) -> None:
        if self._updating_tool_buttons:
            return
        if not btn.get_active():
            # Prevent unselecting all buttons; return to select mode
            if self._canvas.tool == mode:
                self._set_tool_buttons_active("select")
                self._canvas.set_tool("select")
                self._active_sig_id = None
                self._refresh_signature_list()
                self._update_status_text()
            return

        self._active_sig_id = None
        self._set_tool_buttons_active(mode)
        self._canvas.set_tool(mode)
        self._refresh_signature_list()
        self._update_status_text()

    def _on_canvas_tool_changed(self, tool: ToolMode) -> None:
        if tool != "place_signature":
            self._active_sig_id = None
        self._text_hover_select = False
        self._set_tool_buttons_active(tool)
        self._refresh_signature_list()
        self._update_status_text()

    def _on_text_hover_select_changed(self, active: bool) -> None:
        self._text_hover_select = active
        self._update_status_text()

    # --- Annotation / history callbacks ---

    def _on_push_history(self) -> None:
        self._history.push(self._annotations)
        self._update_ui_state()

    def _on_annotations_changed(self) -> None:
        self._dirty = bool(self._annotations)
        self._update_ui_state()

    def _on_signature_resized(self, sig_id: str, new_width_pt: float) -> None:
        self._store.update_last_width(sig_id, new_width_pt)

    def _action_undo(self, *_args) -> None:
        restored = self._history.undo(self._annotations)
        if restored is None:
            return
        self._annotations = restored
        self._canvas.set_annotations(self._annotations)
        self._dirty = bool(self._annotations)
        self._update_ui_state()

    def _action_redo(self, *_args) -> None:
        restored = self._history.redo(self._annotations)
        if restored is None:
            return
        self._annotations = restored
        self._canvas.set_annotations(self._annotations)
        self._dirty = bool(self._annotations)
        self._update_ui_state()

    # --- File dialogs & saving ---

    def _action_open_pdf(self, *_args) -> None:
        dialog = Gtk.FileDialog(title=_("Open PDF"))
        pdf_filter = Gtk.FileFilter()
        pdf_filter.set_name(_("PDF Documents"))
        pdf_filter.add_mime_type("application/pdf")
        pdf_filter.add_pattern("*.pdf")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(pdf_filter)
        dialog.set_filters(filters)

        def _cb(dlg: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                gfile = dlg.open_finish(res)
            except GLib.Error:
                return
            if gfile and gfile.get_path():
                self.open_pdf(Path(gfile.get_path()))

        dialog.open(self, None, _cb)

    def _action_add_signature(self, *_args) -> None:
        dialog = Gtk.FileDialog(title=_("Select Signature Image"))
        img_filter = Gtk.FileFilter()
        img_filter.set_name(_("Images (PNG, JPEG, WebP, SVG)"))
        for pattern in ("*.png", "*.jpg", "*.jpeg", "*.webp", "*.svg", "*.bmp", "*.tif", "*.tiff"):
            img_filter.add_pattern(pattern)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(img_filter)
        dialog.set_filters(filters)

        def _cb(dlg: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                gfile = dlg.open_finish(res)
            except GLib.Error:
                return
            if gfile and gfile.get_path():
                self._open_signature_import_dialog(Path(gfile.get_path()))

        dialog.open(self, None, _cb)

    def _open_signature_import_dialog(self, image_path: Path) -> None:
        try:
            dlg = SignatureImportDialog(image_path, on_confirm=self._on_signature_imported)
        except Exception as exc:
            self._show_toast(_("Could not load image: {error}").format(error=exc))
            return
        dlg.present(self)

    def _on_signature_imported(self, name: str, image, baseline_ratio: float = 0.88) -> None:
        item = self._store.add_image(image, name, baseline_ratio=baseline_ratio)
        self._refresh_signature_list()
        self._show_toast(_("Signature “{name}” saved to library.").format(name=item.name))
        if self._doc is not None:
            self._active_sig_id = item.id
            self._set_tool_buttons_active("place_signature")
            self._canvas.set_tool("place_signature", item, self._store.image_path(item))
            self._refresh_signature_list()
            self._update_status_text()

    def _action_open_save_menu(self, *_args) -> None:
        if self._doc is None:
            return
        self._save_btn.popup()

    def _prompt_save_copy(self, embed_metadata: bool) -> None:
        if self._doc is None or self._source_pdf_path is None:
            return
        suggested = suggested_output_path(self._source_pdf_path)
        title = _("Save Editable Copy") if embed_metadata else _("Save Final Copy")
        dialog = Gtk.FileDialog(title=title)
        dialog.set_initial_name(suggested.name)
        dialog.set_initial_folder(Gio.File.new_for_path(str(suggested.parent)))

        def _cb(dlg: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                gfile = dlg.save_finish(res)
            except GLib.Error:
                return
            if not gfile or not gfile.get_path():
                return
            dest = Path(gfile.get_path())
            if dest.suffix.lower() != ".pdf":
                dest = dest.with_suffix(".pdf")
            same_file = (
                self._source_pdf_path is not None
                and dest.resolve() == self._source_pdf_path.resolve()
            )
            self._export_to_path(dest, embed_metadata=embed_metadata, reload_after=same_file)

        dialog.save(self, None, _cb)

    def _export_to_path(
        self,
        dest: Path,
        embed_metadata: bool = True,
        reload_after: bool = False,
    ) -> None:
        if self._doc is None:
            return
        try:
            export_pdf(
                self._doc.path,
                dest,
                self._annotations,
                embed_metadata=embed_metadata,
            )
        except Exception as exc:
            self._show_toast(_("Error while saving: {error}").format(error=exc))
            return

        self._dirty = False
        toast = Adw.Toast(title=_("Saved: {name}").format(name=dest.name))
        toast.set_button_label(_("Open Folder"))
        toast.connect("button-clicked", lambda *_args: self._open_folder(dest.parent))
        self._toast_overlay.add_toast(toast)

        if reload_after:
            self.open_pdf(dest)

    @staticmethod
    def _open_folder(folder: Path) -> None:
        if sys.platform == "win32":
            try:
                os.startfile(str(folder))  # type: ignore[attr-defined]
            except OSError:
                pass
            return
        uri = Gio.File.new_for_path(str(folder)).get_uri()
        try:
            Gio.AppInfo.launch_default_for_uri(uri, None)
        except GLib.Error:
            pass

    # --- Misc actions & dialogs ---

    def _action_toggle_sidebar(self, *_args) -> None:
        self._split_view.set_show_sidebar(not self._split_view.get_show_sidebar())

    def _action_toggle_check_symbol(self, *_args) -> None:
        new_sym = "✗" if self._canvas.check_symbol == "✓" else "✓"
        self._canvas.set_check_symbol(new_sym)
        self._btn_check.set_label(new_sym)
        self._show_toast(_("Checkmark symbol set to {symbol}").format(symbol=new_sym))

    def _action_show_shortcuts(self, *_args) -> None:
        if hasattr(Adw, "ShortcutsDialog"):
            dialog = Adw.ShortcutsDialog()

            sec_doc = Adw.ShortcutsSection(title=_("Document"))
            sec_doc.add(Adw.ShortcutsItem.new(_("Open PDF"), "<Control>o"))
            sec_doc.add(Adw.ShortcutsItem.new(_("Save signed copy"), "<Control>s"))
            sec_doc.add(Adw.ShortcutsItem.new(_("Show/hide signature library"), "F9"))
            dialog.add(sec_doc)

            sec_edit = Adw.ShortcutsSection(title=_("Editing & Placement"))
            sec_edit.add(Adw.ShortcutsItem.new(_("Undo"), "<Control>z"))
            sec_edit.add(Adw.ShortcutsItem.new(_("Redo"), "<Control><Shift>z"))
            sec_edit.add(Adw.ShortcutsItem.new(_("Delete selected item"), "Delete"))
            sec_edit.add(Adw.ShortcutsItem.new(_("Return to Select tool"), "Escape"))
            sec_edit.add(Adw.ShortcutsItem.new(_("Disable magnetic snapping (while clicking/dragging)"), "Alt_L"))
            dialog.add(sec_edit)

            sec_view = Adw.ShortcutsSection(title=_("Navigation & Zoom"))
            sec_view.add(Adw.ShortcutsItem.new(_("Previous page"), "Page_Up"))
            sec_view.add(Adw.ShortcutsItem.new(_("Next page"), "Page_Down"))
            sec_view.add(Adw.ShortcutsItem.new(_("Zoom in"), "<Control>plus"))
            sec_view.add(Adw.ShortcutsItem.new(_("Zoom out"), "<Control>minus"))
            sec_view.add(Adw.ShortcutsItem.new(_("Fit to width"), "<Control>0"))
            dialog.add(sec_view)

            dialog.present(self)
            return

        # Fallback for libadwaita 1.5–1.7 (e.g. Ubuntu 24.04 LTS)
        lines = [
            f"Ctrl+O — {_('Open PDF')}",
            f"Ctrl+S — {_('Save signed copy')}",
            f"F9 — {_('Show/hide signature library')}",
            f"Ctrl+Z / Ctrl+Shift+Z — {_('Undo')} / {_('Redo')}",
            f"Del — {_('Delete selected item')}",
            f"Esc — {_('Return to Select tool')}",
            f"Alt — {_('Disable magnetic snapping (while clicking/dragging)')}",
            f"Ctrl++ / Ctrl+- / Ctrl+0 — {_('Zoom in')} / {_('Zoom out')} / {_('Fit to width')}",
        ]
        fallback = Adw.AlertDialog(heading=_("Keyboard Shortcuts"), body="\n".join(lines))
        fallback.add_response("close", "OK")
        fallback.present(self)

    def _action_show_about(self, *_args) -> None:
        about = Adw.AboutDialog(
            application_name=APP_NAME,
            application_icon=APP_ID,
            version=VERSION,
            comments=_("Fast PDF signing and smart form filling for GNOME."),
            license_type=Gtk.License.GPL_3_0,
            developer_name="Mauro",
        )
        about.present(self)

    # --- UI state updates ---

    def _show_toast(self, message: str) -> None:
        self._toast_overlay.add_toast(Adw.Toast(title=message))

    def _update_ui_state(self) -> None:
        has_doc = self._doc is not None
        self._tools_box.set_sensitive(has_doc)
        self._save_btn.set_sensitive(has_doc)
        self._undo_btn.set_sensitive(has_doc and self._history.can_undo)
        self._redo_btn.set_sensitive(has_doc and self._history.can_redo)

        for name, enabled in (
            ("save-copy", has_doc),
            ("save-final", has_doc),
            ("save-editable", has_doc),
            ("undo", has_doc and self._history.can_undo),
            ("redo", has_doc and self._history.can_redo),
            ("zoom-in", has_doc),
            ("zoom-out", has_doc),
            ("zoom-fit", has_doc),
            ("prev-page", has_doc and self._page_index > 0),
            ("next-page", has_doc and self._page_index < (self._doc.page_count - 1 if self._doc else 0)),
        ):
            act = self.lookup_action(name)
            if act is not None:
                act.set_enabled(enabled)

        if self._doc is not None:
            self._page_label.set_label(f"{self._page_index + 1} / {self._doc.page_count}")
            self._prev_page_btn.set_sensitive(self._page_index > 0)
            self._next_page_btn.set_sensitive(self._page_index < self._doc.page_count - 1)
        self._update_banner()
        self._update_status_text()

    def _update_banner(self) -> None:
        self._editable_banner.set_revealed(self._doc is not None and self._opened_with_metadata)

    def _update_status_text(self) -> None:
        if self._doc is None:
            self._status_label.set_label("")
            return

        tool = self._canvas.tool
        if tool == "place_signature":
            self._status_label.set_label(
                _("Click on the document to place the signature (Shift for multiple · Alt for free placement)")
            )
            return
        if tool == "text":
            if self._text_hover_select:
                self._status_label.set_label(
                    _("Existing text: drag to move · double-click to edit · Delete to remove")
                )
            else:
                self._status_label.set_label(
                    _("Click on a line or blank space to type · Alt disables automatic snapping")
                )
            return
        if tool == "date":
            self._status_label.set_label(
                _("Click on the document to insert today's date · Alt disables snapping")
            )
            return
        if tool == "check":
            self._status_label.set_label(
                _("Click on a checkbox to place “{symbol}”").format(symbol=self._canvas.check_symbol)
            )
            return

        key = (str(self._doc.path), self._page_index)
        layout = self._layout_cache.get(key)
        ann_count = len(self._annotations)
        parts: list[str] = []
        if ann_count > 0:
            parts.append(
                ngettext("{count} item placed", "{count} items placed", ann_count).format(count=ann_count)
            )

        if layout is not None:
            if layout.is_scanned:
                parts.append(_("Scanned page"))
            else:
                parts.append(
                    _("Detected text: {font} {size:g} pt").format(
                        font=layout.default_style.font_family,
                        size=layout.default_style.font_size,
                    )
                )
                if layout.fill_fields:
                    n = len(layout.fill_fields)
                    parts.append(
                        ngettext("{count} fillable field", "{count} fillable fields", n).format(count=n)
                    )

        self._status_label.set_label(" · ".join(parts) if parts else _("Ready"))

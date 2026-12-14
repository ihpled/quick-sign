"""Interactive GTK 4 PDF canvas with signature drag/resize and magnetic underline snapping."""

from __future__ import annotations

from datetime import date
import math
from typing import Callable, Literal

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GObject, Gtk  # noqa: E402

from .dialogs.text_popover import TextEditPopover
from .i18n import _, default_date_format
from .models import (
    Annotation,
    FillField,
    PageLayout,
    PlacedCheck,
    PlacedSignature,
    PlacedText,
    SignatureItem,
    SnapResult,
    TextStyle,
)
from .overlay_renderer import (
    SurfaceCache,
    draw_annotation,
    draw_check,
    draw_signature,
    draw_text,
    measure_annotation_bbox,
)
from .page_analyzer import find_signature_snap, find_snap_target
from .pdf_document import PdfDocument


ToolMode = Literal["select", "place_signature", "text", "date", "check"]
PAGE_MARGIN_PX = 28
HANDLE_RADIUS_PX = 5.5
ACCENT_RGB = (0.208, 0.518, 0.894)  # GNOME Adwaita Blue (#3584e4)


class PdfCanvas(Gtk.DrawingArea):
    """Interactive PDF page canvas supporting signatures, smart text, dates, and checkmarks."""

    def __init__(
        self,
        on_annotations_changed: Callable[[], None],
        on_push_history: Callable[[], None],
        on_signature_resized: Callable[[str, float], None],
        on_tool_changed: Callable[[ToolMode], None],
        on_zoom_requested: Callable[[float], None],
        on_signature_dropped: Callable[[str, float, float], None],
        on_text_hover_select_changed: Callable[[bool], None] | None = None,
    ) -> None:
        super().__init__()
        self.set_focusable(True)
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_draw_func(self._on_draw)

        self._on_annotations_changed = on_annotations_changed
        self._on_push_history = on_push_history
        self._on_signature_resized = on_signature_resized
        self._on_tool_changed = on_tool_changed
        self._on_zoom_requested = on_zoom_requested
        self._on_signature_dropped = on_signature_dropped
        self._on_text_hover_select_changed = on_text_hover_select_changed

        self._doc: PdfDocument | None = None
        self._page_index: int = 0
        self._zoom: float = 1.0
        self._annotations: list[Annotation] = []
        self._page_layout: PageLayout | None = None
        self._surface_cache = SurfaceCache()

        # Tool and interaction state
        self._tool: ToolMode = "select"
        self._check_symbol: Literal["✓", "✗"] = "✓"
        self._date_format: str = default_date_format()
        self._pending_sig_item: SignatureItem | None = None
        self._pending_sig_path = None
        self._last_text_style: TextStyle | None = None

        self._selected_id: str | None = None
        self._hover_id: str | None = None
        self._text_hover_select: bool = False
        self._hover_pt: tuple[float, float] | None = None
        self._alt_pressed: bool = False
        self._active_snap: SnapResult | None = None
        self._active_sig_snap_field: FillField | None = None

        # Drag / resize tracking
        self._drag_mode: Literal["none", "move", "resize"] = "none"
        self._resize_corner: str = ""
        self._drag_start_pt: tuple[float, float] = (0.0, 0.0)
        self._drag_orig_ann: Annotation | None = None
        self._drag_pushed_history: bool = False

        # Active text editor popover
        self._text_popover: TextEditPopover | None = None

        # Offscreen tiny Cairo context for text hit-testing outside draw()
        self._measure_surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)
        self._measure_cr = cairo.Context(self._measure_surface)

        self._setup_controllers()

    def _setup_controllers(self) -> None:
        # Hover motion
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", self._on_leave)
        self.add_controller(motion)

        # Primary click (select, place, double-click edit)
        click = Gtk.GestureClick()
        click.set_button(1)
        click.connect("pressed", self._on_click_pressed)
        self.add_controller(click)

        # Drag gesture (move / resize selected annotation)
        drag = Gtk.GestureDrag()
        drag.set_button(1)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self.add_controller(drag)

        # Ctrl+Scroll zoom
        scroll = Gtk.EventControllerScroll()
        scroll.set_flags(Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self._on_scroll)
        self.add_controller(scroll)

        # Pinch zoom on touchpad
        zoom_gesture = Gtk.GestureZoom()
        zoom_gesture.connect("begin", self._on_pinch_begin)
        zoom_gesture.connect("scale-changed", self._on_pinch_scale)
        self._pinch_base_zoom = 1.0
        self.add_controller(zoom_gesture)

        # Keyboard events (Alt snap override, Delete, Escape)
        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        key_ctrl.connect("key-released", self._on_key_released)
        self.add_controller(key_ctrl)

        # DropTarget for signatures dragged from sidebar
        drop_sig = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.COPY)
        drop_sig.connect("drop", self._on_sig_drop)
        self.add_controller(drop_sig)

    # --- Public API ---

    def set_document(self, doc: PdfDocument | None, page_index: int = 0) -> None:
        self._close_text_popover()
        self._doc = doc
        self._page_index = page_index
        self._page_layout = None
        self._selected_id = None
        self._active_snap = None
        self._active_sig_snap_field = None
        self._update_content_size()
        self.queue_draw()

    def set_page_index(self, page_index: int) -> None:
        self._close_text_popover()
        self._page_index = page_index
        self._page_layout = None
        self._selected_id = None
        self._active_snap = None
        self._active_sig_snap_field = None
        self._update_content_size()
        self.queue_draw()

    def set_page_layout(self, layout: PageLayout | None) -> None:
        if layout is not None and layout.page_index != self._page_index:
            return
        self._page_layout = layout
        self._refresh_hover_snap()
        self.queue_draw()

    def set_zoom(self, zoom: float) -> None:
        self._zoom = max(0.3, min(4.0, float(zoom)))
        self._update_content_size()
        if self._text_popover is not None:
            self._text_popover.set_pointing_to(
                self._pointing_rect_for_text(self._text_popover.annotation)
            )
        self.queue_draw()

    @property
    def zoom(self) -> float:
        return self._zoom

    def set_annotations(self, annotations: list[Annotation]) -> None:
        self._annotations = annotations
        if self._selected_id and not any(a.id == self._selected_id for a in annotations):
            self._selected_id = None
        self.queue_draw()

    def set_tool(
        self,
        tool: ToolMode,
        sig_item: SignatureItem | None = None,
        sig_path=None,
    ) -> None:
        self._close_text_popover()
        self._tool = tool
        self._pending_sig_item = None
        self._pending_sig_path = None
        if tool == "place_signature":
            self._pending_sig_item = sig_item
            self._pending_sig_path = sig_path
            self._selected_id = None
        self._set_text_hover_select(False)
        self._update_cursor()
        self._refresh_hover_snap()
        self.queue_draw()

    @property
    def tool(self) -> ToolMode:
        return self._tool

    def set_check_symbol(self, symbol: Literal["✓", "✗"]) -> None:
        self._check_symbol = symbol
        self.queue_draw()

    @property
    def check_symbol(self) -> Literal["✓", "✗"]:
        return self._check_symbol

    @property
    def selected_id(self) -> str | None:
        return self._selected_id

    def select_annotation(self, ann_id: str | None) -> None:
        self._selected_id = ann_id
        self.queue_draw()

    def delete_selected(self) -> bool:
        if not self._selected_id:
            return False
        return self.delete_annotation(self._selected_id)

    def delete_annotation(self, ann_id: str) -> bool:
        idx = next((i for i, a in enumerate(self._annotations) if a.id == ann_id), None)
        if idx is None:
            return False
        self._on_push_history()
        self._annotations.pop(idx)
        if self._selected_id == ann_id:
            self._selected_id = None
        self._on_annotations_changed()
        self.queue_draw()
        return True

    def place_signature_at(
        self,
        sig_item: SignatureItem,
        sig_path,
        x_pt: float,
        y_pt: float,
        allow_snap: bool = True,
    ) -> PlacedSignature:
        """Create and select a PlacedSignature centered horizontally around (x_pt, y_pt)."""
        width = max(36.0, sig_item.last_width_pt)
        height = width / max(0.2, sig_item.aspect_ratio)
        x = x_pt - width / 2.0
        y = y_pt - height / 2.0

        if allow_snap and not self._alt_pressed:
            x, y, _snap_f = find_signature_snap(
                self._page_layout, x, y, width, height, baseline_ratio=sig_item.baseline_ratio
            )

        x, y = self._clamp_rect_to_page(x, y, width, height)
        placed = PlacedSignature(
            page_index=self._page_index,
            signature_id=sig_item.id,
            image_path=sig_path,
            x=x,
            y=y,
            width=width,
            height=height,
            baseline_ratio=sig_item.baseline_ratio,
        )
        self._on_push_history()
        self._annotations.append(placed)
        self._selected_id = placed.id
        self._on_annotations_changed()
        self.queue_draw()
        return placed

    # --- Coordinate helpers ---

    def _page_size(self) -> tuple[float, float]:
        if self._doc is None:
            return (595.0, 842.0)
        return self._doc.get_page_size(self._page_index)

    def _update_content_size(self) -> None:
        if self._doc is None:
            self.set_content_width(1)
            self.set_content_height(1)
            return
        w_pt, h_pt = self._page_size()
        self.set_content_width(int(math.ceil(w_pt * self._zoom)) + PAGE_MARGIN_PX * 2)
        self.set_content_height(int(math.ceil(h_pt * self._zoom)) + PAGE_MARGIN_PX * 2)

    def _page_origin_px(self) -> tuple[float, float]:
        w_pt, h_pt = self._page_size()
        page_w_px = w_pt * self._zoom
        page_h_px = h_pt * self._zoom
        alloc_w = max(self.get_width(), page_w_px + PAGE_MARGIN_PX * 2)
        alloc_h = max(self.get_height(), page_h_px + PAGE_MARGIN_PX * 2)
        ox = (alloc_w - page_w_px) / 2.0
        oy = max(float(PAGE_MARGIN_PX), (alloc_h - page_h_px) / 2.0)
        return ox, oy

    def widget_to_page(self, wx: float, wy: float) -> tuple[float, float]:
        ox, oy = self._page_origin_px()
        return (wx - ox) / self._zoom, (wy - oy) / self._zoom

    def page_to_widget(self, px: float, py: float) -> tuple[float, float]:
        ox, oy = self._page_origin_px()
        return ox + px * self._zoom, oy + py * self._zoom

    def _clamp_rect_to_page(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
    ) -> tuple[float, float]:
        pw, ph = self._page_size()
        return (
            max(-w * 0.25, min(pw - w * 0.75, x)),
            max(-h * 0.25, min(ph - h * 0.75, y)),
        )

    def _page_annotations(self) -> list[Annotation]:
        return [a for a in self._annotations if a.page_index == self._page_index]

    def _get_selected(self) -> Annotation | None:
        if not self._selected_id:
            return None
        for a in self._annotations:
            if a.id == self._selected_id and a.page_index == self._page_index:
                return a
        return None

    # --- Hit testing ---

    def _hit_test_resize_handle(self, px: float, py: float) -> str:
        sel = self._get_selected()
        if not isinstance(sel, PlacedSignature):
            return ""
        tol = (HANDLE_RADIUS_PX + 4.5) / self._zoom
        corners = {
            "nw": (sel.x, sel.y),
            "ne": (sel.x + sel.width, sel.y),
            "sw": (sel.x, sel.y + sel.height),
            "se": (sel.x + sel.width, sel.y + sel.height),
        }
        for name, (cx, cy) in corners.items():
            if math.hypot(px - cx, py - cy) <= tol:
                return name
        return ""

    def _hit_test_annotation(self, px: float, py: float) -> Annotation | None:
        pad = 4.0 / self._zoom
        for ann in reversed(self._page_annotations()):
            x0, y0, x1, y1 = measure_annotation_bbox(self._measure_cr, ann)
            if (x0 - pad) <= px <= (x1 + pad) and (y0 - pad) <= py <= (y1 + pad):
                return ann
        return None

    def _hit_test_text(self, px: float, py: float) -> PlacedText | None:
        pad = 4.0 / self._zoom
        for ann in reversed(self._page_annotations()):
            if not isinstance(ann, PlacedText):
                continue
            x0, y0, x1, y1 = measure_annotation_bbox(self._measure_cr, ann)
            if (x0 - pad) <= px <= (x1 + pad) and (y0 - pad) <= py <= (y1 + pad):
                return ann
        return None

    def _set_text_hover_select(self, active: bool) -> None:
        if self._text_hover_select != active:
            self._text_hover_select = active
            if self._on_text_hover_select_changed is not None:
                self._on_text_hover_select_changed(active)

    def _update_cursor(self, px: float | None = None, py: float | None = None) -> None:
        if self._tool == "text":
            if self._text_hover_select:
                self.set_cursor(Gdk.Cursor.new_from_name("grab", None))
            else:
                self.set_cursor(Gdk.Cursor.new_from_name("text", None))
            return
        if self._tool == "date":
            self.set_cursor(Gdk.Cursor.new_from_name("text", None))
            return
        if self._tool in ("place_signature", "check"):
            self.set_cursor(Gdk.Cursor.new_from_name("crosshair", None))
            return
        if px is not None and py is not None:
            handle = self._hit_test_resize_handle(px, py)
            if handle in ("nw", "se"):
                self.set_cursor(Gdk.Cursor.new_from_name("nwse-resize", None))
                return
            if handle in ("ne", "sw"):
                self.set_cursor(Gdk.Cursor.new_from_name("nesw-resize", None))
                return
            if self._hit_test_annotation(px, py) is not None:
                self.set_cursor(Gdk.Cursor.new_from_name("grab", None))
                return
        self.set_cursor(None)

    def _refresh_hover_snap(self) -> None:
        self._active_snap = None
        self._active_sig_snap_field = None
        if self._hover_pt is None or self._doc is None:
            return
        px, py = self._hover_pt
        if self._tool in ("text", "date"):
            self._active_snap = find_snap_target(
                self._page_layout,
                px,
                py,
                allow_snap=not self._alt_pressed,
                fallback_style=self._last_text_style,
            )
        elif self._tool == "place_signature" and self._pending_sig_item is not None:
            w = max(36.0, self._pending_sig_item.last_width_pt)
            h = w / max(0.2, self._pending_sig_item.aspect_ratio)
            if not self._alt_pressed:
                _sx, _sy, field = find_signature_snap(
                    self._page_layout,
                    px - w / 2.0,
                    py - h / 2.0,
                    w,
                    h,
                    baseline_ratio=self._pending_sig_item.baseline_ratio,
                )
                self._active_sig_snap_field = field

    # --- Event handlers ---

    def _on_motion(self, _ctrl, wx: float, wy: float) -> None:
        if self._doc is None:
            return
        px, py = self.widget_to_page(wx, wy)
        self._hover_pt = (px, py)

        if self._tool == "select" and self._drag_mode == "none":
            hit = self._hit_test_annotation(px, py)
            new_hover = hit.id if hit else None
            if new_hover != self._hover_id:
                self._hover_id = new_hover
                self.queue_draw()
            self._update_cursor(px, py)
        elif self._tool == "text" and self._drag_mode == "none":
            hit_text = self._hit_test_text(px, py)
            if hit_text is not None:
                self._hover_id = hit_text.id
                self._active_snap = None
                self._set_text_hover_select(True)
                self._update_cursor(px, py)
                self.queue_draw()
            else:
                self._hover_id = None
                self._set_text_hover_select(False)
                self._update_cursor(px, py)
                self._refresh_hover_snap()
                self.queue_draw()
        else:
            self._refresh_hover_snap()
            self.queue_draw()

    def _on_leave(self, _ctrl) -> None:
        self._hover_pt = None
        self._hover_id = None
        self._active_snap = None
        self._active_sig_snap_field = None
        self._set_text_hover_select(False)
        self.queue_draw()

    def _on_key_pressed(self, _ctrl, keyval: int, _keycode: int, _state) -> bool:
        if keyval in (Gdk.KEY_Alt_L, Gdk.KEY_Alt_R):
            self._alt_pressed = True
            self._refresh_hover_snap()
            self.queue_draw()
            return False
        if keyval in (Gdk.KEY_Delete, Gdk.KEY_BackSpace):
            if self._selected_id:
                self.delete_selected()
                return True
        if keyval == Gdk.KEY_Escape:
            if self._tool != "select":
                self.set_tool("select")
                self._on_tool_changed("select")
                return True
            if self._selected_id:
                self._selected_id = None
                self.queue_draw()
                return True
        return False

    def _on_key_released(self, _ctrl, keyval: int, _keycode: int, _state) -> None:
        if keyval in (Gdk.KEY_Alt_L, Gdk.KEY_Alt_R):
            self._alt_pressed = False
            self._refresh_hover_snap()
            self.queue_draw()

    def _on_scroll(self, ctrl: Gtk.EventControllerScroll, _dx: float, dy: float) -> bool:
        state = ctrl.get_current_event_state()
        if state & Gdk.ModifierType.CONTROL_MASK:
            factor = 1.12 if dy < 0 else (1.0 / 1.12)
            self._on_zoom_requested(self._zoom * factor)
            return True
        return False

    def _on_pinch_begin(self, _gesture, _seq) -> None:
        self._pinch_base_zoom = self._zoom

    def _on_pinch_scale(self, _gesture, scale: float) -> None:
        self._on_zoom_requested(self._pinch_base_zoom * scale)

    def _on_sig_drop(self, _target, value: str, wx: float, wy: float) -> bool:
        if not isinstance(value, str) or not value.startswith("quick-sign-sig:"):
            return False
        sig_id = value.split(":", 1)[1]
        px, py = self.widget_to_page(wx, wy)
        self._on_signature_dropped(sig_id, px, py)
        return True

    def _on_click_pressed(self, gesture: Gtk.GestureClick, n_press: int, wx: float, wy: float) -> None:
        if self._doc is None:
            return
        self.grab_focus()
        px, py = self.widget_to_page(wx, wy)
        pw, ph = self._page_size()
        in_page = 0.0 <= px <= pw and 0.0 <= py <= ph
        state = gesture.get_current_event_state()
        alt_now = bool(state & Gdk.ModifierType.ALT_MASK) or self._alt_pressed
        shift_now = bool(state & Gdk.ModifierType.SHIFT_MASK)

        if self._tool == "place_signature" and self._pending_sig_item is not None and in_page:
            self.place_signature_at(
                self._pending_sig_item,
                self._pending_sig_path,
                px,
                py,
                allow_snap=not alt_now,
            )
            if not shift_now:
                self.set_tool("select")
                self._on_tool_changed("select")
            return

        if self._tool == "text" and in_page:
            hit_text = self._hit_test_text(px, py)
            if hit_text is not None:
                self._selected_id = hit_text.id
                self.queue_draw()
                if n_press == 2:
                    self._open_text_popover(hit_text)
                return

            snap = find_snap_target(
                self._page_layout,
                px,
                py,
                allow_snap=not alt_now,
                fallback_style=self._last_text_style,
            )
            self._on_push_history()
            placed = PlacedText(
                page_index=self._page_index,
                text="",
                x=snap.x,
                baseline_y=snap.baseline_y,
                style=snap.style.clone(),
                max_width=snap.field.width if snap.field else None,
            )
            self._annotations.append(placed)
            self._selected_id = placed.id
            self._last_text_style = placed.style.clone()
            self._on_annotations_changed()
            self.queue_draw()
            self._open_text_popover(placed)
            return

        if self._tool == "date" and in_page:
            snap = find_snap_target(
                self._page_layout,
                px,
                py,
                allow_snap=not alt_now,
                fallback_style=self._last_text_style,
            )
            today_str = date.today().strftime(self._date_format)
            self._on_push_history()
            placed = PlacedText(
                page_index=self._page_index,
                text=today_str,
                x=snap.x,
                baseline_y=snap.baseline_y,
                style=snap.style.clone(),
                max_width=snap.field.width if snap.field else None,
            )
            self._annotations.append(placed)
            self._selected_id = placed.id
            self._last_text_style = placed.style.clone()
            self._on_annotations_changed()
            self.queue_draw()
            if not shift_now:
                self.set_tool("select")
                self._on_tool_changed("select")
            return

        if self._tool == "check" and in_page:
            snap = find_snap_target(
                self._page_layout,
                px,
                py,
                allow_snap=False,
                fallback_style=self._last_text_style,
            )
            check_size = max(10.0, min(20.0, snap.style.font_size * 1.15))
            self._on_push_history()
            placed_check = PlacedCheck(
                page_index=self._page_index,
                symbol=self._check_symbol,
                cx=px,
                cy=py,
                size=check_size,
            )
            self._annotations.append(placed_check)
            self._selected_id = placed_check.id
            self._on_annotations_changed()
            self.queue_draw()
            return

        # Select mode
        if self._hit_test_resize_handle(px, py):
            return

        hit = self._hit_test_annotation(px, py)
        if hit is not None:
            self._selected_id = hit.id
            self.queue_draw()
            if n_press == 2 and isinstance(hit, PlacedText):
                self._open_text_popover(hit)
        else:
            self._selected_id = None
            self.queue_draw()

    def _on_drag_begin(self, _gesture: Gtk.GestureDrag, start_x: float, start_y: float) -> None:
        if self._doc is None or self._text_popover is not None or self._tool not in ("select", "text"):
            self._drag_mode = "none"
            return

        px, py = self.widget_to_page(start_x, start_y)
        self._drag_start_pt = (px, py)
        self._drag_pushed_history = False

        if self._tool == "text":
            hit_text = self._hit_test_text(px, py)
            if hit_text is not None:
                self._selected_id = hit_text.id
                self._drag_mode = "move"
                self._drag_orig_ann = hit_text.clone()
                self.queue_draw()
                return
            self._drag_mode = "none"
            return

        handle = self._hit_test_resize_handle(px, py)
        sel = self._get_selected()
        if handle and isinstance(sel, PlacedSignature):
            self._drag_mode = "resize"
            self._resize_corner = handle
            self._drag_orig_ann = sel.clone()
            return

        hit = self._hit_test_annotation(px, py)
        if hit is not None:
            self._selected_id = hit.id
            self._drag_mode = "move"
            self._drag_orig_ann = hit.clone()
            self.queue_draw()
            return

        self._drag_mode = "none"

    def _on_drag_update(self, gesture: Gtk.GestureDrag, offset_x: float, offset_y: float) -> None:
        if self._drag_mode == "none" or self._drag_orig_ann is None:
            return
        sel = self._get_selected()
        if sel is None:
            return
        if abs(offset_x) < 1.5 and abs(offset_y) < 1.5 and not self._drag_pushed_history:
            return

        if not self._drag_pushed_history:
            self._on_push_history()
            self._drag_pushed_history = True

        dx = offset_x / self._zoom
        dy = offset_y / self._zoom
        state = gesture.get_current_event_state()
        alt_now = bool(state & Gdk.ModifierType.ALT_MASK) or self._alt_pressed

        if self._drag_mode == "move":
            orig = self._drag_orig_ann
            if isinstance(sel, PlacedSignature) and isinstance(orig, PlacedSignature):
                nx = orig.x + dx
                ny = orig.y + dy
                if not alt_now:
                    nx, ny, snap_field = find_signature_snap(
                        self._page_layout,
                        nx,
                        ny,
                        sel.width,
                        sel.height,
                        baseline_ratio=sel.baseline_ratio,
                    )
                    self._active_sig_snap_field = snap_field
                else:
                    self._active_sig_snap_field = None
                sel.x, sel.y = self._clamp_rect_to_page(nx, ny, sel.width, sel.height)

            elif isinstance(sel, PlacedText) and isinstance(orig, PlacedText):
                nx = orig.x + dx
                ny = orig.baseline_y + dy
                if not alt_now:
                    snap = find_snap_target(self._page_layout, nx, ny, allow_snap=True)
                    if snap.snapped and snap.field is not None:
                        if snap.field.source == "table_cell":
                            ny = snap.baseline_y
                            if abs(nx - snap.field.snap_x) <= 24.0:
                                nx = snap.field.snap_x
                            self._active_snap = snap
                        elif abs(ny - snap.baseline_y) <= 10.0:
                            ny = snap.baseline_y
                            if abs(nx - snap.field.snap_x) <= 16.0:
                                nx = snap.field.snap_x
                            self._active_snap = snap
                        else:
                            self._active_snap = None
                    else:
                        self._active_snap = None
                else:
                    self._active_snap = None
                sel.x = nx
                sel.baseline_y = ny

            elif isinstance(sel, PlacedCheck) and isinstance(orig, PlacedCheck):
                sel.cx = orig.cx + dx
                sel.cy = orig.cy + dy

        elif self._drag_mode == "resize":
            orig = self._drag_orig_ann
            if isinstance(sel, PlacedSignature) and isinstance(orig, PlacedSignature):
                aspect = orig.width / max(1.0, orig.height)
                min_w = 24.0
                if self._resize_corner == "se":
                    new_w = max(min_w, orig.width + dx)
                    new_h = new_w / aspect
                    sel.x, sel.y, sel.width, sel.height = orig.x, orig.y, new_w, new_h
                elif self._resize_corner == "sw":
                    new_w = max(min_w, orig.width - dx)
                    new_h = new_w / aspect
                    sel.x = orig.x + orig.width - new_w
                    sel.y = orig.y
                    sel.width, sel.height = new_w, new_h
                elif self._resize_corner == "ne":
                    new_w = max(min_w, orig.width + dx)
                    new_h = new_w / aspect
                    sel.x = orig.x
                    sel.y = orig.y + orig.height - new_h
                    sel.width, sel.height = new_w, new_h
                elif self._resize_corner == "nw":
                    new_w = max(min_w, orig.width - dx)
                    new_h = new_w / aspect
                    sel.x = orig.x + orig.width - new_w
                    sel.y = orig.y + orig.height - new_h
                    sel.width, sel.height = new_w, new_h

        self.queue_draw()

    def _on_drag_end(self, _gesture, _ox: float, _oy: float) -> None:
        sel = self._get_selected()
        if self._drag_mode == "resize" and isinstance(sel, PlacedSignature) and self._drag_pushed_history:
            self._on_signature_resized(sel.signature_id, sel.width)
        if self._drag_pushed_history:
            self._on_annotations_changed()
        self._drag_mode = "none"
        self._drag_orig_ann = None
        self._active_sig_snap_field = None
        self._active_snap = None
        self.queue_draw()

    # --- Inline text popover ---

    def _close_text_popover(self) -> None:
        if self._text_popover is not None:
            pop = self._text_popover
            self._text_popover = None
            pop.popdown()

    def _pointing_rect_for_text(self, ann: PlacedText) -> Gdk.Rectangle:
        x0, y0, x1, y1 = measure_annotation_bbox(self._measure_cr, ann)
        wx0, wy0 = self.page_to_widget(x0, y0)
        wx1, wy1 = self.page_to_widget(x1, y1)

        rect = Gdk.Rectangle()
        rect.x = int(round(wx0))
        rect.y = int(round(wy0))
        rect.width = max(12, int(round(wx1 - wx0)))
        rect.height = max(12, int(round(wy1 - wy0)))
        return rect

    def _open_text_popover(self, ann: PlacedText) -> None:
        self._close_text_popover()
        rect = self._pointing_rect_for_text(ann)

        def _on_changed(updated: PlacedText) -> None:
            self._last_text_style = updated.style.clone()
            self.queue_draw()

        def _on_delete(ann_id: str) -> None:
            self._text_popover = None
            self.delete_annotation(ann_id)

        def _on_commit(final_ann: PlacedText) -> None:
            self._text_popover = None
            # Remove empty newly created text items so we don't leave ghost boxes
            if not final_ann.text.strip():
                self._annotations[:] = [a for a in self._annotations if a.id != final_ann.id]
                if self._selected_id == final_ann.id:
                    self._selected_id = None
            else:
                self._last_text_style = final_ann.style.clone()
            self._on_annotations_changed()
            self.queue_draw()

        pop = TextEditPopover(
            parent=self,
            annotation=ann,
            on_changed=_on_changed,
            on_delete=_on_delete,
            on_closed_commit=_on_commit,
        )
        pop.set_pointing_to(rect)
        self._text_popover = pop
        pop.popup()
        pop.focus_entry()

    # --- Drawing ---

    def _on_draw(
        self,
        _area: Gtk.DrawingArea,
        cr: cairo.Context,
        width: int,
        height: int,
    ) -> None:
        if self._doc is None:
            return

        w_pt, h_pt = self._page_size()
        page_w_px = w_pt * self._zoom
        page_h_px = h_pt * self._zoom
        ox, oy = self._page_origin_px()

        # Soft paper drop shadow
        cr.save()
        for layer, alpha in ((6, 0.05), (3, 0.08), (1, 0.12)):
            cr.set_source_rgba(0.0, 0.0, 0.0, alpha)
            cr.rectangle(ox - layer, oy + layer * 0.6, page_w_px + layer * 2, page_h_px + layer * 1.4)
            cr.fill()
        cr.restore()

        # Render cached HiDPI PDF page surface
        scale_factor = max(1, self.get_scale_factor())
        render_scale = self._zoom * scale_factor
        page_surf = self._doc.render_page(self._page_index, render_scale)
        cr.save()
        cr.translate(ox, oy)
        cr.scale(page_w_px / page_surf.get_width(), page_h_px / page_surf.get_height())
        cr.set_source_surface(page_surf, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_BILINEAR)
        cr.paint()
        cr.restore()

        # Draw all annotations in exact visual PDF point space (1 user unit = 1 pt)
        cr.save()
        cr.translate(ox, oy)
        cr.scale(self._zoom, self._zoom)

        for ann in self._page_annotations():
            draw_annotation(cr, ann, surface_cache=self._surface_cache)
            self._draw_annotation_chrome(cr, ann)

        # Draw live hover previews & magnetic snap guides
        self._draw_hover_guides(cr)
        cr.restore()

        # Subtle page frame border
        cr.save()
        cr.set_source_rgba(0.0, 0.0, 0.0, 0.14)
        cr.set_line_width(1.0)
        cr.rectangle(ox + 0.5, oy + 0.5, page_w_px - 1.0, page_h_px - 1.0)
        cr.stroke()
        cr.restore()

    def _draw_annotation_chrome(self, cr: cairo.Context, ann: Annotation) -> None:
        is_selected = ann.id == self._selected_id
        is_hovered = ann.id == self._hover_id and (
            self._tool == "select" or (self._tool == "text" and isinstance(ann, PlacedText))
        )
        if not is_selected and not is_hovered:
            return

        x0, y0, x1, y1 = measure_annotation_bbox(cr, ann)
        pad = 3.0 / self._zoom
        bx, by = x0 - pad, y0 - pad
        bw, bh = (x1 - x0) + pad * 2, (y1 - y0) + pad * 2

        cr.save()
        r, g, b = ACCENT_RGB
        if is_selected:
            cr.set_source_rgba(r, g, b, 0.92)
            cr.set_line_width(1.5 / self._zoom)
        else:
            cr.set_source_rgba(r, g, b, 0.45)
            cr.set_line_width(1.0 / self._zoom)
            cr.set_dash([4.0 / self._zoom, 3.0 / self._zoom])

        cr.rectangle(bx, by, bw, bh)
        cr.stroke()

        # Resize corner handles for selected signatures
        if is_selected and isinstance(ann, PlacedSignature):
            cr.set_dash([])
            radius = HANDLE_RADIUS_PX / self._zoom
            for cx, cy in (
                (ann.x, ann.y),
                (ann.x + ann.width, ann.y),
                (ann.x, ann.y + ann.height),
                (ann.x + ann.width, ann.y + ann.height),
            ):
                cr.arc(cx, cy, radius, 0, math.tau)
                cr.set_source_rgb(1.0, 1.0, 1.0)
                cr.fill_preserve()
                cr.set_source_rgb(r, g, b)
                cr.set_line_width(1.6 / self._zoom)
                cr.stroke()
        cr.restore()

    def _draw_hover_guides(self, cr: cairo.Context) -> None:
        r, g, b = ACCENT_RGB

        # 1. Signature snap guide (during drag or placement hover)
        if self._active_sig_snap_field is not None:
            f = self._active_sig_snap_field
            cr.save()
            cr.set_source_rgba(r, g, b, 0.75)
            cr.set_line_width(1.5 / self._zoom)
            cr.set_dash([5.0 / self._zoom, 3.0 / self._zoom])
            cr.move_to(f.x0, f.line_y)
            cr.line_to(f.x1, f.line_y)
            cr.stroke()
            cr.restore()

        # 2. Ghost preview when placing a signature
        if self._tool == "place_signature" and self._pending_sig_item is not None and self._hover_pt is not None:
            px, py = self._hover_pt
            w = max(36.0, self._pending_sig_item.last_width_pt)
            h = w / max(0.2, self._pending_sig_item.aspect_ratio)
            gx, gy = px - w / 2.0, py - h / 2.0
            if not self._alt_pressed:
                gx, gy, _snap_f = find_signature_snap(
                    self._page_layout,
                    gx,
                    gy,
                    w,
                    h,
                    baseline_ratio=self._pending_sig_item.baseline_ratio,
                )
            ghost = PlacedSignature(
                image_path=self._pending_sig_path,
                x=gx,
                y=gy,
                width=w,
                height=h,
                opacity=0.65,
            )
            draw_signature(cr, ghost, surface_cache=self._surface_cache)
            return

        # 3. Magnetic snap guide + caret for Text / Date tools (and during text drag)
        snap = self._active_snap
        if snap is not None and (self._tool in ("text", "date") or self._drag_mode == "move"):
            cr.save()
            if snap.snapped:
                if (
                    snap.field is not None
                    and snap.field.source == "table_cell"
                    and snap.field.y0 is not None
                    and snap.field.y1 is not None
                ):
                    # Soft blue highlight for the detected table cell
                    f = snap.field
                    cr.set_source_rgba(r, g, b, 0.09)
                    cr.rectangle(f.x0, f.y0, f.width, f.height)
                    cr.fill()
                    cr.set_source_rgba(r, g, b, 0.82)
                    cr.set_line_width(1.4 / self._zoom)
                    cr.rectangle(f.x0, f.y0, f.width, f.height)
                    cr.stroke()
                else:
                    # Highlight detected underline / baseline
                    cr.set_source_rgba(r, g, b, 0.85)
                    cr.set_line_width(1.5 / self._zoom)
                    cr.move_to(snap.guide_x0, snap.guide_y)
                    cr.line_to(snap.guide_x1, snap.guide_y)
                    cr.stroke()

                # Vertical caret showing exact text insertion start point
                caret_h = max(9.0, snap.style.font_size)
                cr.set_source_rgba(r, g, b, 0.95)
                cr.set_line_width(1.8 / self._zoom)
                cr.move_to(snap.x, snap.baseline_y - caret_h * 0.85)
                cr.line_to(snap.x, snap.baseline_y + caret_h * 0.12)
                cr.stroke()

            if self._tool == "date":
                preview_date = PlacedText(
                    text=date.today().strftime(self._date_format),
                    x=snap.x,
                    baseline_y=snap.baseline_y,
                    style=TextStyle(
                        font_family=snap.style.font_family,
                        font_size=snap.style.font_size,
                        bold=snap.style.bold,
                        italic=snap.style.italic,
                        color=(r, g, b),
                    ),
                )
                draw_text(cr, preview_date)

            # Tiny unobtrusive style badge near cursor (only in text/date hover)
            if self._tool in ("text", "date") and self._hover_pt is not None and not self._text_hover_select:
                badge_text = f"{snap.style.font_family} · {snap.style.font_size:g} pt"
                if snap.snapped:
                    badge_text += " · " + _("snapped")
                badge_y = (
                    snap.field.y0 - 4.0 / self._zoom
                    if (snap.snapped and snap.field is not None and snap.field.y0 is not None)
                    else snap.baseline_y - max(14.0, snap.style.font_size) - 6.0 / self._zoom
                )
                self._draw_small_badge(cr, snap.x, badge_y, badge_text)
            cr.restore()
            return

        # 4. Ghost preview for checkmark tool
        if self._tool == "check" and self._hover_pt is not None:
            px, py = self._hover_pt
            ghost_chk = PlacedCheck(
                symbol=self._check_symbol,
                cx=px,
                cy=py,
                size=13.0,
                color=(r, g, b),
            )
            draw_check(cr, ghost_chk)

    def _draw_small_badge(self, cr: cairo.Context, x: float, y: float, text: str) -> None:
        cr.save()
        font_pt = 10.0 / self._zoom
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(font_pt)
        ext = cr.text_extents(text)
        pad_x = 5.0 / self._zoom
        pad_y = 3.0 / self._zoom
        bw = ext.width + pad_x * 2
        bh = ext.height + pad_y * 2
        bx = max(4.0, x)
        by = max(4.0, y - bh)

        # Rounded pill background
        radius = 4.0 / self._zoom
        cr.new_sub_path()
        cr.arc(bx + bw - radius, by + radius, radius, -math.pi / 2, 0)
        cr.arc(bx + bw - radius, by + bh - radius, radius, 0, math.pi / 2)
        cr.arc(bx + radius, by + bh - radius, radius, math.pi / 2, math.pi)
        cr.arc(bx + radius, by + radius, radius, math.pi, 3 * math.pi / 2)
        cr.close_path()
        cr.set_source_rgba(0.12, 0.14, 0.18, 0.86)
        cr.fill()

        cr.set_source_rgb(0.96, 0.97, 0.99)
        cr.move_to(bx + pad_x, by + bh - pad_y - (ext.height + ext.y_bearing))
        cr.show_text(text)
        cr.restore()

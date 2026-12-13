"""Poppler-based PDF document loader and HiDPI page render cache."""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path

import cairo
import gi

gi.require_version("Poppler", "0.18")
from gi.repository import GLib, Poppler  # noqa: E402

from .i18n import _


class PdfDocument:
    """Loads a PDF via Poppler and caches rendered page surfaces by (page, scale)."""

    def __init__(self, path: Path, cache_size: int = 8) -> None:
        self.path = Path(path).resolve()
        if not self.path.exists():
            raise FileNotFoundError(_("PDF file not found: {path}").format(path=self.path))

        # Load from bytes so Poppler never holds an OS file lock (allows in-place saves on Windows)
        self._bytes = GLib.Bytes.new(self.path.read_bytes())
        self._doc = Poppler.Document.new_from_bytes(self._bytes, None)
        if self._doc is None:
            raise ValueError(_("Could not open PDF: {path}").format(path=self.path))

        self._cache_size = cache_size
        self._render_cache: OrderedDict[tuple[int, float], cairo.ImageSurface] = OrderedDict()

    @property
    def page_count(self) -> int:
        return self._doc.get_n_pages()

    def get_page(self, page_index: int) -> Poppler.Page:
        if not (0 <= page_index < self.page_count):
            raise IndexError(f"Indice pagina fuori intervallo: {page_index}")
        return self._doc.get_page(page_index)

    def get_page_size(self, page_index: int) -> tuple[float, float]:
        """Return visible (width, height) in PDF points (accounts for CropBox & Rotate)."""
        page = self.get_page(page_index)
        w, h = page.get_size()
        return float(w), float(h)

    def render_page(self, page_index: int, render_scale: float) -> cairo.ImageSurface:
        """Render a page to an ARGB32 Cairo ImageSurface at the given scale (zoom * HiDPI)."""
        scale_key = round(max(0.25, min(6.0, render_scale)), 3)
        key = (page_index, scale_key)
        cached = self._render_cache.get(key)
        if cached is not None:
            self._render_cache.move_to_end(key)
            return cached

        page = self.get_page(page_index)
        w_pt, h_pt = page.get_size()
        w_px = max(1, int(round(w_pt * scale_key)))
        h_px = max(1, int(round(h_pt * scale_key)))

        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w_px, h_px)
        cr = cairo.Context(surface)
        # White paper background
        cr.set_source_rgb(1.0, 1.0, 1.0)
        cr.paint()
        cr.scale(scale_key, scale_key)
        page.render(cr)

        self._render_cache[key] = surface
        while len(self._render_cache) > self._cache_size:
            self._render_cache.popitem(last=False)
        return surface

    def clear_cache(self) -> None:
        self._render_cache.clear()

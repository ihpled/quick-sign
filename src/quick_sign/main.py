"""Application entrypoint for Quick Sign."""

from __future__ import annotations

from pathlib import Path
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, Gtk  # noqa: E402

from . import APP_ID
from .i18n import setup_i18n
from .window import QuickSignWindow


def _find_css_path() -> Path | None:
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "data" / "style.css")
        candidates.append(Path(meipass) / "share" / "quick-sign" / "style.css")
    candidates.extend(
        [
            Path(__file__).resolve().parents[2] / "data" / "style.css",
            Path(__file__).resolve().parents[1] / "style.css",
            Path(__file__).resolve().parent / "data" / "style.css",
            Path("/app/share/quick-sign/style.css"),
            Path("/usr/local/share/quick-sign/style.css"),
            Path.home() / ".local" / "share" / "quick-sign" / "style.css",
        ]
    )
    for path in candidates:
        if path.exists():
            return path
    return None


class QuickSignApplication(Adw.Application):
    """Main libadwaita Application supporting single-instance and CLI file opening."""

    def __init__(self) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.HANDLES_OPEN,
        )

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        self._setup_bundled_icons()
        self._load_css()
        self._register_accels()

    def _setup_bundled_icons(self) -> None:
        meipass = getattr(sys, "_MEIPASS", None)
        if not meipass:
            return
        display = Gdk.Display.get_default()
        if display is None:
            return
        icons_dir = Path(meipass) / "share" / "icons"
        if icons_dir.is_dir():
            Gtk.IconTheme.get_for_display(display).add_search_path(str(icons_dir))
        Gtk.Window.set_default_icon_name(APP_ID)

    def _load_css(self) -> None:
        css_path = _find_css_path()
        if css_path is None:
            return
        provider = Gtk.CssProvider()
        provider.load_from_path(str(css_path))
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )

    def _register_accels(self) -> None:
        accel_map = {
            "win.open-pdf": ["<Control>o"],
            "win.save-copy": ["<Control>s"],
            "win.undo": ["<Control>z"],
            "win.redo": ["<Control><Shift>z", "<Control>y"],
            "win.zoom-in": ["<Control>plus", "<Control>equal", "<Control>KP_Add"],
            "win.zoom-out": ["<Control>minus", "<Control>KP_Subtract"],
            "win.zoom-fit": ["<Control>0", "<Control>KP_0"],
            "win.prev-page": ["Page_Up"],
            "win.next-page": ["Page_Down"],
            "win.toggle-sidebar": ["F9"],
            "win.show-shortcuts": ["<Control>question"],
        }
        for action, accels in accel_map.items():
            self.set_accels_for_action(action, accels)

    def do_activate(self) -> None:
        win = self.props.active_window
        if not win:
            win = QuickSignWindow(application=self)
        win.present()

    def do_open(self, files: list[Gio.File], _n_files: int, _hint: str) -> None:
        pdf_path: Path | None = None
        for gfile in files:
            p = gfile.get_path()
            if p and Path(p).exists():
                pdf_path = Path(p)
                break

        win = self.props.active_window
        if not win:
            win = QuickSignWindow(application=self, initial_pdf=pdf_path)
        elif pdf_path is not None and isinstance(win, QuickSignWindow):
            win.open_pdf(pdf_path)
        win.present()


def main(argv: list[str] | None = None) -> int:
    setup_i18n()
    app = QuickSignApplication()
    return app.run(sys.argv if argv is None else argv)


if __name__ == "__main__":
    raise SystemExit(main())

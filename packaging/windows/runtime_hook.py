"""PyInstaller runtime hook to configure GTK 4, libadwaita, GI, and GdkPixbuf paths on Windows."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sys
import tempfile


def _prepare_pixbuf_cache(root: Path) -> Path | None:
    """Materialize a loaders.cache with exact absolute DLL paths for any install/portable location."""
    template = root / "lib" / "gdk-pixbuf-2.0" / "2.10.0" / "loaders.cache"
    if not template.is_file():
        return None
    try:
        raw = template.read_text(encoding="utf-8")
        prefix = root.as_posix().rstrip("/") + "/"
        resolved = raw.replace('"lib/gdk-pixbuf-2.0/', f'"{prefix}lib/gdk-pixbuf-2.0/')
        digest = hashlib.sha256(prefix.encode("utf-8")).hexdigest()[:12]
        out_path = Path(tempfile.gettempdir()) / f"quicksign-pixbuf-loaders-{digest}.cache"
        if not out_path.exists() or out_path.read_text(encoding="utf-8") != resolved:
            out_path.write_text(resolved, encoding="utf-8")
        return out_path
    except OSError:
        return template


def _configure_bundle_env() -> None:
    meipass = getattr(sys, "_MEIPASS", None)
    if not meipass:
        return
    root = Path(meipass)

    if hasattr(os, "add_dll_directory"):
        for dll_dir in (root, root / "bin"):
            if dll_dir.is_dir():
                try:
                    os.add_dll_directory(str(dll_dir))
                except OSError:
                    pass

    os.environ["PATH"] = f"{root}{os.pathsep}{os.environ.get('PATH', '')}"

    typelib_dir = root / "lib" / "girepository-1.0"
    if typelib_dir.is_dir():
        os.environ["GI_TYPELIB_PATH"] = str(typelib_dir)

    share_dir = root / "share"
    if share_dir.is_dir():
        existing_xdg = os.environ.get("XDG_DATA_DIRS", "")
        os.environ["XDG_DATA_DIRS"] = f"{share_dir}{os.pathsep}{existing_xdg}" if existing_xdg else str(share_dir)

    schemas_dir = share_dir / "glib-2.0" / "schemas"
    if schemas_dir.is_dir():
        os.environ["GSETTINGS_SCHEMA_DIR"] = str(schemas_dir)

    locale_dir = share_dir / "locale"
    if locale_dir.is_dir():
        os.environ["QUICK_SIGN_LOCALEDIR"] = str(locale_dir)

    pixbuf_cache = _prepare_pixbuf_cache(root)
    if pixbuf_cache is not None:
        os.environ["GDK_PIXBUF_MODULE_FILE"] = str(pixbuf_cache)

    fonts_dir = root / "etc" / "fonts"
    if fonts_dir.is_dir():
        os.environ.setdefault("FONTCONFIG_PATH", str(fonts_dir))


_configure_bundle_env()

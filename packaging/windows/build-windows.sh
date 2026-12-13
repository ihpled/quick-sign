#!/usr/bin/env bash
# Build portable Windows x64 bundle (and optional Inno Setup installer) inside MSYS2 UCRT64.
# Usage (in MSYS2 UCRT64 shell from repo root):
#   bash packaging/windows/build-windows.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

MSYS_PREFIX="${MINGW_PREFIX:-/ucrt64}"
BUILD_TMP="$REPO_ROOT/build/win-stage"
DIST_DIR="$REPO_ROOT/dist"
APP_DIR="$DIST_DIR/QuickSign"
INTERNAL_DIR="$APP_DIR/_internal"

echo "==> Using MSYS2 prefix: $MSYS_PREFIX"
rm -rf "$BUILD_TMP" "$APP_DIR" "$DIST_DIR/QuickSign-windows-x64.zip"
mkdir -p "$BUILD_TMP/locale"

echo "==> 1. Generating Windows .ico from SVG icon..."
python3 - <<'PY'
from pathlib import Path
import gi
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf
from PIL import Image

svg = Path("data/icons/hicolor/scalable/apps/io.github.ihpled.QuickSign.svg")
out_ico = Path("build/win-stage/quick-sign.ico")
sizes = [16, 24, 32, 48, 64, 128, 256]
pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(svg), 256, 256, True)
mode = "RGBA" if pb.get_has_alpha() else "RGB"
img = Image.frombytes(mode, (pb.get_width(), pb.get_height()), pb.get_pixels(), "raw", mode, pb.get_rowstride()).convert("RGBA")
img.save(out_ico, format="ICO", sizes=[(s, s) for s in sizes])
print("Generated", out_ico)
PY

echo "==> 2. Compiling gettext .mo catalogs..."
for po_file in po/*.po; do
  lang="$(basename "$po_file" .po)"
  mkdir -p "$BUILD_TMP/locale/$lang/LC_MESSAGES"
  msgfmt "$po_file" -o "$BUILD_TMP/locale/$lang/LC_MESSAGES/quick-sign.mo"
done

echo "==> 3. Running PyInstaller (--onedir --windowed)..."
pyinstaller \
  --noconfirm \
  --clean \
  --onedir \
  --windowed \
  --name QuickSign \
  --icon "build/win-stage/quick-sign.ico" \
  --paths "src" \
  --runtime-hook "packaging/windows/runtime_hook.py" \
  --add-data "data/style.css;data" \
  --hidden-import gi \
  --hidden-import gi._gi_cairo \
  --hidden-import gi.repository.Poppler \
  --hidden-import cairo \
  --hidden-import pypdf \
  --hidden-import pdfminer.high_level \
  --hidden-import pdfminer.layout \
  "packaging/windows/entrypoint.py"

echo "==> 4. Bundling GTK 4, libadwaita, Poppler, GdkPixbuf, schemas, icons, and locales..."
mkdir -p \
  "$INTERNAL_DIR/gi_typelibs" \
  "$INTERNAL_DIR/lib/girepository-1.0" \
  "$INTERNAL_DIR/share/glib-2.0/schemas" \
  "$INTERNAL_DIR/share/icons/hicolor/scalable/apps" \
  "$INTERNAL_DIR/share/icons/hicolor/symbolic/apps" \
  "$INTERNAL_DIR/share/locale" \
  "$INTERNAL_DIR/etc"

# Required GI typelibs (place in BOTH gi_typelibs for pyi_rth_gi and lib/girepository-1.0)
TYPELIBS=(
  Adw-1.typelib
  Atk-1.0.typelib
  cairo-1.0.typelib
  freetype2-2.0.typelib
  Gdk-4.0.typelib
  GdkPixbuf-2.0.typelib
  GdkWin32-4.0.typelib
  Gio-2.0.typelib
  GLib-2.0.typelib
  GModule-2.0.typelib
  GObject-2.0.typelib
  Graphene-1.0.typelib
  Gsk-4.0.typelib
  Gtk-4.0.typelib
  HarfBuzz-0.0.typelib
  Pango-1.0.typelib
  PangoCairo-1.0.typelib
  PangoFT2-1.0.typelib
  PangoWin32-1.0.typelib
  Poppler-0.18.typelib
)
for tl in "${TYPELIBS[@]}"; do
  if [[ -f "$MSYS_PREFIX/lib/girepository-1.0/$tl" ]]; then
    cp "$MSYS_PREFIX/lib/girepository-1.0/$tl" "$INTERNAL_DIR/lib/girepository-1.0/"
    cp "$MSYS_PREFIX/lib/girepository-1.0/$tl" "$INTERNAL_DIR/gi_typelibs/"
  fi
done

# Copy core GTK4 / libadwaita / Poppler / Cairo / librsvg shared DLLs and their dependencies
WIN_MSYS_PREFIX="$(cygpath -m "$MSYS_PREFIX")"
WIN_INTERNAL_DIR="$(cygpath -m "$INTERNAL_DIR")"
python3 - "$WIN_MSYS_PREFIX" "$WIN_INTERNAL_DIR" <<'PY'
import os, re, shutil, subprocess, sys
from pathlib import Path

prefix = Path(sys.argv[1])
bin_dir = prefix / "bin"
dest = Path(sys.argv[2])

seeds = [
    "libgtk-4-1.dll",
    "libadwaita-1-0.dll",
    "libpoppler-glib-8.dll",
    "librsvg-2-2.dll",
    "libpangocairo-1.0-0.dll",
    "libcairo-2.dll",
    "libcairo-gobject-2.dll",
    "libpixman-1-0.dll",
    "libepoxy-0.dll",
    "libgdk_pixbuf-2.0-0.dll",
    "libgirepository-1.0-1.dll",
    "libgirepository-2.0-0.dll",
]
# Include GdkPixbuf loader DLLs as seeds too
loaders_dir = prefix / "lib" / "gdk-pixbuf-2.0" / "2.10.0" / "loaders"
if loaders_dir.is_dir():
    seeds.extend(str(p) for p in loaders_dir.glob("*.dll"))

visited = set()
queue = []
for s in seeds:
    p = Path(s) if os.path.isabs(s) else (bin_dir / s)
    if p.exists():
        queue.append(p)

dll_re = re.compile(r"DLL Name:\s+(\S+\.dll)", re.IGNORECASE)
while queue:
    cur = queue.pop()
    key = cur.name.lower()
    if key in visited:
        continue
    visited.add(key)
    if cur.parent == bin_dir:
        target = dest / cur.name
        if not target.exists():
            shutil.copy2(cur, target)
    try:
        out = subprocess.check_output(["objdump", "-p", str(cur)], text=True, stderr=subprocess.DEVNULL)
    except Exception:
        continue
    for dep in dll_re.findall(out):
        cand = bin_dir / dep
        if cand.exists() and dep.lower() not in visited:
            queue.append(cand)

print(f"Resolved {len(visited)} MSYS2 DLLs/modules.")
PY

# GLib spawn helpers (required on Windows)
for helper in gspawn-win64-helper.exe gspawn-win64-helper-console.exe; do
  [[ -f "$MSYS_PREFIX/bin/$helper" ]] && cp "$MSYS_PREFIX/bin/$helper" "$INTERNAL_DIR/"
done

# Compiled GSettings schemas (required by GTK 4)
cp "$MSYS_PREFIX/share/glib-2.0/schemas/gschemas.compiled" "$INTERNAL_DIR/share/glib-2.0/schemas/"

# GdkPixbuf loaders + relative loaders.cache
if [[ -d "$MSYS_PREFIX/lib/gdk-pixbuf-2.0/2.10.0/loaders" ]]; then
  mkdir -p "$INTERNAL_DIR/lib/gdk-pixbuf-2.0/2.10.0/loaders"
  cp "$MSYS_PREFIX/lib/gdk-pixbuf-2.0/2.10.0/loaders/"*.dll "$INTERNAL_DIR/lib/gdk-pixbuf-2.0/2.10.0/loaders/"
  GDK_PIXBUF_MODULEDIR="$(cygpath -m "$INTERNAL_DIR/lib/gdk-pixbuf-2.0/2.10.0/loaders")" \
    "$MSYS_PREFIX/bin/gdk-pixbuf-query-loaders.exe" > "$INTERNAL_DIR/lib/gdk-pixbuf-2.0/2.10.0/loaders.cache"
  # Rewrite absolute paths to relative paths so the portable zip works from ANY directory
  python3 - "$(cygpath -m "$INTERNAL_DIR/lib/gdk-pixbuf-2.0/2.10.0/loaders.cache")" <<'PY'
import re, sys
from pathlib import Path
cache_path = Path(sys.argv[1])
text = cache_path.read_text(encoding="utf-8")
text = re.sub(r'"[^"]*[\\/](libpixbufloader[^"]+\.dll)"', r'"lib/gdk-pixbuf-2.0/2.10.0/loaders/\1"', text)
cache_path.write_text(text, encoding="utf-8")
PY
fi

# Adwaita symbolic icons + hicolor + Quick Sign SVG icon
if [[ -d "$MSYS_PREFIX/share/icons/Adwaita" ]]; then
  mkdir -p "$INTERNAL_DIR/share/icons/Adwaita"
  cp -r "$MSYS_PREFIX/share/icons/Adwaita/symbolic" "$INTERNAL_DIR/share/icons/Adwaita/" 2>/dev/null || true
  cp "$MSYS_PREFIX/share/icons/Adwaita/index.theme" "$INTERNAL_DIR/share/icons/Adwaita/" 2>/dev/null || true
fi
if [[ -f "$MSYS_PREFIX/share/icons/hicolor/index.theme" ]]; then
  cp "$MSYS_PREFIX/share/icons/hicolor/index.theme" "$INTERNAL_DIR/share/icons/hicolor/"
fi
cp "$REPO_ROOT/data/icons/hicolor/scalable/apps/io.github.ihpled.QuickSign.svg" \
   "$INTERNAL_DIR/share/icons/hicolor/scalable/apps/"
cp "$REPO_ROOT/data/icons/hicolor/symbolic/apps/io.github.ihpled.QuickSign-symbolic.svg" \
   "$INTERNAL_DIR/share/icons/hicolor/symbolic/apps/"

# Poppler data + Fontconfig config
[[ -d "$MSYS_PREFIX/share/poppler" ]] && cp -r "$MSYS_PREFIX/share/poppler" "$INTERNAL_DIR/share/"
[[ -d "$MSYS_PREFIX/etc/fonts" ]] && cp -r "$MSYS_PREFIX/etc/fonts" "$INTERNAL_DIR/etc/"

# Compiled translations
cp -r "$BUILD_TMP/locale/"* "$INTERNAL_DIR/share/locale/"

echo "==> 5. Creating portable ZIP archive..."
python3 - <<'PY'
import shutil
from pathlib import Path
out = shutil.make_archive("dist/QuickSign-windows-x64", "zip", root_dir="dist", base_dir="QuickSign")
print("Created:", out)
PY

# Optional: build Inno Setup installer if iscc is available
ISCC=""
LOCALAPPDATA_UNIX="$(cygpath -u "${LOCALAPPDATA:-}" 2>/dev/null || true)"
for cand in "$(command -v iscc 2>/dev/null || true)" \
            "${LOCALAPPDATA_UNIX}/Programs/Inno Setup 6/ISCC.exe" \
            "/c/Program Files (x86)/Inno Setup 6/ISCC.exe" \
            "/c/Program Files/Inno Setup 6/ISCC.exe"; do
  if [[ -n "$cand" && -f "$cand" ]]; then
    ISCC="$cand"
    break
  fi
done

if [[ -n "$ISCC" ]]; then
  echo "==> 6. Building Inno Setup installer..."
  "$ISCC" "packaging/windows/quick-sign.iss"
else
  echo "==> Inno Setup (ISCC.exe) not found; skipping .exe installer (portable ZIP is ready)."
fi

echo "==> Done! Output in $DIST_DIR"

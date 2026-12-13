#!/usr/bin/env bash
# Build an Architecture: all Debian/Ubuntu .deb package into dist/.
# Works both on Debian/Ubuntu (using dpkg-deb) and on Fedora/other Linux (using ar + tar).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

PKG_NAME="quick-sign"
PKG_VERSION="0.1.0"
PKG_RELEASE="1"
DEB_FILE="dist/${PKG_NAME}_${PKG_VERSION}-${PKG_RELEASE}_all.deb"

STAGE_DIR="$REPO_ROOT/build/deb-stage"
MESON_BUILD="$STAGE_DIR/meson-build"
DATA_ROOT="$STAGE_DIR/data-root"
CTRL_ROOT="$STAGE_DIR/ctrl-root"

rm -rf "$STAGE_DIR" "$DEB_FILE"
mkdir -p "$DATA_ROOT" "$CTRL_ROOT" dist

echo "==> Building and staging via Meson (prefix=/usr)..."
meson setup "$MESON_BUILD" \
  --prefix=/usr \
  --bindir=bin \
  --datadir=share \
  --localedir=share/locale \
  --buildtype=release \
  -Dpython_bin=/usr/bin/python3
meson compile -C "$MESON_BUILD"
meson test -C "$MESON_BUILD" --print-errorlogs
DESTDIR="$DATA_ROOT" meson install -C "$MESON_BUILD" --no-rebuild

# Strip any Python bytecode caches so the .deb is clean and reproducible
find "$DATA_ROOT" -type d -name "__pycache__" -exec rm -rf {} +
find "$DATA_ROOT" -type f -name "*.pyc" -delete

# Include README and LICENSE as standard Debian doc
mkdir -p "$DATA_ROOT/usr/share/doc/${PKG_NAME}"
cp README.md "$DATA_ROOT/usr/share/doc/${PKG_NAME}/README.md"
cp LICENSE "$DATA_ROOT/usr/share/doc/${PKG_NAME}/LICENSE"

INSTALLED_SIZE="$(du -sk "$DATA_ROOT" | awk '{print $1}')"

cat > "$CTRL_ROOT/control" <<EOF
Package: ${PKG_NAME}
Version: ${PKG_VERSION}-${PKG_RELEASE}
Section: utils
Priority: optional
Architecture: all
Installed-Size: ${INSTALLED_SIZE}
Maintainer: Mauro <10436903+ihpled@users.noreply.github.com>
Homepage: https://github.com/ihpled/quick-sign
Depends: python3 (>= 3.11), python3-gi, python3-gi-cairo, python3-cairo, python3-pil, python3-pypdf, python3-pdfminer, gir1.2-gtk-4.0, gir1.2-adw-1, gir1.2-poppler-0.18, gir1.2-pango-1.0, hicolor-icon-theme
Description: Fast GNOME app to sign PDFs and fill forms
 Quick Sign is a native GNOME (GTK 4 + libadwaita) application for rapidly
 placing image signatures on PDF documents and filling manual forms with
 automatic font matching, underline and table cell snapping, signature
 background cleanup, and optional reversible Quick Sign metadata.
EOF

cat > "$CTRL_ROOT/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "configure" ]; then
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database -q /usr/share/applications || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
    elif command -v gtk4-update-icon-cache >/dev/null 2>&1; then
        gtk4-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
    fi
fi
exit 0
EOF

cat > "$CTRL_ROOT/postrm" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "remove" ] || [ "$1" = "purge" ]; then
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database -q /usr/share/applications || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
    elif command -v gtk4-update-icon-cache >/dev/null 2>&1; then
        gtk4-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
    fi
fi
exit 0
EOF

chmod 0755 "$CTRL_ROOT/postinst" "$CTRL_ROOT/postrm"
chmod 0644 "$CTRL_ROOT/control"

# Generate md5sums relative to root
(
  cd "$DATA_ROOT"
  find . -type f -printf '%P\n' | sort | xargs md5sum > "$CTRL_ROOT/md5sums"
)
chmod 0644 "$CTRL_ROOT/md5sums"

if command -v dpkg-deb >/dev/null 2>&1; then
  echo "==> Packaging with dpkg-deb..."
  mkdir -p "$DATA_ROOT/DEBIAN"
  cp -a "$CTRL_ROOT/"* "$DATA_ROOT/DEBIAN/"
  dpkg-deb --root-owner-group --build "$DATA_ROOT" "$DEB_FILE"
else
  echo "==> Packaging standard .deb archive with tar + ar..."
  printf '2.0\n' > "$STAGE_DIR/debian-binary"
  tar --owner=0 --group=0 --numeric-owner -C "$CTRL_ROOT" -cJf "$STAGE_DIR/control.tar.xz" \
    ./control ./md5sums ./postinst ./postrm
  tar --owner=0 --group=0 --numeric-owner -C "$DATA_ROOT" -cJf "$STAGE_DIR/data.tar.xz" \
    ./usr
  ar rcs "$DEB_FILE" \
    "$STAGE_DIR/debian-binary" \
    "$STAGE_DIR/control.tar.xz" \
    "$STAGE_DIR/data.tar.xz"
fi

echo "==> Done! Package created:"
ls -lh "$DEB_FILE"

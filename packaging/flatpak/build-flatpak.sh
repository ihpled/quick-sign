#!/usr/bin/env bash
# Build and package Quick Sign as a single-file Flatpak bundle (dist/QuickSign.flatpak).
# Requires: flatpak-builder (or org.flatpak.Builder) and org.gnome.Sdk//50.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

MANIFEST="packaging/flatpak/io.github.ihpled.QuickSign.yml"
BUILD_DIR="build/flatpak-build"
OSTREE_REPO="build/flatpak-repo"
BUNDLE_OUT="dist/QuickSign.flatpak"

if command -v flatpak-builder >/dev/null 2>&1; then
  FB=(flatpak-builder)
elif flatpak info org.flatpak.Builder >/dev/null 2>&1; then
  FB=(flatpak run org.flatpak.Builder)
else
  echo "Error: flatpak-builder not found."
  echo "Install it via: sudo dnf install flatpak-builder   (or: flatpak install flathub org.flatpak.Builder)"
  exit 1
fi

mkdir -p dist build

echo "==> Building Flatpak from $MANIFEST..."
"${FB[@]}" \
  --force-clean \
  --user \
  --install-deps-from=flathub \
  --default-branch=stable \
  --repo="$OSTREE_REPO" \
  "$BUILD_DIR" \
  "$MANIFEST"

echo "==> Exporting single-file bundle to $BUNDLE_OUT..."
flatpak build-bundle \
  "$OSTREE_REPO" \
  "$BUNDLE_OUT" \
  io.github.ihpled.QuickSign \
  stable

echo "==> Done! Install locally with:"
echo "    flatpak install --user --reinstall $BUNDLE_OUT"

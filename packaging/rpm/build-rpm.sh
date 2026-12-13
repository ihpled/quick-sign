#!/usr/bin/env bash
# Build RPM packages into dist/.
# Usage:
#   bash packaging/rpm/build-rpm.sh            # Fedora (.fc*.noarch.rpm + .src.rpm)
#   bash packaging/rpm/build-rpm.sh --opensuse # openSUSE (.opensuse.noarch.rpm)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

TARGET="${1:-fedora}"
SPEC="packaging/rpm/quick-sign.spec"
NAME="$(awk '/^Name:/ {print $2; exit}' "$SPEC")"
VERSION="$(awk '/^Version:/ {print $2; exit}' "$SPEC")"
TOPDIR="$REPO_ROOT/build/rpmbuild-${TARGET#--}"

rm -rf "$TOPDIR"
mkdir -p "$TOPDIR"/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS} dist

echo "==> Creating clean source tarball ${NAME}-${VERSION}.tar.gz..."
git archive --format=tar.gz --prefix="${NAME}-${VERSION}/" HEAD \
  -o "$TOPDIR/SOURCES/${NAME}-${VERSION}.tar.gz"
cp "$SPEC" "$TOPDIR/SPECS/"

RPMBUILD_FLAGS=()
if [[ "$TARGET" == "--opensuse" ]]; then
  echo "==> Building openSUSE noarch RPM package..."
  RPMBUILD_FLAGS+=(-bb --nodeps --define "suse_version 1600" --define "dist .opensuse")
else
  # Allow local builds when meson is installed in ~/.local/bin instead of the meson RPM
  if ! rpm -q meson >/dev/null 2>&1 && command -v meson >/dev/null 2>&1; then
    echo "==> Note: using local meson ($(command -v meson)); passing --nodeps to rpmbuild."
    RPMBUILD_FLAGS+=(--nodeps)
  fi
  echo "==> Building Fedora RPM packages..."
  RPMBUILD_FLAGS+=(-ba)
fi

rpmbuild "${RPMBUILD_FLAGS[@]}" \
  --define "_topdir $TOPDIR" \
  "$TOPDIR/SPECS/$(basename "$SPEC")"

cp "$TOPDIR"/RPMS/noarch/*.rpm dist/
if compgen -G "$TOPDIR/SRPMS/*.rpm" >/dev/null; then
  cp "$TOPDIR"/SRPMS/*.rpm dist/
fi

echo "==> Done! Packages in dist/:"
ls -lh dist/*.rpm

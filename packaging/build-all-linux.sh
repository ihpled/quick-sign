#!/usr/bin/env bash
# Build all Linux distribution packages into dist/ and generate SHA256SUMS.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "=== [1/5] Fedora RPM (.noarch.rpm + .src.rpm) ==="
bash packaging/rpm/build-rpm.sh

echo "=== [2/5] openSUSE RPM (.opensuse.noarch.rpm) ==="
bash packaging/rpm/build-rpm.sh --opensuse

echo "=== [3/5] Debian / Ubuntu DEB (_all.deb) ==="
bash packaging/deb/build-deb.sh

echo "=== [4/5] Arch Linux package (-any.pkg.tar.zst) ==="
bash packaging/arch/build-arch.sh

echo "=== [5/5] Flatpak bundle (.flatpak) ==="
bash packaging/flatpak/build-flatpak.sh

echo "=== Generating dist/SHA256SUMS ==="
(
  cd dist
  shopt -s nullglob
  rm -f SHA256SUMS
  files=(*.rpm *.deb *.pkg.tar.zst *.flatpak *.exe *.zip)
  if (( ${#files[@]} > 0 )); then
    sha256sum -- "${files[@]}" > SHA256SUMS
  fi
)

echo "=== All artifacts in dist/ ==="
ls -lh dist/
cat dist/SHA256SUMS

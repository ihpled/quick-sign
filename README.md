# Quick Sign

A fast, native GNOME (GTK 4 + libadwaita) application for placing image signatures on PDF documents and filling manual forms with automatic font, size, underline, and table cell detection.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="data/screenshots/main-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="data/screenshots/main-light.png">
    <img alt="Quick Sign main window" src="data/screenshots/main-light.png" width="900">
  </picture>
</p>

## Installation

### Linux — Flatpak (Recommended, Automatic Updates)

Quick Sign is distributed via its own GPG-signed Flatpak repository hosted on GitHub Pages. Install in one command and receive future updates automatically through `flatpak update` or GNOME Software:

```bash
flatpak install --user https://ihpled.github.io/quick-sign/flatpak/io.github.ihpled.QuickSign.flatpakref
```

Or add the remote explicitly first:

```bash
flatpak remote-add --user --if-not-exists quick-sign https://ihpled.github.io/quick-sign/flatpak/quick-sign.flatpakrepo
flatpak install --user quick-sign io.github.ihpled.QuickSign
```

*(You can also download the standalone `QuickSign.flatpak` bundle from [GitHub Releases](https://github.com/ihpled/quick-sign/releases/latest) or visit the [Quick Sign Download Page](https://ihpled.github.io/quick-sign/).)*

### Linux — Native Distribution Packages

Download the package for your distribution from [GitHub Releases](https://github.com/ihpled/quick-sign/releases/latest):

- **Ubuntu 24.04+ / Debian:**
  ```bash
  sudo apt install ./quick-sign_*_all.deb
  ```
- **Fedora:**
  ```bash
  sudo dnf install ./quick-sign-*.fc*.noarch.rpm
  ```
- **openSUSE (Tumbleweed / Leap):**
  ```bash
  sudo zypper install ./quick-sign-*.opensuse.noarch.rpm
  ```
- **Arch Linux / Manjaro / EndeavourOS:**
  ```bash
  sudo pacman -U ./quick-sign-*-any.pkg.tar.zst
  ```

### Windows (x64)

- **Installer (recommended, no admin rights required):** download `QuickSign-Setup-x64.exe` from [GitHub Releases](https://github.com/ihpled/quick-sign/releases/latest).
- **Portable ZIP:** download `QuickSign-windows-x64.zip`, extract it, and run `QuickSign.exe`.
- **WinGet:** manifest submitted ([microsoft/winget-pkgs#505289](https://github.com/microsoft/winget-pkgs/pull/505289)); once merged, install with:
  ```powershell
  winget install ihpled.QuickSign
  ```

## Key Features

- **Local signature library** (`~/.local/share/quick-sign/signatures/` on Linux, `%APPDATA%\quick-sign\signatures\` on Windows) with previews that stay legible in dark mode, a default signature, remembered last placement width, and an adjustable **baseline offset** per signature.
- **Automatic cleanup on import:** smooth removal of light paper backgrounds (from photos or scans), automatic margin cropping, and ink recoloring (*Original / Black / Blue*).
- **Quick insertion of text, today's date, and checkmarks (`✓` / `✗`):**
  - Automatically matches font family, size, and color from surrounding PDF text (via Pango/Fontconfig), with a clean fallback for scanned PDFs.
  - **Magnetic snapping** to underlines (`____`, `....`, `----`), vector rules, and **empty table cells** (hold `Alt` for free positioning).
  - Hovering over placed text in `T` mode lets you immediately select, drag, or double-click to edit it.
- **Explicit non-destructive WYSIWYG export (`Save…`):**
  - **Save final copy…** produces a clean PDF with no extra metadata, ready to send.
  - **Save editable copy…** embeds a separate layer and compressed Quick Sign metadata so you can reopen and keep editing later.
- **Internationalization (I18N):** automatic system locale detection with full support for **English, Italian, German, French, and Spanish**.

## Running & Developing on Linux (GNOME)

```bash
# Launch
quick-sign [path/to/file.pdf]

# Run automated tests
.venv/bin/pytest -v

# Compile translations and install for the current user (~/.local)
meson setup builddir --wipe --prefix="$HOME/.local" -Dpython_bin="$PWD/.venv/bin/python"
meson compile -C builddir
meson test -C builddir
meson install -C builddir
```

## Packaging on Linux

### Flatpak (Universal Linux)

The Flatpak manifest is in `packaging/flatpak/io.github.ihpled.QuickSign.yml` (based on `org.gnome.Platform//50` with a strict XDG portal sandbox).

```bash
# Build the standalone bundle dist/QuickSign.flatpak
bash packaging/flatpak/build-flatpak.sh

# Install the generated bundle
flatpak install --user --reinstall dist/QuickSign.flatpak
```

### RPM (Fedora & openSUSE)

The spec file is in `packaging/rpm/quick-sign.spec` (`noarch` package, compatible with both **Fedora** and **openSUSE Tumbleweed/Leap** via `%if 0%{?suse_version}` conditionals).

```bash
# Build dist/quick-sign-*.fc*.noarch.rpm and .src.rpm (Fedora)
bash packaging/rpm/build-rpm.sh

# Build dist/quick-sign-*.opensuse.noarch.rpm (openSUSE)
bash packaging/rpm/build-rpm.sh --opensuse

# Install on Fedora / openSUSE
sudo dnf install dist/quick-sign-*.fc*.noarch.rpm
sudo zypper install dist/quick-sign-*.opensuse.noarch.rpm
```

### DEB (Ubuntu 24.04+ / Debian)

`packaging/deb/build-deb.sh` builds a standard `Architecture: all` package (works both on Debian/Ubuntu and directly from Fedora):

```bash
# Build dist/quick-sign_*_all.deb
bash packaging/deb/build-deb.sh

# Install on Ubuntu/Debian (automatically resolves dependencies via apt)
sudo apt install ./dist/quick-sign_*_all.deb
```

### Arch Linux (`PKGBUILD` / `.pkg.tar.zst`)

`packaging/arch/PKGBUILD` uses only official Arch (`extra`) repository dependencies and works on Arch, Manjaro, EndeavourOS, and derivatives:

```bash
# Native build on Arch Linux (from tag v0.1.0)
cd packaging/arch && makepkg -si

# Or generate dist/quick-sign-*-any.pkg.tar.zst directly (even from Fedora)
bash packaging/arch/build-arch.sh
sudo pacman -U dist/quick-sign-*-any.pkg.tar.zst
```

### Build All Linux Packages at Once

```bash
bash packaging/build-all-linux.sh
```

Generates all Linux packages (Fedora `.rpm`, openSUSE `.rpm`, `.deb`, `.pkg.tar.zst`, `.flatpak`) along with `dist/SHA256SUMS`.

## Building for Windows (x64)

### Option A: Automated via GitHub Actions

Trigger the **Release** workflow (`.github/workflows/release.yml`) manually or by pushing a `v*` tag. It builds and uploads all Linux packages (`.deb`, Fedora/openSUSE `.rpm`, Arch `.pkg.tar.zst`, `.flatpak`), both Windows x64 bundles (`QuickSign-windows-x64.zip` portable and `QuickSign-Setup-x64.exe` per-user installer), and `SHA256SUMS`, publishing them automatically as a GitHub Release on `v*` tags.

### Option B: Local Build on Windows (MSYS2 UCRT64)

1. Install [MSYS2](https://www.msys2.org/) (and optionally [Inno Setup 6](https://jrsoftware.org/isinfo.php) for the `.exe` installer).
2. Open the **MSYS2 UCRT64** shell and run:

```bash
pacman -S --needed \
  mingw-w64-ucrt-x86_64-python mingw-w64-ucrt-x86_64-python-pip \
  mingw-w64-ucrt-x86_64-python-gobject mingw-w64-ucrt-x86_64-python-cairo \
  mingw-w64-ucrt-x86_64-python-pillow mingw-w64-ucrt-x86_64-python-cryptography \
  mingw-w64-ucrt-x86_64-python-charset-normalizer mingw-w64-ucrt-x86_64-python-pytest \
  mingw-w64-ucrt-x86_64-pyinstaller mingw-w64-ucrt-x86_64-gtk4 \
  mingw-w64-ucrt-x86_64-libadwaita mingw-w64-ucrt-x86_64-poppler \
  mingw-w64-ucrt-x86_64-librsvg mingw-w64-ucrt-x86_64-adwaita-icon-theme \
  mingw-w64-ucrt-x86_64-hicolor-icon-theme mingw-w64-ucrt-x86_64-gettext \
  mingw-w64-ucrt-x86_64-binutils

pip install --break-system-packages pypdf pdfminer.six
bash packaging/windows/build-windows.sh
```

The portable archive will be created at `dist/QuickSign-windows-x64.zip` (and `dist/QuickSign-Setup-x64.exe` if Inno Setup is installed).

## License

Quick Sign is free software licensed under the **GNU General Public License v3.0 or later** (`GPL-3.0-or-later`). See [LICENSE](LICENSE) for the full text.

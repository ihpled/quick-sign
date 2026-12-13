# Quick Sign

App nativa GNOME (GTK 4 + libadwaita) per apporre rapidamente firme da immagine su PDF e compilare moduli con rilevamento automatico di font, dimensione, sottolineature e celle di tabella.

## Funzionalità principali
- **Libreria firme locale** (`~/.local/share/quick-sign/signatures/` su Linux, `%APPDATA%\quick-sign\signatures\` su Windows), con anteprime sempre leggibili in modalità scura, firma predefinita, memoria dell'ultima larghezza e **offset della linea di base** regolabile per ogni firma.
- **Pulizia automatica all'importazione:** rimozione graduale dello sfondo chiaro (foto/scansioni su carta), ritaglio automatico margini e cambio inchiostro (*Originale / Nero / Blu*).
- **Inserimento rapido di testo, data odierna e spunte (`✓`/`✗`):**
  - Rileva automaticamente font, dimensione e colore dal testo del PDF (con matching Pango/Fontconfig) e fallback pulito sui PDF scansionati.
  - **Aggancio magnetico** a sottolineature (`____`, `....`, `----`), linee vettoriali e **celle di tabella vuote** (tieni premuto `Alt` per posizionamento libero).
  - Passando il mouse su un testo già inserito in modalità `T` si può subito selezionare, spostare o modificare con doppio clic.
- **Salvataggio esplicito WYSIWYG non distruttivo** (`Salva…`):
  - **Salva copia finale…** (PDF pulito senza metadati, pronto da inviare).
  - **Salva copia modificabile…** (include layer separato e metadati compressi per riaprire e modificare in seguito in Quick Sign).
- **Multilingua (I18N):** rilevamento automatico della lingua di sistema con supporto a **Italiano, Inglese, Tedesco, Francese e Spagnolo**.

## Avvio e Sviluppo su Linux (GNOME)
```bash
# Avvio
quick-sign [percorso/file.pdf]

# Test automatici
.venv/bin/pytest -v

# Compilazione traduzioni e installazione utente (~/.local)
meson setup builddir --wipe --prefix="$HOME/.local" -Dpython_bin="$PWD/.venv/bin/python"
meson compile -C builddir
meson test -C builddir
meson install -C builddir
```

## Build Flatpak (Linux universale)
Il manifest Flatpak è in `packaging/flatpak/io.github.ihpled.QuickSign.yml` (basato su `org.gnome.Platform//50` con sandbox stretta tramite portali XDG).
```bash
# Crea il bundle autonomo dist/QuickSign.flatpak
bash packaging/flatpak/build-flatpak.sh

# Installa il bundle appena creato
flatpak install --user --reinstall dist/QuickSign.flatpak
```

## Build RPM (Fedora e openSUSE)
Lo spec file è in `packaging/rpm/quick-sign.spec` (pacchetto `noarch`, compatibile sia con **Fedora** sia con **openSUSE Tumbleweed/Leap** tramite blocchi `%if 0%{?suse_version}`).
```bash
# Crea dist/quick-sign-*.fc*.noarch.rpm e .src.rpm (Fedora)
bash packaging/rpm/build-rpm.sh

# Crea dist/quick-sign-*.opensuse.noarch.rpm (openSUSE)
bash packaging/rpm/build-rpm.sh --opensuse

# Installazione su Fedora / openSUSE
sudo dnf install dist/quick-sign-*.fc*.noarch.rpm
sudo zypper install dist/quick-sign-*.opensuse.noarch.rpm
```

## Build DEB (Ubuntu 24.04+ / Debian)
Lo script `packaging/deb/build-deb.sh` crea un pacchetto `Architecture: all` standard (funziona sia su Debian/Ubuntu sia direttamente da Fedora):
```bash
# Crea dist/quick-sign_*_all.deb
bash packaging/deb/build-deb.sh

# Installazione su Ubuntu/Debian (risolve in automatico le dipendenze via apt)
sudo apt install ./dist/quick-sign_*_all.deb
```

## Build Arch Linux (`PKGBUILD` / `.pkg.tar.zst`)
Il file `packaging/arch/PKGBUILD` usa tutte le dipendenze ufficiali dei repository Arch (`extra`) e funziona su Arch, Manjaro, EndeavourOS e derivate:
```bash
# Compilazione nativa su Arch Linux (da tag v0.1.0)
cd packaging/arch && makepkg -si

# Oppure generazione diretta del pacchetto dist/quick-sign-*-any.pkg.tar.zst (anche da Fedora)
bash packaging/arch/build-arch.sh
sudo pacman -U dist/quick-sign-*-any.pkg.tar.zst
```

## Build di tutti i pacchetti Linux in un colpo solo
```bash
bash packaging/build-all-linux.sh
```
Genera tutti i pacchetti Linux (`.rpm` Fedora, `.rpm` openSUSE, `.deb`, `.pkg.tar.zst`, `.flatpak`) e il file `dist/SHA256SUMS`.

## Build per Windows (x64)

### Opzione A: Automatica con GitHub Actions
Carica il repository su GitHub e avvia manualmente il workflow **Build Windows Bundle** (`.github/workflows/build-windows.yml`) o crea un tag `v*`: genera e carica come artifact sia `QuickSign-windows-x64.zip` (portatile) sia `QuickSign-Setup-x64.exe` (installer senza privilegi di amministratore).

### Opzione B: Locale in una VM Windows (MSYS2 UCRT64)
1. Installa [MSYS2](https://www.msys2.org/) (e opzionalmente [Inno Setup 6](https://jrsoftware.org/isinfo.php) per l'installer `.exe`).
2. Apri la shell **MSYS2 UCRT64** ed esegui:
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
Troverai il pacchetto portatile in `dist/QuickSign-windows-x64.zip` (e l'installer in `dist/QuickSign-Setup-x64.exe` se Inno Setup è presente).

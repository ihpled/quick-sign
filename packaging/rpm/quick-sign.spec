Name:           quick-sign
Version:        0.1.0
Release:        1%{?dist}
Summary:        Fast GNOME app to sign PDFs and fill forms

License:        GPL-3.0-or-later
URL:            https://github.com/ihpled/quick-sign
Source0:        https://github.com/ihpled/quick-sign/archive/v%{version}/%{name}-%{version}.tar.gz
BuildArch:      noarch

BuildRequires:  meson >= 0.62
BuildRequires:  python3 >= 3.11
BuildRequires:  desktop-file-utils
%if 0%{?suse_version}
BuildRequires:  ninja
BuildRequires:  gettext-tools
BuildRequires:  AppStream
%else
BuildRequires:  ninja-build
BuildRequires:  gettext
BuildRequires:  appstream
%endif

Requires:       python3 >= 3.11
Requires:       python3-gobject
Requires:       python3-cairo
Requires:       python3-pypdf
Requires:       hicolor-icon-theme
%if 0%{?suse_version}
Requires:       python3-gobject-cairo
Requires:       python3-Pillow
Requires:       python3-pdfminer.six
Requires:       typelib-1_0-Gtk-4_0
Requires:       typelib-1_0-Adw-1
Requires:       typelib-1_0-Poppler-0_18
Requires:       typelib-1_0-Pango-1_0
%else
Requires:       python3-pillow
Requires:       python3-pdfminer
Requires:       gtk4
Requires:       libadwaita
Requires:       poppler-glib
%endif

%description
Quick Sign is a native GNOME (GTK 4 + libadwaita) application for rapidly
placing image signatures on PDF documents and filling manual forms with
automatic font matching, underline and table cell snapping, signature
background cleanup, and optional reversible Quick Sign metadata.

%prep
%autosetup

%build
meson setup _build \
  --prefix=%{_prefix} \
  --bindir=%{_bindir} \
  --datadir=%{_datadir} \
  --localedir=%{_datadir}/locale \
  --buildtype=release \
  -Dpython_bin=%{_bindir}/python3
meson compile -C _build

%install
DESTDIR=%{buildroot} meson install -C _build --no-rebuild
%find_lang %{name}

%check
meson test -C _build --print-errorlogs

%files -f %{name}.lang
%license LICENSE
%doc README.md
%{_bindir}/quick-sign
%{_datadir}/quick-sign/
%{_datadir}/applications/io.github.ihpled.QuickSign.desktop
%{_datadir}/metainfo/io.github.ihpled.QuickSign.metainfo.xml
%{_datadir}/icons/hicolor/scalable/apps/io.github.ihpled.QuickSign.svg
%{_datadir}/icons/hicolor/symbolic/apps/io.github.ihpled.QuickSign-symbolic.svg

%changelog
* Sat Dec 12 2026 Mauro <10436903+ihpled@users.noreply.github.com> - 0.1.0-1
- Initial RPM package (Fedora and openSUSE)

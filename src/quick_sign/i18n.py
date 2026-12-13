"""Internationalization (GNU gettext) with automatic system locale detection."""

from __future__ import annotations

import gettext
import locale
import os
from pathlib import Path
import sys

DOMAIN = "quick-sign"

_translation: gettext.NullTranslations = gettext.NullTranslations()
_current_lang: str = "en"


def _candidate_locale_dirs() -> list[Path]:
    dirs: list[Path] = []
    env_dir = os.environ.get("QUICK_SIGN_LOCALEDIR")
    if env_dir:
        dirs.append(Path(env_dir))

    # PyInstaller frozen bundle (Windows/portable)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        dirs.append(Path(meipass) / "share" / "locale")

    # Installed user/system GNOME locale directories
    if sys.platform == "win32":
        dirs.append(Path(sys.executable).resolve().parent / "share" / "locale")
    else:
        xdg_data = os.environ.get("XDG_DATA_HOME")
        user_share = Path(xdg_data) if xdg_data else Path.home() / ".local" / "share"
        dirs.append(user_share / "locale")
        dirs.append(Path("/app/share/locale"))
        dirs.append(Path("/usr/local/share/locale"))
        dirs.append(Path("/usr/share/locale"))

    # Development tree fallback (compiled by Meson or local scripts)
    repo_root = Path(__file__).resolve().parents[2]
    dirs.append(repo_root / "builddir" / "locale")
    dirs.append(repo_root / "po" / "locale")
    return dirs


def find_locale_dir() -> Path | None:
    for d in _candidate_locale_dirs():
        if d.is_dir() and any(d.glob(f"*/LC_MESSAGES/{DOMAIN}.mo")):
            return d
    return None


def detect_system_locale() -> str:
    """Return the active system locale string (e.g. 'it_IT', 'de_DE', 'en_US')."""
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(var, "").strip()
        if val and val.upper() not in ("C", "POSIX"):
            first = val.split(":")[0]
            return first.split(".")[0]

    if sys.platform == "win32":
        try:
            import ctypes

            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            win_loc = locale.windows_locale.get(lang_id)
            if win_loc:
                return win_loc
        except Exception:
            pass

    try:
        loc = locale.getlocale()[0]
        if loc:
            return loc
    except Exception:
        pass
    return "en_US"


def setup_i18n(
    languages: list[str] | None = None,
    localedir: Path | None = None,
) -> None:
    """Initialize gettext translations for the system locale (or explicit languages for tests)."""
    global _translation, _current_lang

    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass

    detected = detect_system_locale()
    effective_languages = languages
    # On Windows, Python's gettext only inspects POSIX env vars when languages=None
    if effective_languages is None and sys.platform == "win32":
        effective_languages = [detected, detected.split("_")[0]]

    resolved_dir = localedir or find_locale_dir()
    if resolved_dir is not None:
        try:
            gettext.bindtextdomain(DOMAIN, str(resolved_dir))
            gettext.textdomain(DOMAIN)
        except Exception:
            pass
        _translation = gettext.translation(
            DOMAIN,
            localedir=str(resolved_dir),
            languages=effective_languages,
            fallback=True,
        )
    else:
        _translation = gettext.NullTranslations()

    if languages:
        _current_lang = languages[0]
    else:
        _current_lang = detected


def _(message: str) -> str:
    return _translation.gettext(message)


def ngettext(singular: str, plural: str, n: int) -> str:
    return _translation.ngettext(singular, plural, n)


def default_date_format() -> str:
    """Return a locale-appropriate short date format."""
    loc = _current_lang.lower()
    if loc.startswith("de"):
        return "%d.%m.%Y"
    if loc.startswith("en_us"):
        return "%m/%d/%Y"
    return "%d/%m/%Y"


# Initialize immediately on import using system locale
setup_i18n()

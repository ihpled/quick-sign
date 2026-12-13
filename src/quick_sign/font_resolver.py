"""PDF font name cleanup and Linux/GNOME Pango font matching."""

from __future__ import annotations

import re
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import PangoCairo  # noqa: E402


# Metric-compatible Linux/GNOME font substitution candidates
METRIC_ALIASES: dict[str, list[str]] = {
    "arial": ["Arial", "Liberation Sans", "Arimo", "DejaVu Sans", "Cantarell", "Sans"],
    "helvetica": ["Helvetica", "Liberation Sans", "Nimbus Sans", "Arimo", "DejaVu Sans", "Sans"],
    "helvetica neue": ["Helvetica Neue", "Liberation Sans", "Cantarell", "DejaVu Sans", "Sans"],
    "nimbus sans": ["Nimbus Sans", "Liberation Sans", "DejaVu Sans", "Sans"],
    "times new roman": ["Times New Roman", "Liberation Serif", "Tinos", "Nimbus Roman", "DejaVu Serif", "Serif"],
    "times": ["Times", "Liberation Serif", "Nimbus Roman", "Tinos", "DejaVu Serif", "Serif"],
    "nimbus roman": ["Nimbus Roman", "Liberation Serif", "DejaVu Serif", "Serif"],
    "calibri": ["Calibri", "Carlito", "Liberation Sans", "Cantarell", "DejaVu Sans", "Sans"],
    "cambria": ["Cambria", "Caladea", "Liberation Serif", "DejaVu Serif", "Serif"],
    "courier new": ["Courier New", "Liberation Mono", "Cousine", "DejaVu Sans Mono", "Monospace"],
    "courier": ["Courier", "Liberation Mono", "Nimbus Mono PS", "DejaVu Sans Mono", "Monospace"],
    "consolas": ["Consolas", "Liberation Mono", "DejaVu Sans Mono", "Monospace"],
    "verdana": ["Verdana", "DejaVu Sans", "Liberation Sans", "Cantarell", "Sans"],
    "tahoma": ["Tahoma", "DejaVu Sans", "Liberation Sans", "Cantarell", "Sans"],
    "segoe ui": ["Segoe UI", "Cantarell", "Liberation Sans", "DejaVu Sans", "Sans"],
    "georgia": ["Georgia", "Liberation Serif", "DejaVu Serif", "Serif"],
    "garamond": ["EB Garamond", "URW Garamond", "Liberation Serif", "DejaVu Serif", "Serif"],
    "palatino": ["URW Palladio", "Liberation Serif", "DejaVu Serif", "Serif"],
    "trebuchet ms": ["Trebuchet MS", "DejaVu Sans", "Liberation Sans", "Sans"],
    "open sans": ["Open Sans", "Cantarell", "Liberation Sans", "DejaVu Sans", "Sans"],
    "roboto": ["Roboto", "Cantarell", "Liberation Sans", "DejaVu Sans", "Sans"],
    "lato": ["Lato", "Cantarell", "Liberation Sans", "DejaVu Sans", "Sans"],
    "inter": ["Inter", "Cantarell", "Liberation Sans", "DejaVu Sans", "Sans"],
    "noto sans": ["Noto Sans", "Cantarell", "Liberation Sans", "DejaVu Sans", "Sans"],
    "noto serif": ["Noto Serif", "Liberation Serif", "DejaVu Serif", "Serif"],
    "dejavu sans": ["DejaVu Sans", "Liberation Sans", "Cantarell", "Sans"],
    "dejavu serif": ["DejaVu Serif", "Liberation Serif", "Serif"],
    "dejavu sans mono": ["DejaVu Sans Mono", "Liberation Mono", "Monospace"],
    "liberation sans": ["Liberation Sans", "DejaVu Sans", "Cantarell", "Sans"],
    "liberation serif": ["Liberation Serif", "DejaVu Serif", "Serif"],
    "liberation mono": ["Liberation Mono", "DejaVu Sans Mono", "Monospace"],
    "cantarell": ["Cantarell", "Liberation Sans", "DejaVu Sans", "Sans"],
}

_SUBSET_PREFIX_RE = re.compile(r"^[A-Z]{6}\+")
_BOLD_RE = re.compile(r"(bold|semibold|demibold|demi|black|heavy|extrabold|[-_,]bd\b|bd$)", re.IGNORECASE)
_ITALIC_RE = re.compile(r"(italic|oblique|slanted|[-_,]it\b|[-_,]obl\b|it$)", re.IGNORECASE)
_STYLE_SUFFIX_RE = re.compile(
    r"([-_, ]+(bold|italic|oblique|regular|roman|medium|light|thin|semibold|demibold|"
    r"condensed|narrow|black|heavy|mt|ps|std|pro|lt|rg|bd|it|bi|obl))+",
    re.IGNORECASE,
)
_TRAILING_TAGS_RE = re.compile(r"(PSMT|PS|MT|Std|Pro|Regular|BoldItalic|BoldOblique|Bold|Italic|Oblique)$")
_CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z])(?=[A-Z])")


class FontResolver:
    """Resolves raw PDF font names to the closest installed GNOME/Pango font family."""

    def __init__(self, available_families: list[str] | None = None) -> None:
        if available_families is None:
            available_families = self._query_system_families()
        self._families_lower: dict[str, str] = {f.lower(): f for f in available_families}
        self._cache: dict[str, tuple[str, bool, bool]] = {}

    @staticmethod
    def _query_system_families() -> list[str]:
        try:
            font_map = PangoCairo.font_map_get_default()
            return [fam.get_name() for fam in font_map.list_families()]
        except Exception:
            return ["Sans", "Serif", "Monospace"]

    def default_sans(self) -> str:
        for candidate in ("Liberation Sans", "Cantarell", "DejaVu Sans", "Noto Sans", "Sans"):
            found = self._families_lower.get(candidate.lower())
            if found:
                return found
        return "Sans"

    def _pick_first_installed(self, candidates: list[str]) -> str | None:
        for cand in candidates:
            found = self._families_lower.get(cand.lower())
            if found:
                return found
        return None

    @staticmethod
    def parse_pdf_font_name(raw_name: str) -> tuple[str, bool, bool]:
        """Extract cleaned family guess, bold, and italic flags from a raw PDF font name."""
        if not raw_name:
            return ("", False, False)

        cleaned = _SUBSET_PREFIX_RE.sub("", raw_name.strip())
        # Normalize comma-separated PostScript style tags (e.g. "Arial,BoldItalic")
        bold = bool(_BOLD_RE.search(cleaned))
        italic = bool(_ITALIC_RE.search(cleaned))

        # Remove explicit style suffixes
        base = _STYLE_SUFFIX_RE.sub("", cleaned)
        base = base.split(",")[0].strip()
        # Repeatedly strip fused PostScript/TrueType tags at the end
        for _ in range(4):
            updated = _TRAILING_TAGS_RE.sub("", base).strip("-_ ")
            if updated == base:
                break
            base = updated

        # Split CamelCase names (e.g. "TimesNewRoman" -> "Times New Roman")
        base = base.replace("_", " ").replace("-", " ")
        base = _CAMEL_SPLIT_RE.sub(" ", base)
        base = re.sub(r"\s+", " ", base).strip()
        return (base, bold, italic)

    def resolve(self, raw_font_name: str) -> tuple[str, bool, bool]:
        """Return (installed_pango_family, is_bold, is_italic) for a PDF font name."""
        key = raw_font_name or ""
        cached = self._cache.get(key)
        if cached is not None:
            return cached

        base, bold, italic = self.parse_pdf_font_name(key)
        low = base.lower()

        # 1. Exact installed family match
        if low in self._families_lower:
            res = (self._families_lower[low], bold, italic)
            self._cache[key] = res
            return res

        # 2. Metric-compatible alias lookup (exact or prefix match)
        if low in METRIC_ALIASES:
            picked = self._pick_first_installed(METRIC_ALIASES[low])
            if picked:
                res = (picked, bold, italic)
                self._cache[key] = res
                return res

        for alias_key, candidates in METRIC_ALIASES.items():
            if alias_key in low or (low and low in alias_key):
                picked = self._pick_first_installed(candidates)
                if picked:
                    res = (picked, bold, italic)
                    self._cache[key] = res
                    return res

        # 3. Partial match against installed families
        if low and len(low) >= 4:
            for fam_low, fam_real in self._families_lower.items():
                if low in fam_low:
                    res = (fam_real, bold, italic)
                    self._cache[key] = res
                    return res

        # 4. Generic classification fallback
        if any(k in low for k in ("mono", "courier", "code", "console", "typewriter", "fixed")):
            picked = self._pick_first_installed(["Liberation Mono", "DejaVu Sans Mono", "Monospace"]) or "Monospace"
        elif any(k in low for k in ("serif", "times", "roman", "garamond", "georgia", "palatino", "cambria", "minion")):
            picked = self._pick_first_installed(["Liberation Serif", "DejaVu Serif", "Serif"]) or "Serif"
        else:
            picked = self.default_sans()

        res = (picked, bold, italic)
        self._cache[key] = res
        return res


def normalize_pdf_color(ncolor: object) -> tuple[float, float, float]:
    """Convert pdfminer graphicstate ncolor (gray, RGB, CMYK) into safe RGB 0..1."""
    if ncolor is None:
        return (0.0, 0.0, 0.0)
    if isinstance(ncolor, (int, float)):
        g = max(0.0, min(1.0, float(ncolor)))
        rgb = (g, g, g)
    elif isinstance(ncolor, (list, tuple)):
        vals = [max(0.0, min(1.0, float(v))) for v in ncolor if isinstance(v, (int, float))]
        if len(vals) == 1:
            rgb = (vals[0], vals[0], vals[0])
        elif len(vals) == 3:
            rgb = (vals[0], vals[1], vals[2])
        elif len(vals) == 4:
            c, m, y, k = vals
            rgb = ((1.0 - c) * (1.0 - k), (1.0 - m) * (1.0 - k), (1.0 - y) * (1.0 - k))
        else:
            return (0.0, 0.0, 0.0)
    else:
        return (0.0, 0.0, 0.0)

    # Avoid inheriting invisible white/near-white text from dark header banners
    luminance = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
    if luminance > 0.85:
        return (0.0, 0.0, 0.0)
    return rgb

"""Image loading and cleanup pipeline for imported signatures (Pillow + SVG support)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from PIL import Image, ImageOps


InkColor = Literal["original", "black", "blue"]

INK_RGB: dict[str, tuple[int, int, int]] = {
    "black": (18, 18, 24),
    "blue": (16, 52, 148),
}


@dataclass
class CleanupOptions:
    remove_background: bool = True
    threshold: int = 215  # 120..250 luminance above which pixels become transparent
    softness: int = 45  # anti-alias transition band below threshold
    autocrop: bool = True
    ink_color: InkColor = "original"
    max_dimension: int = 1600


def _load_svg_as_pil(path: Path, target_width: int = 1200) -> Image.Image:
    """Render SVG to a PIL RGBA Image using GdkPixbuf (librsvg on GNOME)."""
    import gi

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
        str(path), target_width, -1, True
    )
    width = pixbuf.get_width()
    height = pixbuf.get_height()
    has_alpha = pixbuf.get_has_alpha()
    rowstride = pixbuf.get_rowstride()
    pixels = pixbuf.get_pixels()
    mode = "RGBA" if has_alpha else "RGB"
    img = Image.frombytes(mode, (width, height), pixels, "raw", mode, rowstride)
    return img.convert("RGBA")


def load_signature_image(path: Path) -> Image.Image:
    """Load PNG, JPEG, WebP, BMP, TIFF or SVG as an RGBA PIL Image (with EXIF orientation)."""
    path = Path(path)
    if path.suffix.lower() == ".svg":
        return _load_svg_as_pil(path)
    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img)
        return img.convert("RGBA")


def has_significant_transparency(image: Image.Image) -> bool:
    """Detect whether the image already has a transparent background (e.g. exported PNG)."""
    rgba = image.convert("RGBA")
    alpha = rgba.getchannel("A")
    # Sample border pixels to check if corners/edges are already transparent
    w, h = rgba.size
    if w == 0 or h == 0:
        return False
    border_coords = [
        (0, 0),
        (w - 1, 0),
        (0, h - 1),
        (w - 1, h - 1),
        (w // 2, 0),
        (w // 2, h - 1),
        (0, h // 2),
        (w - 1, h // 2),
    ]
    transparent_border = sum(1 for x, y in border_coords if alpha.getpixel((x, y)) < 32)
    return transparent_border >= 4


def remove_light_background(
    image: Image.Image,
    threshold: int = 215,
    softness: int = 45,
) -> Image.Image:
    """Convert light paper background to smooth transparency without harsh halos."""
    rgba = image.convert("RGBA")
    gray = rgba.convert("L")
    orig_alpha = rgba.getchannel("A")

    low = max(0, threshold - max(1, softness))
    high = min(255, max(low + 1, threshold))
    span = float(high - low)

    # Build 256-entry LUT mapping luminance -> background alpha multiplier (0..255)
    lut: list[int] = []
    for lum in range(256):
        if lum >= high:
            lut.append(0)
        elif lum <= low:
            lut.append(255)
        else:
            frac = (high - lum) / span
            # Slight S-curve keeps strokes crisp while smoothing edges
            lut.append(int(round(255.0 * (frac ** 0.85))))

    bg_alpha = gray.point(lut)
    # Combine original alpha and background alpha via pixelwise min/multiply
    r, g, b, _ = rgba.split()
    if orig_alpha.getextrema() == (255, 255):
        new_alpha = bg_alpha
    else:
        oa_bytes = orig_alpha.tobytes()
        ba_bytes = bg_alpha.tobytes()
        combined = bytes((oa * ba) // 255 for oa, ba in zip(oa_bytes, ba_bytes))
        new_alpha = Image.frombytes("L", rgba.size, combined)

    return Image.merge("RGBA", (r, g, b, new_alpha))


def autocrop_transparent(
    image: Image.Image,
    alpha_cutoff: int = 12,
    padding: int = 6,
) -> Image.Image:
    """Crop away empty transparent borders, keeping a small clean margin."""
    rgba = image.convert("RGBA")
    alpha = rgba.getchannel("A")
    mask = alpha.point(lambda a: 255 if a > alpha_cutoff else 0)
    bbox = mask.getbbox()
    if bbox is None:
        return rgba
    x0, y0, x1, y1 = bbox
    x0 = max(0, x0 - padding)
    y0 = max(0, y0 - padding)
    x1 = min(rgba.width, x1 + padding)
    y1 = min(rgba.height, y1 + padding)
    return rgba.crop((x0, y0, x1, y1))


def recolor_ink(image: Image.Image, ink_color: InkColor) -> Image.Image:
    """Recolor visible ink strokes to pure black or fountain-pen blue while preserving alpha."""
    if ink_color == "original" or ink_color not in INK_RGB:
        return image.convert("RGBA")
    rgba = image.convert("RGBA")
    r_val, g_val, b_val = INK_RGB[ink_color]
    alpha = rgba.getchannel("A")
    # Darken slightly modulated by stroke darkness so pen pressure shading survives
    gray = rgba.convert("L")
    a_bytes = alpha.tobytes()
    g_bytes = gray.tobytes()
    # Keep alpha proportional to stroke presence; if image had no background removal, modulate alpha too
    out = bytearray(len(a_bytes) * 4)
    idx = 0
    for a, lum in zip(a_bytes, g_bytes):
        # Mix toward pure ink color; lighter grays keep subtle variation
        tint = 0.75 + 0.25 * (1.0 - lum / 255.0)
        out[idx] = min(255, int(r_val * tint + (1.0 - tint) * lum * 0.25))
        out[idx + 1] = min(255, int(g_val * tint + (1.0 - tint) * lum * 0.25))
        out[idx + 2] = min(255, int(b_val * tint + (1.0 - tint) * lum * 0.25))
        out[idx + 3] = a
        idx += 4
    return Image.frombytes("RGBA", rgba.size, bytes(out))


def process_signature_image(
    image: Image.Image,
    options: CleanupOptions,
) -> Image.Image:
    """Run the full non-destructive signature cleanup pipeline."""
    result = image.convert("RGBA")

    # Downscale oversized photos early for fast interactive preview
    max_dim = max(200, options.max_dimension)
    if result.width > max_dim or result.height > max_dim:
        result.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

    if options.remove_background:
        result = remove_light_background(
            result,
            threshold=options.threshold,
            softness=options.softness,
        )

    if options.autocrop:
        result = autocrop_transparent(result)

    if options.ink_color != "original":
        result = recolor_ink(result, options.ink_color)

    return result

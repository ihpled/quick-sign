"""Tests for signature background removal, autocrop, and ink recoloring."""

from PIL import Image, ImageDraw

from quick_sign.image_cleanup import (
    CleanupOptions,
    autocrop_transparent,
    has_significant_transparency,
    process_signature_image,
    recolor_ink,
    remove_light_background,
)


def _make_paper_scan() -> Image.Image:
    # Off-white paper background with a dark pen stroke in the center
    img = Image.new("RGBA", (300, 140), (242, 240, 236, 255))
    draw = ImageDraw.Draw(img)
    draw.line((80, 90, 220, 50), fill=(25, 25, 30, 255), width=6)
    return img


def test_background_removal_and_autocrop() -> None:
    scan = _make_paper_scan()
    assert has_significant_transparency(scan) is False

    cleaned = remove_light_background(scan, threshold=215, softness=45)
    # Corners must be completely transparent
    assert cleaned.getpixel((0, 0))[3] == 0
    assert cleaned.getpixel((299, 139))[3] == 0
    # Center of dark stroke must remain opaque
    assert cleaned.getpixel((150, 70))[3] == 255
    assert has_significant_transparency(cleaned) is True

    cropped = autocrop_transparent(cleaned, padding=4)
    assert cropped.width < 170
    assert cropped.height < 70


def test_recolor_ink_blue_preserves_transparency() -> None:
    scan = _make_paper_scan()
    result = process_signature_image(
        scan,
        CleanupOptions(
            remove_background=True,
            threshold=215,
            autocrop=True,
            ink_color="blue",
        ),
    )
    # Corner stays transparent
    assert result.getpixel((0, 0))[3] == 0
    # Find an opaque pixel and confirm blue channel dominates red
    raw = result.tobytes()
    opaque = [
        (raw[i], raw[i + 1], raw[i + 2], raw[i + 3])
        for i in range(0, len(raw), 4)
        if raw[i + 3] > 220
    ]
    assert opaque
    r, g, b, _ = opaque[len(opaque) // 2]
    assert b > r + 40
    assert b > g

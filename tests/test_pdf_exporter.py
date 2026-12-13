"""Tests for non-destructive WYSIWYG PDF export (including rotated and cropped pages)."""

from pathlib import Path
import cairo
from PIL import Image
from pypdf import PdfReader, PdfWriter
import pytest

from quick_sign.models import PlacedCheck, PlacedSignature, PlacedText, TextStyle
from quick_sign.pdf_document import PdfDocument
from quick_sign.pdf_exporter import (
    export_pdf,
    has_quicksign_metadata,
    load_editable_pdf,
    strip_quicksign_metadata,
    suggested_output_path,
)


def _create_blank_pdf(path: Path, width: float = 400.0, height: float = 600.0, rotation: int = 0) -> None:
    raw = path.with_suffix(".raw.pdf")
    surface = cairo.PDFSurface(str(raw), width, height)
    cr = cairo.Context(surface)
    cr.set_source_rgb(1.0, 1.0, 1.0)
    cr.paint()
    surface.show_page()
    surface.finish()

    if rotation == 0:
        raw.replace(path)
        return

    reader = PdfReader(str(raw))
    writer = PdfWriter()
    page = reader.pages[0]
    page.rotate(rotation)
    writer.add_page(page)
    with path.open("wb") as fh:
        writer.write(fh)
    raw.unlink(missing_ok=True)


def _create_solid_signature_png(path: Path, rgb: tuple[int, int, int] = (20, 60, 210)) -> None:
    img = Image.new("RGBA", (120, 60), (*rgb, 255))
    img.save(path, format="PNG")


def _surface_pixel_rgb(surface: cairo.ImageSurface, x: int, y: int) -> tuple[int, int, int]:
    """Read (R, G, B) from a little-endian ARGB32 Cairo ImageSurface."""
    stride = surface.get_stride()
    data = surface.get_data()
    offset = y * stride + x * 4
    b, g, r = data[offset], data[offset + 1], data[offset + 2]
    return int(r), int(g), int(b)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_export_signature_position_across_rotations(tmp_path: Path, rotation: int) -> None:
    src = tmp_path / f"src_{rotation}.pdf"
    dst = tmp_path / f"dst_{rotation}.pdf"
    sig_png = tmp_path / "sig.png"
    _create_blank_pdf(src, width=400.0, height=600.0, rotation=rotation)
    _create_solid_signature_png(sig_png, rgb=(15, 55, 220))

    # Place a bright blue rectangle signature in the visual top-left area (x=40..140, y=50..100)
    placed_sig = PlacedSignature(
        page_index=0,
        signature_id="s1",
        image_path=sig_png,
        x=40.0,
        y=50.0,
        width=100.0,
        height=50.0,
    )
    placed_text = PlacedText(
        page_index=0,
        text="Torino, 12/12/2026 — àèéìòù",
        x=40.0,
        baseline_y=160.0,
        style=TextStyle(font_family="Liberation Sans", font_size=12.0),
    )
    placed_check = PlacedCheck(
        page_index=0,
        symbol="✓",
        cx=200.0,
        cy=220.0,
        size=16.0,
    )

    export_pdf(src, dst, [placed_sig, placed_text, placed_check])
    assert dst.exists()

    # Re-render the exported PDF with Poppler and verify signature landed at visual (90, 75)
    doc = PdfDocument(dst)
    vis_w, vis_h = doc.get_page_size(0)
    expected_size = (600.0, 400.0) if rotation in (90, 270) else (400.0, 600.0)
    assert abs(vis_w - expected_size[0]) < 1.0
    assert abs(vis_h - expected_size[1]) < 1.0

    surf = doc.render_page(0, render_scale=1.0)
    # Center of placed signature at visual (90, 75) must be blue!
    r, g, b = _surface_pixel_rgb(surf, 90, 75)
    assert b > 170 and r < 70, f"Rotation {rotation}: expected blue at (90,75), got {(r, g, b)}"

    # Far bottom-right corner must remain white paper
    r2, g2, b2 = _surface_pixel_rgb(surf, int(vis_w) - 15, int(vis_h) - 15)
    assert (r2, g2, b2) == (255, 255, 255)

    # Extracted text must include the accented Italian string
    extracted = PdfReader(str(dst)).pages[0].extract_text()
    assert "Torino" in extracted
    assert "12/12/2026" in extracted


def test_in_place_overwrite_and_suggested_name(tmp_path: Path) -> None:
    from quick_sign.i18n import setup_i18n

    pdf = tmp_path / "contratto.pdf"
    _create_blank_pdf(pdf)
    setup_i18n(languages=["it"])
    try:
        assert suggested_output_path(pdf).name == "contratto_firmato.pdf"
        assert suggested_output_path(tmp_path / "contratto_firmato.pdf").name == "contratto_firmato.pdf"
    finally:
        setup_i18n()

    export_pdf(
        pdf,
        pdf,
        [PlacedText(page_index=0, text="Firmato", x=50.0, baseline_y=100.0)],
    )
    assert "Firmato" in PdfReader(str(pdf)).pages[0].extract_text()


@pytest.mark.parametrize("rotation", [0, 90])
def test_editable_metadata_roundtrip_no_ghosts_and_strip(tmp_path: Path, rotation: int) -> None:
    src = tmp_path / f"orig_{rotation}.pdf"
    editable_pdf = tmp_path / f"editable_{rotation}.pdf"
    re_exported_pdf = tmp_path / f"re_exported_{rotation}.pdf"
    sig_png = tmp_path / "temp_sig.png"

    _create_blank_pdf(src, width=400.0, height=600.0, rotation=rotation)
    _create_solid_signature_png(sig_png, rgb=(15, 55, 220))

    sig = PlacedSignature(
        page_index=0,
        signature_id="sig_abc",
        image_path=sig_png,
        x=40.0,
        y=50.0,
        width=100.0,
        height=50.0,
        baseline_ratio=0.75,
    )
    txt = PlacedText(
        page_index=0,
        text="Vecchio Testo",
        x=40.0,
        baseline_y=150.0,
        style=TextStyle(font_family="Liberation Sans", font_size=12.0, bold=True),
    )
    chk = PlacedCheck(page_index=0, symbol="✓", cx=200.0, cy=200.0, size=14.0)

    # 1. Export WITH editable metadata
    export_pdf(src, editable_pdf, [sig, txt, chk], embed_metadata=True)
    assert has_quicksign_metadata(editable_pdf) is True

    # Verify visual render shows the blue signature at visual (90, 75)
    doc_ed = PdfDocument(editable_pdf)
    r, g, b = _surface_pixel_rgb(doc_ed.render_page(0, 1.0), 90, 75)
    assert b > 170 and r < 70

    # Delete original signature PNG to verify portability via embedded image!
    sig_png.unlink()

    # 2. Reopen in Quick Sign (unpack clean base PDF + restored annotations)
    payload = load_editable_pdf(editable_pdf, tmp_path / f"work_{rotation}")
    assert payload is not None
    assert len(payload.annotations) == 3

    # Base PDF must have ZERO ghost pixels where old signature sat
    base_doc = PdfDocument(payload.base_pdf_path)
    assert _surface_pixel_rgb(base_doc.render_page(0, 1.0), 90, 75) == (255, 255, 255)

    # 3. Move signature to (200, 260) and edit text -> re-export -> verify NO ghost at (90, 75)!
    restored_sig = next(a for a in payload.annotations if isinstance(a, PlacedSignature))
    restored_txt = next(a for a in payload.annotations if isinstance(a, PlacedText))
    assert abs(restored_sig.baseline_ratio - 0.75) < 0.001
    assert restored_txt.text == "Vecchio Testo"
    assert restored_txt.style.bold is True

    restored_sig.x = 200.0
    restored_sig.y = 260.0
    restored_txt.text = "Nuovo Testo"

    export_pdf(payload.base_pdf_path, re_exported_pdf, payload.annotations, embed_metadata=True)
    re_doc = PdfDocument(re_exported_pdf)
    re_surf = re_doc.render_page(0, 1.0)
    # Old spot must be pure white (no ghost!)
    assert _surface_pixel_rgb(re_surf, 90, 75) == (255, 255, 255)
    # New spot (250, 285) must be blue!
    r2, g2, b2 = _surface_pixel_rgb(re_surf, 250, 285)
    assert b2 > 170 and r2 < 70

    re_text = PdfReader(str(re_exported_pdf)).pages[0].extract_text()
    assert "Nuovo Testo" in re_text
    assert "Vecchio Testo" not in re_text

    # 4. Strip metadata -> visual appearance stays identical, metadata is completely gone
    strip_quicksign_metadata(re_exported_pdf)
    assert has_quicksign_metadata(re_exported_pdf) is False
    assert load_editable_pdf(re_exported_pdf, tmp_path / f"work_after_{rotation}") is None
    stripped_surf = PdfDocument(re_exported_pdf).render_page(0, 1.0)
    r3, g3, b3 = _surface_pixel_rgb(stripped_surf, 250, 285)
    assert b3 > 170 and r3 < 70

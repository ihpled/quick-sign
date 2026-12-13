"""Tests for smart PDF page analysis: font detection, underline snapping, and vector rules."""

from pathlib import Path
import cairo

from quick_sign.font_resolver import FontResolver
from quick_sign.page_analyzer import analyze_page, find_signature_snap, find_snap_target


def _create_form_pdf(path: Path) -> None:
    surface = cairo.PDFSurface(str(path), 595, 842)
    cr = cairo.Context(surface)

    # Large title (24pt) with decorative divider line -> neither should be picked as fillable body/field
    cr.select_font_face("Arial", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    cr.set_font_size(24)
    cr.move_to(50, 70)
    cr.show_text("MODULO DI RICHIESTA")
    cr.set_line_width(1.2)
    cr.move_to(50, 82)
    cr.line_to(520, 82)
    cr.stroke()

    # Body text & underscore fields (11pt Times New Roman — resolves to Liberation Serif via FontResolver on Linux & Windows)
    cr.select_font_face("Times New Roman", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
    cr.set_font_size(11)
    cr.move_to(50, 140)
    cr.show_text("Il sottoscritto ___________________ nato a _______________")

    # Dotted field
    cr.move_to(50, 180)
    cr.show_text("Residente in: ............................")

    # Multi-segment date field
    cr.move_to(50, 220)
    cr.show_text("Data di nascita: ___ / ___ / _____")

    # Vector line for signature
    cr.move_to(50, 310)
    cr.show_text("Firma:")
    cr.set_line_width(0.8)
    cr.move_to(95, 312)
    cr.line_to(260, 312)
    cr.stroke()

    surface.show_page()
    surface.finish()


def _create_scanned_pdf(path: Path) -> None:
    surface = cairo.PDFSurface(str(path), 595, 842)
    cr = cairo.Context(surface)
    cr.set_source_rgb(0.95, 0.95, 0.95)
    cr.rectangle(40, 40, 500, 700)
    cr.fill()
    surface.show_page()
    surface.finish()


def test_detects_body_font_and_underscore_fields(tmp_path: Path) -> None:
    pdf_path = tmp_path / "form.pdf"
    _create_form_pdf(pdf_path)

    resolver = FontResolver(available_families=["Liberation Sans", "Liberation Serif"])
    layout = analyze_page(pdf_path, 0, resolver=resolver)

    assert layout.is_scanned is False
    assert layout.default_style.font_family == "Liberation Serif"
    assert abs(layout.default_style.font_size - 11.0) <= 0.6

    # We should have detected: 2 underscores + 1 dotted + 3 date segments + 1 vector line = 7 fields
    assert len(layout.fill_fields) >= 6

    # Find the field right after "Il sottoscritto"
    sottoscritto_fields = [f for f in layout.fill_fields if "sottoscritto" in f.label_text.lower()]
    assert len(sottoscritto_fields) == 1
    f = sottoscritto_fields[0]
    assert f.source == "text_rule"
    assert f.snap_x >= f.x0
    assert f.snap_baseline_y <= f.line_y  # Text sits above the underline!

    # Clicking near the start of that underline snaps right after "Il sottoscritto"
    snap = find_snap_target(layout, f.x0 + 18.0, f.line_y - 4.0, allow_snap=True)
    assert snap.snapped is True
    assert abs(snap.x - f.snap_x) < 1.0
    assert abs(snap.baseline_y - f.snap_baseline_y) < 1.0
    assert snap.style.font_family == "Liberation Serif"
    assert abs(snap.style.font_size - 11.0) <= 0.6

    # Holding Alt (allow_snap=False) keeps exact click coordinates
    free_snap = find_snap_target(layout, f.x0 + 18.0, f.line_y - 4.0, allow_snap=False)
    assert free_snap.snapped is False
    assert abs(free_snap.x - (f.x0 + 18.0)) < 0.01


def test_vector_line_and_signature_snap(tmp_path: Path) -> None:
    pdf_path = tmp_path / "form.pdf"
    _create_form_pdf(pdf_path)

    layout = analyze_page(pdf_path, 0)
    vector_fields = [f for f in layout.fill_fields if f.source == "vector_line"]
    assert len(vector_fields) == 1
    vf = vector_fields[0]
    assert "firma" in vf.label_text.lower()
    assert abs(vf.line_y - 312.0) <= 1.5
    assert vf.snap_baseline_y < vf.line_y

    # Dragging a signature near the Firma vector line snaps its bottom onto the line (default ratio 0.88)
    sx, sy, field = find_signature_snap(layout, x=120.0, y=262.0, width=120.0, height=52.0)
    assert field is not None
    assert abs((sy + 52.0 * 0.88) - vf.line_y) < 1.5

    # Custom baseline_ratio (e.g. 0.70 for a signature with long descenders below the line)
    sx2, sy2, field2 = find_signature_snap(
        layout, x=120.0, y=275.0, width=120.0, height=52.0, baseline_ratio=0.70
    )
    assert field2 is not None
    assert abs((sy2 + 52.0 * 0.70) - vf.line_y) < 1.5


def test_scanned_page_fallback(tmp_path: Path) -> None:
    pdf_path = tmp_path / "scan.pdf"
    _create_scanned_pdf(pdf_path)

    layout = analyze_page(pdf_path, 0)
    assert layout.is_scanned is True
    assert layout.default_style.font_size == 11.0


def test_table_cells_detection_and_snapping(tmp_path: Path) -> None:
    pdf_path = tmp_path / "table_form.pdf"
    surface = cairo.PDFSurface(str(pdf_path), 595, 842)
    cr = cairo.Context(surface)

    # Draw a 3-row x 3-col grid with header row + 2 empty data rows
    cols = [60, 200, 350, 520]
    rows = [120, 145, 170, 195]
    cr.set_source_rgb(0.0, 0.0, 0.0)
    cr.set_line_width(0.8)
    for y in rows:
        cr.move_to(cols[0], y)
        cr.line_to(cols[-1], y)
        cr.stroke()
    for x in cols:
        cr.move_to(x, rows[0])
        cr.line_to(x, rows[-1])
        cr.stroke()

    # Header labels in row 0
    cr.select_font_face("Liberation Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    cr.set_font_size(9.5)
    for idx, label in enumerate(("COGNOME", "NOME", "DOCUMENTO")):
        cr.move_to(cols[idx] + 6, rows[0] + 16)
        cr.show_text(label)

    # Invisible white unstroked rect that must NOT be detected as a table cell
    cr.set_source_rgb(1.0, 1.0, 1.0)
    cr.rectangle(60, 240, 180, 25)
    cr.fill()

    surface.show_page()
    surface.finish()

    resolver = FontResolver(available_families=["Liberation Sans"])
    layout = analyze_page(pdf_path, 0, resolver=resolver)

    cells = [f for f in layout.fill_fields if f.source == "table_cell"]
    # 2 data rows x 3 columns = 6 empty cells (header row has text, white rect ignored)
    assert len(cells) == 6

    # Clicking inside row 1, col 1 ("NOME" column) snaps cleanly to left padding & vertical center
    snap = find_snap_target(layout, 250.0, 158.0, allow_snap=True)
    assert snap.snapped is True
    assert snap.field is not None
    assert snap.field.source == "table_cell"
    assert snap.field.label_text == "NOME"
    assert abs(snap.x - (cols[1] + 5.0)) < 1.0
    # Baseline is vertically centered inside [145..170]
    assert 155.0 <= snap.baseline_y <= 166.0
    assert snap.style.font_family == "Liberation Sans"
    assert snap.style.bold is False


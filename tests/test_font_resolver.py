"""Tests for PDF font name parsing, metric aliasing, and color normalization."""

from quick_sign.font_resolver import FontResolver, normalize_pdf_color


def test_parse_pdf_font_name_variants() -> None:
    family, bold, italic = FontResolver.parse_pdf_font_name("ABCDEF+TimesNewRomanPS-BoldItalicMT")
    assert family == "Times New Roman"
    assert bold is True
    assert italic is True

    family2, bold2, italic2 = FontResolver.parse_pdf_font_name("KDJFHS+Calibri-Bold")
    assert family2 == "Calibri"
    assert bold2 is True
    assert italic2 is False

    family3, bold3, italic3 = FontResolver.parse_pdf_font_name("Helvetica")
    assert family3 == "Helvetica"
    assert bold3 is False
    assert italic3 is False


def test_metric_aliases_resolution() -> None:
    fake_system_fonts = ["Liberation Sans", "Liberation Serif", "Liberation Mono", "Carlito", "Cantarell"]
    resolver = FontResolver(available_families=fake_system_fonts)

    assert resolver.resolve("XYZABC+ArialMT") == ("Liberation Sans", False, False)
    assert resolver.resolve("XYZABC+TimesNewRomanPS-BoldMT") == ("Liberation Serif", True, False)
    assert resolver.resolve("XYZABC+Calibri-Italic") == ("Carlito", False, True)
    assert resolver.resolve("CourierNewPSMT") == ("Liberation Mono", False, False)
    assert resolver.resolve("Cantarell-Bold") == ("Cantarell", True, False)


def test_color_normalization() -> None:
    assert normalize_pdf_color(0.0) == (0.0, 0.0, 0.0)
    assert normalize_pdf_color((0.1, 0.2, 0.6)) == (0.1, 0.2, 0.6)
    # Pure white on dark header falls back to readable black
    assert normalize_pdf_color((1.0, 1.0, 1.0)) == (0.0, 0.0, 0.0)
    # CMYK cyan-ish -> RGB
    r, g, b = normalize_pdf_color((1.0, 0.0, 0.0, 0.5))
    assert r == 0.0 and g == 0.5 and b == 0.5

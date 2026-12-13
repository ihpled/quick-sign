"""Tests for GNU gettext i18n across it, en, de, fr, es."""

from pathlib import Path
import pytest

from quick_sign.i18n import _, default_date_format, ngettext, setup_i18n
from quick_sign.pdf_exporter import suggested_output_path


@pytest.mark.parametrize(
    ("lang", "expected_lib", "expected_save", "expected_suffix", "expected_date_fmt"),
    [
        ("en_US", "Signature Library", "Save Copy…", "doc_signed.pdf", "%m/%d/%Y"),
        ("it_IT", "Libreria firme", "Salva copia…", "doc_firmato.pdf", "%d/%m/%Y"),
        ("de_DE", "Unterschriften", "Kopie speichern…", "doc_signiert.pdf", "%d.%m.%Y"),
        ("fr_FR", "Bibliothèque de signatures", "Enregistrer une copie…", "doc_signe.pdf", "%d/%m/%Y"),
        ("es_ES", "Biblioteca de firmas", "Guardar copia…", "doc_firmado.pdf", "%d/%m/%Y"),
    ],
)
def test_all_five_locales(
    tmp_path: Path,
    lang: str,
    expected_lib: str,
    expected_save: str,
    expected_suffix: str,
    expected_date_fmt: str,
) -> None:
    setup_i18n(languages=[lang])
    try:
        assert _("Signature Library") == expected_lib
        assert _("Save Copy…") == expected_save
        assert default_date_format() == expected_date_fmt
        assert suggested_output_path(tmp_path / "doc.pdf").name == expected_suffix
        # Plural forms work cleanly without format errors
        p1 = ngettext("{count} fillable field", "{count} fillable fields", 1).format(count=1)
        p2 = ngettext("{count} fillable field", "{count} fillable fields", 3).format(count=3)
        assert "1" in p1 and "3" in p2 and p1 != p2
    finally:
        setup_i18n()

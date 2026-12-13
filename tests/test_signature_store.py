"""Tests for XDG SignatureStore."""

from pathlib import Path
from PIL import Image, ImageDraw

from quick_sign.signature_store import SignatureStore


def _make_sig_image(w: int = 200, h: int = 80) -> Image.Image:
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.line((15, 60, 185, 20), fill=(15, 40, 120, 255), width=4)
    return img


def test_store_crud_and_persistence(tmp_path: Path) -> None:
    store = SignatureStore(base_dir=tmp_path)
    assert store.list_items() == []
    assert store.get_default() is None

    first = store.add_image(_make_sig_image(240, 80), "Firma Estesa")
    assert first.is_default is True
    assert store.image_path(first).exists()
    assert abs(first.aspect_ratio - 3.0) < 0.01

    second = store.add_image(_make_sig_image(120, 60), "Sigla")
    assert second.is_default is False

    # Rename, update remembered width & custom baseline_ratio
    assert store.rename(second.id, "Sigla Rapida") is True
    store.update_last_width(first.id, 175.0)
    assert store.update_settings(first.id, name="Firma Estesa", baseline_ratio=0.72) is True
    assert store.set_default(second.id) is True

    # Reload from disk
    reloaded = SignatureStore(base_dir=tmp_path)
    items = reloaded.list_items()
    assert len(items) == 2
    assert reloaded.get_default().id == second.id
    assert reloaded.get(second.id).name == "Sigla Rapida"
    assert reloaded.get(first.id).last_width_pt == 175.0
    assert abs(reloaded.get(first.id).baseline_ratio - 0.72) < 0.001

    # Delete default -> remaining becomes default
    assert reloaded.remove(second.id) is True
    assert len(reloaded.list_items()) == 1
    assert reloaded.get_default().id == first.id
    assert not reloaded.image_path(second).exists()

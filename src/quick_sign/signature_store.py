"""XDG-compliant local signature library storage."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from PIL import Image

from .i18n import _
from .models import SignatureItem, new_id


def default_data_dir() -> Path:
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return base / "quick-sign"
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "quick-sign"


class SignatureStore:
    """Manages persistent PNG signatures and metadata in XDG data directory."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = Path(base_dir) if base_dir else default_data_dir()
        self.signatures_dir = self.base_dir / "signatures"
        self.index_path = self.base_dir / "index.json"
        self._items: list[SignatureItem] = []
        self._ensure_dirs()
        self.load()

    def _ensure_dirs(self) -> None:
        self.signatures_dir.mkdir(parents=True, exist_ok=True)

    def load(self) -> list[SignatureItem]:
        self._items = []
        if not self.index_path.exists():
            return self._items
        try:
            raw = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return self._items

        for entry in raw.get("signatures", []):
            filename = entry.get("filename", "")
            img_path = self.signatures_dir / filename
            if not filename or not img_path.exists():
                continue
            self._items.append(
                SignatureItem(
                    id=entry.get("id", new_id()),
                    name=entry.get("name", _("Signature")),
                    filename=filename,
                    width_px=int(entry.get("width_px", 400)),
                    height_px=int(entry.get("height_px", 150)),
                    is_default=bool(entry.get("is_default", False)),
                    last_width_pt=float(entry.get("last_width_pt", 140.0)),
                    baseline_ratio=max(0.40, min(1.15, float(entry.get("baseline_ratio", 0.88)))),
                )
            )
        return list(self._items)

    def save(self) -> None:
        self._ensure_dirs()
        payload = {
            "version": 1,
            "signatures": [
                {
                    "id": item.id,
                    "name": item.name,
                    "filename": item.filename,
                    "width_px": item.width_px,
                    "height_px": item.height_px,
                    "is_default": item.is_default,
                    "last_width_pt": round(item.last_width_pt, 2),
                    "baseline_ratio": round(item.baseline_ratio, 3),
                }
                for item in self._items
            ],
        }
        tmp = self.index_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.index_path)

    def list_items(self) -> list[SignatureItem]:
        return list(self._items)

    def get(self, sig_id: str) -> SignatureItem | None:
        for item in self._items:
            if item.id == sig_id:
                return item
        return None

    def get_default(self) -> SignatureItem | None:
        for item in self._items:
            if item.is_default:
                return item
        return self._items[0] if self._items else None

    def image_path(self, item: SignatureItem) -> Path:
        return self.signatures_dir / item.filename

    def add_image(
        self,
        image: Image.Image,
        name: str,
        set_default: bool = False,
        baseline_ratio: float = 0.88,
    ) -> SignatureItem:
        """Save a PIL Image (converted to RGBA PNG) into the signature library."""
        self._ensure_dirs()
        rgba = image.convert("RGBA")
        sig_id = new_id()
        filename = f"{sig_id}.png"
        dest = self.signatures_dir / filename
        rgba.save(dest, format="PNG", optimize=True)

        should_be_default = set_default or len(self._items) == 0
        if should_be_default:
            for existing in self._items:
                existing.is_default = False

        item = SignatureItem(
            id=sig_id,
            name=name.strip() or _("Signature"),
            filename=filename,
            width_px=rgba.width,
            height_px=rgba.height,
            is_default=should_be_default,
            last_width_pt=140.0,
            baseline_ratio=max(0.40, min(1.15, float(baseline_ratio))),
        )
        self._items.append(item)
        self.save()
        return item

    def rename(self, sig_id: str, new_name: str) -> bool:
        item = self.get(sig_id)
        if not item:
            return False
        cleaned = new_name.strip()
        if not cleaned:
            return False
        item.name = cleaned
        self.save()
        return True

    def set_default(self, sig_id: str) -> bool:
        target = self.get(sig_id)
        if not target:
            return False
        for item in self._items:
            item.is_default = item.id == sig_id
        self.save()
        return True

    def update_last_width(self, sig_id: str, width_pt: float) -> None:
        item = self.get(sig_id)
        if not item:
            return
        clamped = max(24.0, min(500.0, float(width_pt)))
        if abs(item.last_width_pt - clamped) >= 1.0:
            item.last_width_pt = clamped
            self.save()

    def update_settings(
        self,
        sig_id: str,
        name: str | None = None,
        baseline_ratio: float | None = None,
    ) -> bool:
        item = self.get(sig_id)
        if not item:
            return False
        if name is not None:
            cleaned = name.strip()
            if cleaned:
                item.name = cleaned
        if baseline_ratio is not None:
            item.baseline_ratio = round(max(0.40, min(1.15, float(baseline_ratio))), 3)
        self.save()
        return True

    def remove(self, sig_id: str) -> bool:
        item = self.get(sig_id)
        if not item:
            return False
        was_default = item.is_default
        self._items = [it for it in self._items if it.id != sig_id]
        img_path = self.signatures_dir / item.filename
        try:
            img_path.unlink(missing_ok=True)
        except OSError:
            pass
        if was_default and self._items:
            self._items[0].is_default = True
        self.save()
        return True

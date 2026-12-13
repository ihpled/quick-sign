"""Non-destructive WYSIWYG PDF exporter with optional reversible Quick Sign metadata."""

from __future__ import annotations

import base64
from collections import defaultdict
from dataclasses import dataclass
import io
import json
from pathlib import Path
from typing import Any

import cairo
from pypdf import PdfReader, PdfWriter, Transformation
from pypdf.generic import (
    ArrayObject,
    BooleanObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
)

from .i18n import _
from .models import Annotation, PlacedCheck, PlacedSignature, PlacedText, TextStyle
from .overlay_renderer import SurfaceCache, draw_annotation


QUICKSIGN_META_KEY = NameObject("/QuickSignData")
QUICKSIGN_XOBJ_NAME = NameObject("/QuickSignOverlay")
QUICKSIGN_LAYER_FLAG = NameObject("/QuickSignLayer")
QUICKSIGN_GUARD_FLAG = NameObject("/QuickSignGuard")
METADATA_VERSION = 1


@dataclass
class EditablePdfPayload:
    """Unpacked base PDF + restored editable annotations from a Quick Sign PDF."""

    base_pdf_path: Path
    annotations: list[Annotation]
    source_path: Path


def _overlay_transformation(
    cx0: float,
    cy0: float,
    cw: float,
    ch: float,
    rotation: int,
) -> Transformation:
    """Map visual overlay coords [0..vis_w, 0..vis_h] into raw unrotated page space."""
    rot = rotation % 360
    if rot == 90:
        return Transformation().rotate(90).translate(cx0 + cw, cy0)
    if rot == 180:
        return Transformation().rotate(180).translate(cx0 + cw, cy0 + ch)
    if rot == 270:
        return Transformation().rotate(-90).translate(cx0, cy0 + ch)
    return Transformation().translate(cx0, cy0)


def _render_overlay_pdf(
    vis_w: float,
    vis_h: float,
    annotations: list[Annotation],
    surface_cache: SurfaceCache,
) -> bytes:
    """Render all annotations for one page to an in-memory single-page PDF."""
    buf = io.BytesIO()
    surface = cairo.PDFSurface(buf, vis_w, vis_h)
    cr = cairo.Context(surface)
    for ann in annotations:
        draw_annotation(cr, ann, surface_cache=surface_cache)
    surface.show_page()
    surface.finish()
    return buf.getvalue()


def _attach_removable_overlay(
    writer: PdfWriter,
    page: Any,
    overlay_page: Any,
    vis_w: float,
    vis_h: float,
    transform: Transformation,
) -> None:
    """Attach Cairo overlay as a marked removable Form XObject + dedicated content stream."""
    # Clone overlay page resources into writer so fonts/images belong to this PDF
    overlay_resources = overlay_page.get("/Resources")
    cloned_resources = (
        overlay_resources.clone(writer) if overlay_resources is not None else DictionaryObject()
    )

    overlay_contents = overlay_page.get_contents()
    raw_stream_bytes = overlay_contents.get_data() if overlay_contents is not None else b""

    form_xobj = DecodedStreamObject()
    form_xobj.set_data(raw_stream_bytes)
    form_xobj[NameObject("/Type")] = NameObject("/XObject")
    form_xobj[NameObject("/Subtype")] = NameObject("/Form")
    form_xobj[NameObject("/FormType")] = NumberObject(1)
    form_xobj[NameObject("/BBox")] = ArrayObject(
        [FloatObject(0.0), FloatObject(0.0), FloatObject(vis_w), FloatObject(vis_h)]
    )
    form_xobj[NameObject("/Matrix")] = ArrayObject([FloatObject(v) for v in transform.ctm])
    form_xobj[NameObject("/Resources")] = cloned_resources
    form_ref = writer._add_object(form_xobj.flate_encode())

    # Register /QuickSignOverlay in page /Resources/XObject
    resources = page.get("/Resources")
    if resources is None:
        resources = DictionaryObject()
        page[NameObject("/Resources")] = resources
    else:
        resources = resources.get_object()

    xobjects = resources.get("/XObject")
    if xobjects is None:
        xobjects = DictionaryObject()
        resources[NameObject("/XObject")] = xobjects
    else:
        xobjects = xobjects.get_object()
    xobjects[QUICKSIGN_XOBJ_NAME] = form_ref

    # Guard original content stream with q ... Q and append our marked overlay stream
    guard_stream = DecodedStreamObject()
    guard_stream.set_data(b"q\n")
    guard_stream[QUICKSIGN_GUARD_FLAG] = BooleanObject(True)
    guard_ref = writer._add_object(guard_stream)

    layer_stream = DecodedStreamObject()
    layer_stream.set_data(b"\nQ\nq\n/QuickSignOverlay BMC\n/QuickSignOverlay Do\nEMC\nQ\n")
    layer_stream[QUICKSIGN_LAYER_FLAG] = BooleanObject(True)
    layer_ref = writer._add_object(layer_stream)

    existing_contents = page.get("/Contents")
    if existing_contents is None:
        new_contents = ArrayObject([guard_ref, layer_ref])
    else:
        resolved = existing_contents.get_object()
        if isinstance(resolved, ArrayObject):
            new_contents = ArrayObject([guard_ref, *list(resolved), layer_ref])
        else:
            new_contents = ArrayObject([guard_ref, existing_contents, layer_ref])
    page[NameObject("/Contents")] = new_contents


def _serialize_metadata(
    annotations: list[Annotation],
    overlay_pages: list[int],
) -> bytes:
    """Serialize annotations + deduplicated signature PNG bytes to JSON UTF-8."""
    embedded_images: dict[str, str] = {}
    path_to_key: dict[str, str] = {}
    serialized_anns: list[dict[str, Any]] = []

    for ann in annotations:
        if isinstance(ann, PlacedSignature):
            path_key = str(ann.image_path)
            img_key = path_to_key.get(path_key)
            if img_key is None and ann.image_path.exists():
                img_key = f"img_{len(embedded_images)}"
                path_to_key[path_key] = img_key
                embedded_images[img_key] = base64.b64encode(ann.image_path.read_bytes()).decode("ascii")
            serialized_anns.append(
                {
                    "type": "signature",
                    "id": ann.id,
                    "page_index": ann.page_index,
                    "signature_id": ann.signature_id,
                    "image_key": img_key or "",
                    "x": round(ann.x, 3),
                    "y": round(ann.y, 3),
                    "width": round(ann.width, 3),
                    "height": round(ann.height, 3),
                    "opacity": round(ann.opacity, 3),
                    "baseline_ratio": round(ann.baseline_ratio, 3),
                }
            )
        elif isinstance(ann, PlacedText):
            serialized_anns.append(
                {
                    "type": "text",
                    "id": ann.id,
                    "page_index": ann.page_index,
                    "text": ann.text,
                    "x": round(ann.x, 3),
                    "baseline_y": round(ann.baseline_y, 3),
                    "max_width": round(ann.max_width, 3) if ann.max_width is not None else None,
                    "style": {
                        "font_family": ann.style.font_family,
                        "font_size": round(ann.style.font_size, 2),
                        "bold": ann.style.bold,
                        "italic": ann.style.italic,
                        "color": [round(c, 4) for c in ann.style.color],
                    },
                }
            )
        elif isinstance(ann, PlacedCheck):
            serialized_anns.append(
                {
                    "type": "check",
                    "id": ann.id,
                    "page_index": ann.page_index,
                    "symbol": ann.symbol,
                    "cx": round(ann.cx, 3),
                    "cy": round(ann.cy, 3),
                    "size": round(ann.size, 2),
                    "color": [round(c, 4) for c in ann.color],
                }
            )

    payload = {
        "version": METADATA_VERSION,
        "overlay_pages": sorted(set(overlay_pages)),
        "annotations": serialized_anns,
        "embedded_images": embedded_images,
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _strip_page_overlay(page: Any) -> bool:
    """Remove Quick Sign marked overlay streams and XObject from one page. Returns True if found."""
    found = False
    contents = page.get("/Contents")
    if contents is not None:
        resolved = contents.get_object()
        if isinstance(resolved, ArrayObject):
            kept = []
            for item in resolved:
                obj = item.get_object()
                if isinstance(obj, DictionaryObject) and (
                    obj.get(QUICKSIGN_LAYER_FLAG) or obj.get(QUICKSIGN_GUARD_FLAG)
                ):
                    if obj.get(QUICKSIGN_LAYER_FLAG):
                        found = True
                    continue
                kept.append(item)
            if len(kept) != len(resolved):
                page[NameObject("/Contents")] = ArrayObject(kept)

    resources = page.get("/Resources")
    if resources is not None:
        res_obj = resources.get_object()
        xobjs = res_obj.get("/XObject")
        if xobjs is not None:
            xobjs_obj = xobjs.get_object()
            if QUICKSIGN_XOBJ_NAME in xobjs_obj:
                del xobjs_obj[QUICKSIGN_XOBJ_NAME]
                found = True
    return found


def has_quicksign_metadata(pdf_path: Path) -> bool:
    """Quickly check whether a PDF contains Quick Sign editable metadata."""
    try:
        reader = PdfReader(str(pdf_path))
        root = reader.trailer.get("/Root")
        if root is None:
            return False
        return QUICKSIGN_META_KEY in root.get_object()
    except Exception:
        return False


def load_editable_pdf(
    pdf_path: Path,
    work_dir: Path,
) -> EditablePdfPayload | None:
    """If pdf_path contains valid Quick Sign metadata, unpack a clean base PDF + annotations.

    Returns None if the PDF has no Quick Sign metadata or if an external PDF editor
    invalidated the overlay layers (safe fallback without ghost duplicates).
    """
    pdf_path = Path(pdf_path).resolve()
    try:
        reader = PdfReader(str(pdf_path))
        root = reader.trailer.get("/Root")
        if root is None:
            return None
        root_obj = root.get_object()
        if QUICKSIGN_META_KEY not in root_obj:
            return None
        meta_stream = root_obj[QUICKSIGN_META_KEY].get_object()
        meta = json.loads(meta_stream.get_data().decode("utf-8"))
    except Exception:
        return None

    if not isinstance(meta, dict) or meta.get("version") != METADATA_VERSION:
        return None

    overlay_pages = [int(p) for p in meta.get("overlay_pages", [])]
    work_dir.mkdir(parents=True, exist_ok=True)

    # Clone PDF and strip Quick Sign overlays + metadata to reconstruct the clean base PDF
    writer = PdfWriter(clone_from=str(pdf_path))
    for page_idx in overlay_pages:
        if not (0 <= page_idx < len(writer.pages)):
            return None
        stripped = _strip_page_overlay(writer.pages[page_idx])
        if not stripped:
            # External editor altered page streams; abort editable restore to avoid ghost duplicates
            return None

    if QUICKSIGN_META_KEY in writer._root_object:
        del writer._root_object[QUICKSIGN_META_KEY]

    base_pdf_path = work_dir / "base.pdf"
    with base_pdf_path.open("wb") as fh:
        writer.write(fh)

    # Extract embedded signature PNGs into work_dir
    extracted_images: dict[str, Path] = {}
    for img_key, b64_data in meta.get("embedded_images", {}).items():
        try:
            png_bytes = base64.b64decode(b64_data)
            img_path = work_dir / f"{img_key}.png"
            img_path.write_bytes(png_bytes)
            extracted_images[img_key] = img_path
        except Exception:
            continue

    annotations: list[Annotation] = []
    for entry in meta.get("annotations", []):
        kind = entry.get("type")
        if kind == "signature":
            img_path = extracted_images.get(entry.get("image_key", ""))
            if img_path is None or not img_path.exists():
                continue
            annotations.append(
                PlacedSignature(
                    id=str(entry.get("id", "")),
                    page_index=int(entry.get("page_index", 0)),
                    signature_id=str(entry.get("signature_id", "")),
                    image_path=img_path,
                    x=float(entry.get("x", 0.0)),
                    y=float(entry.get("y", 0.0)),
                    width=float(entry.get("width", 140.0)),
                    height=float(entry.get("height", 56.0)),
                    opacity=float(entry.get("opacity", 1.0)),
                    baseline_ratio=float(entry.get("baseline_ratio", 0.88)),
                )
            )
        elif kind == "text":
            st = entry.get("style", {})
            raw_col = st.get("color", [0.0, 0.0, 0.0])
            col = (
                (float(raw_col[0]), float(raw_col[1]), float(raw_col[2]))
                if isinstance(raw_col, list) and len(raw_col) == 3
                else (0.0, 0.0, 0.0)
            )
            annotations.append(
                PlacedText(
                    id=str(entry.get("id", "")),
                    page_index=int(entry.get("page_index", 0)),
                    text=str(entry.get("text", "")),
                    x=float(entry.get("x", 0.0)),
                    baseline_y=float(entry.get("baseline_y", 0.0)),
                    max_width=float(entry["max_width"]) if entry.get("max_width") is not None else None,
                    style=TextStyle(
                        font_family=str(st.get("font_family", "Sans")),
                        font_size=float(st.get("font_size", 11.0)),
                        bold=bool(st.get("bold", False)),
                        italic=bool(st.get("italic", False)),
                        color=col,
                    ),
                )
            )
        elif kind == "check":
            raw_col = entry.get("color", [0.05, 0.15, 0.45])
            col = (
                (float(raw_col[0]), float(raw_col[1]), float(raw_col[2]))
                if isinstance(raw_col, list) and len(raw_col) == 3
                else (0.05, 0.15, 0.45)
            )
            sym = "✗" if entry.get("symbol") == "✗" else "✓"
            annotations.append(
                PlacedCheck(
                    id=str(entry.get("id", "")),
                    page_index=int(entry.get("page_index", 0)),
                    symbol=sym,
                    cx=float(entry.get("cx", 0.0)),
                    cy=float(entry.get("cy", 0.0)),
                    size=float(entry.get("size", 13.0)),
                    color=col,
                )
            )

    return EditablePdfPayload(
        base_pdf_path=base_pdf_path,
        annotations=annotations,
        source_path=pdf_path,
    )


def strip_quicksign_metadata(source_path: Path, dest_path: Path | None = None) -> Path:
    """Remove Quick Sign editable metadata from a PDF while keeping its visual appearance identical."""
    source_path = Path(source_path).resolve()
    dest_path = Path(dest_path).resolve() if dest_path else source_path

    writer = PdfWriter(clone_from=str(source_path))
    if QUICKSIGN_META_KEY in writer._root_object:
        del writer._root_object[QUICKSIGN_META_KEY]

    # Also remove our private marker flags from stream dicts while preserving rendered content
    for page in writer.pages:
        contents = page.get("/Contents")
        if contents is not None:
            resolved = contents.get_object()
            if isinstance(resolved, ArrayObject):
                for item in resolved:
                    obj = item.get_object()
                    if isinstance(obj, DictionaryObject):
                        if QUICKSIGN_LAYER_FLAG in obj:
                            del obj[QUICKSIGN_LAYER_FLAG]
                        if QUICKSIGN_GUARD_FLAG in obj:
                            del obj[QUICKSIGN_GUARD_FLAG]

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_suffix(dest_path.suffix + ".tmp")
    with tmp_path.open("wb") as fh:
        writer.write(fh)
    tmp_path.replace(dest_path)
    return dest_path


def export_pdf(
    source_path: Path,
    dest_path: Path,
    annotations: list[Annotation],
    embed_metadata: bool = False,
) -> Path:
    """Merge annotations non-destructively onto source_path and write to dest_path.

    When embed_metadata=True and annotations are non-empty, overlays are attached as
    removable marked Form XObjects and editable JSON metadata is stored in /QuickSignData.
    Supports writing safely even when dest_path == source_path (writes via temp file).
    """
    source_path = Path(source_path).resolve()
    dest_path = Path(dest_path).resolve()

    by_page: dict[int, list[Annotation]] = defaultdict(list)
    for ann in annotations:
        by_page[ann.page_index].append(ann)

    writer = PdfWriter(clone_from=str(source_path))
    # Clear any stale metadata/layers if source_path happened to still carry them
    if QUICKSIGN_META_KEY in writer._root_object:
        del writer._root_object[QUICKSIGN_META_KEY]

    surface_cache = SurfaceCache()
    overlay_pages: list[int] = []

    for page_idx, page in enumerate(writer.pages):
        _strip_page_overlay(page)
        page_anns = by_page.get(page_idx)
        if page_anns:
            cropbox = page.cropbox
            cx0 = float(cropbox.left)
            cy0 = float(cropbox.bottom)
            cw = float(cropbox.width)
            ch = float(cropbox.height)
            rot = int(page.rotation or 0) % 360
            vis_w, vis_h = (ch, cw) if rot in (90, 270) else (cw, ch)

            overlay_bytes = _render_overlay_pdf(vis_w, vis_h, page_anns, surface_cache)
            overlay_reader = PdfReader(io.BytesIO(overlay_bytes))
            overlay_page = overlay_reader.pages[0]

            transform = _overlay_transformation(cx0, cy0, cw, ch, rot)
            if embed_metadata:
                _attach_removable_overlay(writer, page, overlay_page, vis_w, vis_h, transform)
                overlay_pages.append(page_idx)
            else:
                page.merge_transformed_page(overlay_page, transform, over=True)

    if embed_metadata and annotations:
        meta_stream = DecodedStreamObject()
        meta_stream.set_data(_serialize_metadata(annotations, overlay_pages))
        meta_ref = writer._add_object(meta_stream.flate_encode())
        writer._root_object[QUICKSIGN_META_KEY] = meta_ref

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_suffix(dest_path.suffix + ".tmp")
    with tmp_path.open("wb") as fh:
        writer.write(fh)
    tmp_path.replace(dest_path)
    return dest_path


def suggested_output_path(source_path: Path) -> Path:
    """Return '<stem>_<signed>.pdf' in the same folder as source_path."""
    source_path = Path(source_path)
    stem = source_path.stem
    suffix = _("signed")
    if stem.endswith(f"_{suffix}"):
        return source_path.with_name(f"{stem}.pdf")
    return source_path.with_name(f"{stem}_{suffix}.pdf")

"""Data models for Quick Sign."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Union
import uuid


def new_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass
class TextStyle:
    """Resolved typographic style for text insertion."""

    font_family: str = "Sans"
    font_size: float = 11.0  # PDF points
    bold: bool = False
    italic: bool = False
    color: tuple[float, float, float] = (0.0, 0.0, 0.0)  # RGB 0..1

    def clone(self) -> "TextStyle":
        return TextStyle(
            font_family=self.font_family,
            font_size=self.font_size,
            bold=self.bold,
            italic=self.italic,
            color=self.color,
        )


@dataclass
class SignatureItem:
    """An image signature stored in the user's local library."""

    id: str
    name: str
    filename: str
    width_px: int
    height_px: int
    is_default: bool = False
    last_width_pt: float = 140.0  # Remembered width in PDF points
    baseline_ratio: float = 0.88  # Fraction of height where writing baseline sits (1.0 = bottom edge)

    @property
    def aspect_ratio(self) -> float:
        if self.height_px <= 0:
            return 2.5
        return self.width_px / self.height_px


@dataclass
class PlacedSignature:
    """A signature placed on a specific PDF page (visual top-left PDF points)."""

    id: str = field(default_factory=new_id)
    page_index: int = 0
    signature_id: str = ""
    image_path: Path = field(default_factory=Path)
    x: float = 0.0
    y: float = 0.0
    width: float = 140.0
    height: float = 56.0
    opacity: float = 1.0
    baseline_ratio: float = 0.88

    def clone(self) -> "PlacedSignature":
        return PlacedSignature(
            id=self.id,
            page_index=self.page_index,
            signature_id=self.signature_id,
            image_path=self.image_path,
            x=self.x,
            y=self.y,
            width=self.width,
            height=self.height,
            opacity=self.opacity,
            baseline_ratio=self.baseline_ratio,
        )


@dataclass
class PlacedText:
    """A text annotation anchored at (x, baseline_y) in visual top-left PDF points."""

    id: str = field(default_factory=new_id)
    page_index: int = 0
    text: str = ""
    x: float = 0.0
    baseline_y: float = 0.0
    style: TextStyle = field(default_factory=TextStyle)
    max_width: float | None = None  # Optional hint from detected FillField

    def clone(self) -> "PlacedText":
        return PlacedText(
            id=self.id,
            page_index=self.page_index,
            text=self.text,
            x=self.x,
            baseline_y=self.baseline_y,
            style=self.style.clone(),
            max_width=self.max_width,
        )


@dataclass
class PlacedCheck:
    """A checkmark ('✓' or '✗') centered at (cx, cy) in visual top-left PDF points."""

    id: str = field(default_factory=new_id)
    page_index: int = 0
    symbol: Literal["✓", "✗"] = "✓"
    cx: float = 0.0
    cy: float = 0.0
    size: float = 13.0  # PDF points
    color: tuple[float, float, float] = (0.05, 0.15, 0.45)

    def clone(self) -> "PlacedCheck":
        return PlacedCheck(
            id=self.id,
            page_index=self.page_index,
            symbol=self.symbol,
            cx=self.cx,
            cy=self.cy,
            size=self.size,
            color=self.color,
        )


Annotation = Union[PlacedSignature, PlacedText, PlacedCheck]


@dataclass
class TextSpan:
    """Extracted text fragment from a PDF page in visual top-left PDF points."""

    text: str
    x0: float
    y0: float  # top
    x1: float
    y1: float  # bottom
    baseline_y: float
    font_name: str
    font_size: float
    bold: bool = False
    italic: bool = False
    color: tuple[float, float, float] = (0.0, 0.0, 0.0)


@dataclass
class FillField:
    """A detected underline, dotted line, horizontal rule, or empty table cell."""

    x0: float
    x1: float
    line_y: float  # Visual Y of the underline/rule (or bottom edge for a table cell)
    snap_x: float  # Suggested text start X (right after preceding label or cell left padding)
    snap_baseline_y: float  # Suggested text baseline Y (above underline or vertically centered in cell)
    source: Literal["text_rule", "vector_line", "table_cell"]
    style: TextStyle
    label_text: str = ""
    y0: float | None = None  # Top edge for table_cell
    y1: float | None = None  # Bottom edge for table_cell

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        if self.y0 is not None and self.y1 is not None:
            return max(0.0, self.y1 - self.y0)
        return 0.0


@dataclass
class PageLayout:
    """Analyzed layout metadata for a single PDF page."""

    page_index: int
    width: float
    height: float
    is_scanned: bool
    default_style: TextStyle
    spans: list[TextSpan] = field(default_factory=list)
    fill_fields: list[FillField] = field(default_factory=list)


@dataclass
class SnapResult:
    """Computed snap target for cursor feedback and placement."""

    x: float
    baseline_y: float
    style: TextStyle
    snapped: bool = False
    field: FillField | None = None
    guide_x0: float = 0.0
    guide_x1: float = 0.0
    guide_y: float = 0.0

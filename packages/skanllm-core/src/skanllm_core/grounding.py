"""Generic illustration grounding from layout JSON produced by OCR engines.

Native grounding engines return image blocks directly. Models such as Pleias-OCR
or OCRia/LiteParse only return Markdown plus structured JSON; this module
normalises illustration regions from those structures, crops them from the page
bitmap and builds ordinary ``Picture`` layout blocks for the shared exporter.

All coordinates are normalised to ``0..1`` relative to the page image, so
extractors can accept 0..1000 (Pleias), PDF points (LiteParse) or pixels
(PaddleOCR) without coupling exporters to a model format.
"""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image

from .ocr import LayoutBlock, _crop_bbox

DEFAULT_IMAGE_TYPES = ("image", "figure", "illustration", "picture")
PADDLE_IMAGE_LABELS = ("image", "chart", "header_image", "footer_image")


@dataclass(frozen=True)
class IllustrationRegion:
    """One illustration region in normalised page coordinates (x0, y0, x1, y1)."""

    bbox: tuple[float, float, float, float]
    label: str = "image"
    description: str = ""
    confidence: float | None = None
    source: str = ""

    def pixel_bbox(self, size: tuple[int, int]) -> list[float]:
        width, height = size
        return [
            self.bbox[0] * width,
            self.bbox[1] * height,
            self.bbox[2] * width,
            self.bbox[3] * height,
        ]


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def _normalise(bbox: tuple[float, float, float, float], *, scale: tuple[float, float]) -> tuple[float, float, float, float] | None:
    x0, y0, x1, y1 = bbox
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    sx, sy = scale
    if sx <= 0 or sy <= 0:
        return None
    result = (_clamp(x0 / sx), _clamp(y0 / sy), _clamp(x1 / sx), _clamp(y1 / sy))
    if result[2] <= result[0] or result[3] <= result[1]:
        return None
    return result


def _area(bbox: tuple[float, float, float, float]) -> float:
    return max(0.0, bbox[2] - bbox[0]) * max(0.0, bbox[3] - bbox[1])


def _raw_bbox(value) -> tuple[float, float, float, float] | None:
    if value is None:
        return None
    if not isinstance(value, (dict, list, tuple)):
        keys = ("x", "y", "width", "height")
        if all(hasattr(value, key) for key in keys):
            x, y, width, height = (float(getattr(value, key)) for key in keys)
            return x, y, x + width, y + height
        if all(hasattr(value, key) for key in ("x0", "y0", "x1", "y1")):
            return tuple(float(getattr(value, key)) for key in ("x0", "y0", "x1", "y1"))
        return None
    if isinstance(value, dict):
        if {"x", "y", "width", "height"} <= set(value):
            x, y, width, height = (float(value[key]) for key in ("x", "y", "width", "height"))
            return x, y, x + width, y + height
        if {"x0", "y0", "x1", "y1"} <= set(value):
            return tuple(float(value[key]) for key in ("x0", "y0", "x1", "y1"))
        return None
    if len(value) == 4:
        try:
            return tuple(float(item) for item in value)
        except (TypeError, ValueError):
            return None
    return None


def regions_from_pleias_json(
    payload: dict,
    *,
    include: tuple[str, ...] = DEFAULT_IMAGE_TYPES,
    min_area: float = 0.002,
) -> list[IllustrationRegion]:
    """Read Pleias elements (0..1000 bboxes) as illustration regions."""

    document = payload.get("json") if isinstance(payload, dict) and isinstance(payload.get("json"), dict) else payload
    elements = document.get("elements", []) if isinstance(document, dict) else []
    wanted = {str(item).lower() for item in include}
    regions: list[IllustrationRegion] = []
    for element in elements if isinstance(elements, list) else []:
        if not isinstance(element, dict):
            continue
        kind = str(element.get("type") or element.get("label") or "").strip().lower()
        if kind not in wanted:
            continue
        raw = _raw_bbox(element.get("bbox"))
        if raw is None:
            continue
        bbox = _normalise(raw, scale=(1000.0, 1000.0))
        if bbox is None or _area(bbox) < min_area:
            continue
        regions.append(
            IllustrationRegion(
                bbox=bbox,
                label=kind,
                description=str(element.get("text") or element.get("label") or "").strip(),
                source="pleias",
            )
        )
    return regions


def regions_from_liteparse(
    result,
    *,
    page_index: int = 0,
    include: tuple[str, ...] = ("figure", "image"),
    min_area: float = 0.002,
) -> list[IllustrationRegion]:
    """Read LiteParse ``figure`` blocks or extracted-image placements."""

    pages = list(getattr(result, "pages", None) or [])
    if not 0 <= page_index < len(pages):
        return []
    page = pages[page_index]
    page_width = float(getattr(page, "width", 0) or 0)
    page_height = float(getattr(page, "height", 0) or 0)
    if page_width <= 0 or page_height <= 0:
        return []
    wanted = {str(item).lower() for item in include}
    raw_regions: list[tuple[str, object, str, str]] = []
    for block in getattr(page, "blocks", None) or []:
        kind = str(getattr(block, "kind", "") or "").strip().lower()
        if kind in wanted and getattr(block, "bbox", None) is not None:
            raw_regions.append((kind, getattr(block, "bbox"), "", "liteparse"))
    if not raw_regions:
        page_number = int(getattr(page, "page_num", page_index + 1) or page_index + 1)
        for image in getattr(result, "images", None) or []:
            if int(getattr(image, "page", 0) or 0) != page_number:
                continue
            raw_regions.append(("image", getattr(image, "bbox", None), "", "liteparse"))
    regions: list[IllustrationRegion] = []
    for label, raw_value, description, source in raw_regions:
        raw = _raw_bbox(raw_value)
        if raw is None:
            continue
        bbox = _normalise(raw, scale=(page_width, page_height))
        if bbox is None or _area(bbox) < min_area:
            continue
        regions.append(
            IllustrationRegion(
                bbox=bbox,
                label=label,
                description=description,
                source=source,
            )
        )
    return regions


def regions_from_paddle_regions(
    regions: list[dict],
    page_size: tuple[int, int],
    *,
    include: tuple[str, ...] = PADDLE_IMAGE_LABELS,
    min_area: float = 0.002,
) -> list[IllustrationRegion]:
    """Read Paddle layout-region dicts with pixel bboxes."""

    width, height = page_size
    wanted = {str(item).lower() for item in include}
    found: list[IllustrationRegion] = []
    for region in regions if isinstance(regions, list) else []:
        if not isinstance(region, dict):
            continue
        kind = str(region.get("label") or region.get("type") or "").strip().lower()
        if kind not in wanted:
            continue
        raw = _raw_bbox(region.get("bbox"))
        if raw is None:
            continue
        bbox = _normalise(raw, scale=(float(width), float(height)))
        if bbox is None or _area(bbox) < min_area:
            continue
        found.append(IllustrationRegion(bbox=bbox, label=kind, source="paddle"))
    return found


def crop_illustrations(
    image: Image.Image,
    regions: list[IllustrationRegion],
    *,
    padding: int = 4,
    min_pixels: int = 12,
) -> list[LayoutBlock]:
    """Crop regions from ``image`` into ``Picture`` blocks ready for export."""

    blocks: list[LayoutBlock] = []
    for region in regions:
        x0, y0, x1, y1 = region.pixel_bbox(image.size)
        if x1 - x0 < min_pixels or y1 - y0 < min_pixels:
            continue
        bbox = [x0, y0, x1, y1]
        crop = _crop_bbox(image, bbox, padding=padding)
        if crop is None:
            continue
        polygon = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
        blocks.append(
            LayoutBlock(
                "Picture",
                bbox,
                polygon,
                "",
                len(blocks),
                skipped=True,
                crop=crop,
                description=region.description,
                width_percent=(x1 - x0) / image.width * 100,
                page_width=image.width,
                page_height=image.height,
            )
        )
    return blocks

"""Shared OCR result types and helpers used by the engine adapters."""

from __future__ import annotations

import io
import time
from dataclasses import dataclass, field
from typing import Callable

from markdown_it import MarkdownIt
from PIL import Image

# Re-exported so callers that still import them from skanllm_core.ocr keep working.
from .llm import model_alias, normalize_url
from .markdown import normalize_bullet_markers

SURYA_MODEL = "hf://datalab-to/surya-ocr-2.5-gguf:Q8_0"
LIGHTON_MODEL = "hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M"
CHANDRA_MODEL = "hf://prithivMLmods/chandra-ocr-2-IQ-GGUF:IQ4_NL"
GROUNDING_PROMPT = "grounding"

ProgressCallback = Callable[[int, int, float, float, float], None]

_MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table")


@dataclass
class OCRResult:
    blocks: list[list] | None = None
    markdown_pages: list[str] | None = None


@dataclass
class LayoutBlock:
    label: str
    bbox: list[float]
    polygon: list[list[float]]
    html: str
    reading_order: int
    skipped: bool = False
    error: bool = False
    crop: bytes | None = field(default=None, repr=False)
    description: str = ""
    width_percent: float | None = None
    page_width: int | None = None
    page_height: int | None = None


def _report(
    callback: ProgressCallback | None,
    processed: int,
    total: int,
    started: float,
) -> None:
    if not callback:
        return
    elapsed = max(time.monotonic() - started, 0.001)
    speed = processed / elapsed
    eta = max(total - processed, 0) / speed if speed else 0
    callback(processed, total, elapsed, speed, eta)


def _markdown_html(text: str) -> str:
    return _MARKDOWN.render(normalize_bullet_markers(text)).strip()


def _crop_bbox(image: Image.Image, bbox: list[float], padding: int = 4) -> bytes | None:
    left = max(0, int(bbox[0]) - padding)
    top = max(0, int(bbox[1]) - padding)
    right = min(image.width, int(bbox[2]) + padding)
    bottom = min(image.height, int(bbox[3]) + padding)
    if right <= left or bottom <= top:
        return None
    buffer = io.BytesIO()
    image.crop((left, top, right, bottom)).convert("RGB").save(buffer, format="PNG")
    return buffer.getvalue()

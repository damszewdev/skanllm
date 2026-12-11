from __future__ import annotations

import asyncio
import base64
import io
import json
import math
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from html import escape
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from markdown_it import MarkdownIt
from PIL import Image

from .markdown import normalize_bullet_markers

SURYA_MODEL = "hf://datalab-to/surya-ocr-2.5-gguf:Q8_0"
LIGHTON_MODEL = "hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M"
OCR_ENGINES = {"surya", "lighton", "chrome-lens", "ocria", "paddle"}
GROUNDING_PROMPT = "grounding"

ProgressCallback = Callable[[int, int, float, float, float], None]

_GROUNDING_MARKER = re.compile(
    r"!\[([A-Za-z_][\w-]*)(\+?)\]\s*\(\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*,"
    r"\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*\)[ \t]*"
)
_IMAGE_LABELS = {"image", "header_image", "footer_image"}
_DROPPED_LABELS = {"header", "footer", "page_number", "page_header", "page_footer"}
_MIN_IMAGE_AREA = 0.01
_PLACEHOLDER_IMAGE = re.compile(r"!\[([^\]]*)\]\(\s*image_[\w.-]*\s*\)", flags=re.IGNORECASE)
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


def model_alias(model: str) -> str:
    reference = model.removeprefix("hf://")
    return reference.split(":", 1)[0]


def normalize_url(url: str) -> str:
    url = url.rstrip("/")
    return url if url.endswith("/v1") else f"{url}/v1"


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


def recognize_surya(
    images: list[Image.Image],
    recognizer,
    chunk_size: int,
    progress: ProgressCallback | None,
    on_pages=None,
    should_stop=None,
) -> OCRResult:
    pages = []
    started = time.monotonic()
    for offset in range(0, len(images), chunk_size):
        if should_stop is not None:
            should_stop()
        chunk = images[offset : offset + chunk_size]
        results = list(recognizer(chunk, full_page=True))
        new_pages = [result.blocks for result in results]
        pages.extend(new_pages)
        if on_pages is not None:
            on_pages(len(pages), pages)
        _report(progress, min(offset + len(chunk), len(images)), len(images), started)
    return OCRResult(blocks=pages)


def _lighton_image(image: Image.Image) -> str:
    image = image.convert("RGB")
    scale = min(1.0, 2048 / max(image.size))
    if scale < 1.0:
        image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _markdown_html(text: str) -> str:
    return _MARKDOWN.render(normalize_bullet_markers(text)).strip()


def _pixel_bbox(image: Image.Image, x1: float, y1: float, x2: float, y2: float) -> list[float] | None:
    width, height = image.size
    left = max(0.0, min(float(width), x1 * width / 1000))
    top = max(0.0, min(float(height), y1 * height / 1000))
    right = max(0.0, min(float(width), x2 * width / 1000))
    bottom = max(0.0, min(float(height), y2 * height / 1000))
    if right < left:
        left, right = right, left
    if bottom < top:
        top, bottom = bottom, top
    if right - left < 2 or bottom - top < 2:
        return None
    return [left, top, right, bottom]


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


def _clean_image_placeholders(text: str) -> str:
    def replace(match: re.Match) -> str:
        alt = match.group(1).strip()
        return f"*[Obraz: {alt}]*" if alt and alt.lower() != "image" else "*[Obraz]*"

    return _PLACEHOLDER_IMAGE.sub(replace, text)


def _grounding_page(image: Image.Image, raw: str) -> tuple[list[LayoutBlock], str]:
    markers = list(_GROUNDING_MARKER.finditer(raw))
    if not markers:
        text = _clean_image_placeholders(raw.strip())
        if not text:
            return [], ""
        bbox = [0.0, 0.0, float(image.width), float(image.height)]
        polygon = [[bbox[0], bbox[1]], [bbox[2], bbox[1]], [bbox[2], bbox[3]], [bbox[0], bbox[3]]]
        block = LayoutBlock(
            "Text",
            bbox,
            polygon,
            _markdown_html(text),
            0,
            width_percent=100.0,
            page_width=image.width,
            page_height=image.height,
        )
        return [block], text

    blocks: list[LayoutBlock] = []
    markdown: list[str] = []
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(raw)
        label = marker.group(1).lower()
        continues = marker.group(2) == "+"
        text = raw[marker.end() : end].strip()
        bbox = _pixel_bbox(image, *(float(marker.group(number)) for number in range(3, 7)))
        if bbox is None:
            continue
        polygon = [[bbox[0], bbox[1]], [bbox[2], bbox[1]], [bbox[2], bbox[3]], [bbox[0], bbox[3]]]
        width_percent = (bbox[2] - bbox[0]) / image.width * 100
        if label in _DROPPED_LABELS:
            continue
        if label in _IMAGE_LABELS:
            if (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]) < image.width * image.height * _MIN_IMAGE_AREA:
                continue
            crop = _crop_bbox(image, bbox)
            if crop is None:
                continue
            blocks.append(
                LayoutBlock(
                    "Picture",
                    bbox,
                    polygon,
                    "",
                    len(blocks),
                    skipped=True,
                    crop=crop,
                    description=text,
                    width_percent=width_percent,
                    page_width=image.width,
                    page_height=image.height,
                )
            )
            markdown.append(f"*[Obraz: {text}]*" if text else "*[Obraz]*")
            continue
        if continues and blocks and blocks[-1].crop is None:
            blocks[-1].html = f"{blocks[-1].html}\n{_markdown_html(text)}".strip()
            markdown[-1] = f"{markdown[-1]} {text}".strip()
            continue
        if label == "formula":
            block_label = "Equation"
            html = _markdown_html(text)
        elif label == "code":
            block_label = "Code"
            html = f"<pre><code>{escape(text)}</code></pre>"
        elif label in {"table", "chart"}:
            block_label = label.title()
            html = _markdown_html(text) if "<table" not in text.lower() else text
        elif label in {"title", "section"}:
            block_label = "SectionHeader"
            html = _markdown_html(text)
        else:
            block_label = label.title()
            html = _markdown_html(text)
        if not html:
            continue
        blocks.append(
            LayoutBlock(
                block_label,
                bbox,
                polygon,
                html,
                len(blocks),
                width_percent=width_percent,
                page_width=image.width,
                page_height=image.height,
            )
        )
        markdown.append(text)
    return blocks, "\n\n".join(part for part in markdown if part).strip()


def recognize_lighton(
    images: list[Image.Image],
    model: str,
    ocr_url: str,
    progress: ProgressCallback | None,
    grounding: bool = False,
) -> OCRResult:
    endpoint = f"{normalize_url(ocr_url)}/chat/completions"
    headers = {"Content-Type": "application/json"}
    api_key = os.environ.get("SURYA_INFERENCE_API_KEY")
    if api_key and api_key != "EMPTY":
        headers["Authorization"] = f"Bearer {api_key}"
    pages = []
    blocks = [] if grounding else None
    started = time.monotonic()
    for index, image in enumerate(images, start=1):
        content = [
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{_lighton_image(image)}"},
            }
        ]
        if grounding:
            content.append({"type": "text", "text": GROUNDING_PROMPT})
        payload = {
            "model": model_alias(model),
            "messages": [{"role": "user", "content": content}],
            "max_tokens": 8192,
            "temperature": 0.2,
            "top_p": 1.0,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        request = Request(endpoint, data=json.dumps(payload).encode("utf-8"), headers=headers)
        try:
            with urlopen(request, timeout=300) as response:
                data = json.load(response)
            raw = str(data["choices"][0]["message"]["content"] or "").strip()
        except HTTPError as error:
            details = error.read().decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"LightOnOCR odpowiedział {error.code}: {details}") from error
        except (URLError, TimeoutError, KeyError, IndexError, TypeError, json.JSONDecodeError) as error:
            raise RuntimeError(f"LightOnOCR nie zwrócił tekstu: {error}") from error
        if grounding:
            page_blocks, page_markdown = _grounding_page(image, raw)
            blocks.append(page_blocks)
            pages.append(page_markdown)
        else:
            pages.append(normalize_bullet_markers(_clean_image_placeholders(raw)))
        _report(progress, index, len(images), started)
    return OCRResult(blocks=blocks, markdown_pages=pages)


def _chrome_lens_page(image: Image.Image, detailed: list[dict]) -> tuple[list[LayoutBlock], str]:
    """Turn Chrome Lens paragraphs into layout blocks with pixel geometry."""

    width, height = image.size
    paragraphs = []
    for item in detailed:
        text = str(item.get("text", "") or "").strip()
        geometry = item.get("geometry") or {}
        if not text:
            continue
        try:
            center_x = float(geometry.get("center_x", 0.5))
            center_y = float(geometry.get("center_y", 0.5))
            block_width = float(geometry.get("width", 0.0))
            block_height = float(geometry.get("height", 0.0))
            angle = float(geometry.get("angle_deg", 0.0) or 0.0)
        except (TypeError, ValueError):
            continue
        if block_width <= 0 or block_height <= 0:
            continue
        paragraphs.append((text, center_x, center_y, block_width, block_height, angle))
    if not paragraphs:
        return [], ""
    heights = sorted(item[4] for item in paragraphs)
    median_height = heights[len(heights) // 2]
    blocks: list[LayoutBlock] = []
    markdown: list[str] = []
    for order, (text, center_x, center_y, block_width, block_height, angle) in enumerate(paragraphs):
        half_width = block_width * width / 2
        half_height = block_height * height / 2
        cx, cy = center_x * width, center_y * height
        radians = math.radians(angle)
        dx_x, dx_y = math.cos(radians) * half_width, math.sin(radians) * half_width
        dy_x, dy_y = -math.sin(radians) * half_height, math.cos(radians) * half_height
        polygon = [
            [cx - dx_x - dy_x, cy - dx_y - dy_y],
            [cx + dx_x - dy_x, cy + dx_y - dy_y],
            [cx + dx_x + dy_x, cy + dx_y + dy_y],
            [cx - dx_x + dy_x, cy - dx_y + dy_y],
        ]
        left = max(0.0, min(point[0] for point in polygon))
        top = max(0.0, min(point[1] for point in polygon))
        right = max(0.0, min(float(width), max(point[0] for point in polygon)))
        bottom = max(0.0, min(float(height), max(point[1] for point in polygon)))
        if right - left < 2 or bottom - top < 2:
            continue
        heading = len(text) <= 180 and block_height > median_height * 1.35
        if heading:
            html = f"<h2>{escape(text)}</h2>"
            label = "SectionHeader"
        else:
            html = _markdown_html(text)
            label = "Text"
        if not html:
            continue
        blocks.append(
            LayoutBlock(
                label,
                [left, top, right, bottom],
                polygon,
                html,
                order,
                width_percent=(right - left) / width * 100,
                page_width=width,
                page_height=height,
            )
        )
        markdown.append(normalize_bullet_markers(text))
    return blocks, "\n\n".join(part for part in markdown if part).strip()


def recognize_chrome_lens(
    images: list[Image.Image],
    progress: ProgressCallback | None,
) -> OCRResult:
    try:
        from chrome_lens_py import LensAPI
    except ImportError as error:
        raise RuntimeError("Brak pakietu chrome-lens-py. Zainstaluj zależności aplikacji.") from error

    async def recognize() -> tuple[list[list[LayoutBlock]], list[str]]:
        pages: list[list[LayoutBlock]] = []
        markdown_pages: list[str] = []
        started = time.monotonic()
        async with LensAPI(max_concurrent=1, max_retries=2) as api:
            for index, image in enumerate(images, start=1):
                result = await api.process_image(image, output_format="detailed")
                blocks, markdown = _chrome_lens_page(image, result.get("detailed_blocks") or [])
                pages.append(blocks)
                markdown_pages.append(markdown)
                _report(progress, index, len(images), started)
        return pages, markdown_pages

    pages, markdown_pages = asyncio.run(recognize())
    return OCRResult(blocks=pages, markdown_pages=markdown_pages)

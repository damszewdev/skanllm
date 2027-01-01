"""LightOnOCR 3 adapter: local vision chat server with optional grounding."""

from __future__ import annotations

import base64
import io
import re
import time
from html import escape

from PIL import Image

from .. import server
from ..djvu import load_pages, page_count
from ..errors import LIGHTON_SERVER_DOWN, OCR_MODEL_MISSING, PipelineError
from ..export import ExportDocument
from ..image_ops import quantize_two_bit
from ..llm import chat_content, chat_endpoint, model_alias
from ..markdown import normalize_bullet_markers, text_pages_to_markdown
from ..missed import update_repair
from ..ocr import (
    GROUNDING_PROMPT,
    LIGHTON_MODEL,
    LayoutBlock,
    OCRResult,
    ProgressCallback,
    _crop_bbox,
    _markdown_html,
    _report,
)
from .base import EngineAdapter, FileContext, PageContext, PageResult, pdf_toc

_GROUNDING_MARKER = re.compile(
    r"!\[([A-Za-z_][\w-]*)(\+?)\]\s*\(\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*,"
    r"\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*\)[ \t]*"
)
_IMAGE_LABELS = {"image", "header_image", "footer_image"}
_DROPPED_LABELS = {"header", "footer", "page_number", "page_header", "page_footer"}
_MIN_IMAGE_AREA = 0.01
_PLACEHOLDER_IMAGE = re.compile(r"!\[([^\]]*)\]\(\s*image_[\w.-]*\s*\)", flags=re.IGNORECASE)


def _lighton_image(image: Image.Image) -> str:
    image = image.convert("RGB")
    scale = min(1.0, 2048 / max(image.size))
    if scale < 1.0:
        image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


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
    two_bit: bool = False,
) -> OCRResult:
    endpoint = chat_endpoint(ocr_url)
    pages = []
    blocks = [] if grounding else None
    started = time.monotonic()
    for index, image in enumerate(images, start=1):
        model_image = quantize_two_bit(image) if two_bit else image
        content = [
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{_lighton_image(model_image)}"},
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
        raw = chat_content(endpoint, payload, label="LightOnOCR", missing="tekstu")
        if grounding:
            page_blocks, page_markdown = _grounding_page(image, raw)
            blocks.append(page_blocks)
            pages.append(page_markdown)
        else:
            pages.append(normalize_bullet_markers(_clean_image_placeholders(raw)))
        _report(progress, index, len(images), started)
    return OCRResult(blocks=blocks, markdown_pages=pages)


class LightOnEngine(EngineAdapter):
    key = "lighton"
    label = "LightOnOCR 3 Q4_K_M"
    catalog_label = "LightOnOCR 3 Q4_K_M"
    default_model = LIGHTON_MODEL
    reference = LIGHTON_MODEL
    aliases = ("lighton", "lighton-3", LIGHTON_MODEL)
    needs_server = True
    supports_grounding = True
    supports_mtp = True
    uses_parallel = True
    page_parallel = True
    page_blocks_use_markdown = True
    uses_dpi = False
    repairs_missed = True

    def render_dpi(self, dpi: int) -> int:
        return 400

    def load_page(self, path, dpi, page):
        images = load_pages(path, dpi, page_range=[page])
        return images[0] if images else None

    def page_output(self, config) -> str:
        return "blocks" if config.grounding else "markdown"

    def recognize_page(self, ctx: PageContext) -> PageResult:
        ctx.check_cancel()
        grounding = ctx.config.grounding
        result = recognize_lighton(
            [ctx.image],
            self.model_for(ctx.config),
            ctx.config.ocr_url,
            None,
            grounding,
            **({"two_bit": True} if getattr(ctx.config, "two_bit_input", False) else {}),
        )
        blocks = result.blocks[0] if grounding and result.blocks else ([] if grounding else None)
        markdown = result.markdown_pages[0] if result.markdown_pages else ""
        return PageResult(blocks=blocks, markdown=markdown)

    def preflight(self, config) -> None:
        healthy, models = server._server_info(config.ocr_url)
        if not healthy:
            raise PipelineError(code=LIGHTON_SERVER_DOWN)
        model = self.model_for(config)
        if model_alias(model) not in models:
            raise PipelineError(code=OCR_MODEL_MISSING, params={"model": model_alias(model)})

    def recognize_file(self, ctx: FileContext) -> tuple[str, ExportDocument]:
        config = ctx.config
        path = ctx.path
        name = ctx.name
        dpi = ctx.render_dpi
        model = self.model_for(config)
        grounding = config.grounding
        parallel = max(1, config.parallel)
        if path.suffix.lower() == ".pdf":
            total_pages = page_count(path)
            if not total_pages:
                raise RuntimeError("Dokument nie zawiera stron.")
            ctx.file_pages(total_pages)
            pages = []
            grounded_pages = []
            processed = 0
            started = time.monotonic()
            chunk_size = max(1, min(parallel, 4))
            cover = None
            for offset in range(0, total_pages, chunk_size):
                ctx.check_cancel()
                images = load_pages(
                    path,
                    dpi,
                    page_range=list(range(offset, min(offset + chunk_size, total_pages))),
                )
                if not images:
                    continue
                if cover is None:
                    cover = images[0]
                result = recognize_lighton(images, model, config.ocr_url, None, grounding, **({"two_bit": True} if getattr(config, "two_bit_input", False) else {}))
                pages.extend(result.markdown_pages)
                if grounding and result.blocks:
                    grounded_pages.extend((None, blocks) for blocks in result.blocks)
                processed += len(images)
                elapsed = max(time.monotonic() - started, 0.001)
                speed = processed / elapsed
                eta = max(total_pages - processed, 0) / speed if speed else 0
                ctx.report(processed, total_pages, elapsed, speed, eta)
                del images
            if grounding:
                markdown = text_pages_to_markdown(name, pages)
                export_doc = ExportDocument(
                    name,
                    grounded_pages,
                    layout=False,
                    cover=cover,
                    pdf_toc=pdf_toc(path),
                )
            else:
                markdown = text_pages_to_markdown(name, pages)
                export_doc = ExportDocument(
                    name,
                    [],
                    markdown_pages=pages,
                    cover=cover,
                    pdf_toc=pdf_toc(path),
                )
            return markdown, export_doc

        images = load_pages(path, dpi)
        if not images:
            raise RuntimeError("Dokument nie zawiera stron.")
        ctx.file_pages(len(images))
        result = recognize_lighton(images, model, config.ocr_url, ctx.report, grounding, **({"two_bit": True} if getattr(config, "two_bit_input", False) else {}))
        markdown = text_pages_to_markdown(name, result.markdown_pages)
        if grounding:
            export_doc = ExportDocument(
                name,
                [(None, blocks) for blocks in result.blocks or []],
                layout=False,
                cover=images[0] if images else None,
                pdf_toc=pdf_toc(path),
                source=path,
                source_dpi=dpi,
            )
        else:
            export_doc = ExportDocument(
                name,
                [],
                markdown_pages=result.markdown_pages,
                cover=images[0] if images else None,
                pdf_toc=pdf_toc(path),
            )
        return markdown, export_doc

    def repair_missed_pages(self, ctx: FileContext, document: ExportDocument, pages: list[int]) -> int:
        images = load_pages(ctx.path, ctx.render_dpi, page_range=pages)
        if not images:
            return 0
        selected = pages[: len(images)]
        result = recognize_lighton(
            images,
            self.model_for(ctx.config),
            ctx.config.ocr_url,
            ctx.report,
            ctx.config.grounding,
            **({"two_bit": True} if getattr(ctx.config, "two_bit_input", False) else {}),
        )
        return update_repair(
            document,
            selected,
            blocks=result.blocks,
            markdown_pages=result.markdown_pages,
        )

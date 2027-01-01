"""Chandra OCR 2 adapter: local vision chat server with layout blocks."""

from __future__ import annotations

import base64
import io
import re
import time

from bs4 import BeautifulSoup
from PIL import Image

from .. import server
from ..djvu import DJVU_SUFFIXES, load_pages, page_count
from ..errors import CHANDRA_SERVER_DOWN, OCR_MODEL_MISSING, PipelineError
from ..export import ExportDocument
from ..image_ops import quantize_two_bit
from ..llm import chat_content, chat_endpoint, model_alias
from ..markdown import blocks_to_markdown, text_pages_to_markdown
from ..missed import update_repair
from ..ocr import (
    CHANDRA_MODEL,
    LayoutBlock,
    OCRResult,
    ProgressCallback,
    _crop_bbox,
    _markdown_html,
    _report,
)
from .base import EngineAdapter, FileContext, PageContext, PageResult, pdf_toc

OCR_LAYOUT_PROMPT = """
OCR this image to HTML, arranged as layout blocks.  Each layout block should be a div with the data-bbox attribute representing the bounding box of the block in x0 y0 x1 y1 format.  Bboxes are normalized 0-1000. The data-label attribute is the label for the block.

Use the following labels:
- Caption
- Footnote
- Equation-Block
- List-Group
- Page-Header
- Page-Footer
- Image
- Section-Header
- Table
- Text
- Complex-Block
- Code-Block
- Form
- Table-Of-Contents
- Figure
- Chemical-Block
- Diagram
- Bibliography
- Blank-Page

Only use these tags ['math', 'br', 'i', 'b', 'u', 'del', 'sup', 'sub', 'table', 'tr', 'td', 'p', 'th', 'div', 'pre', 'h1', 'h2', 'h3', 'h4', 'h5', 'ul', 'ol', 'li', 'input', 'a', 'span', 'img', 'hr', 'tbody', 'small', 'caption', 'strong', 'thead', 'big', 'code', 'chem'], and these attributes ['class', 'colspan', 'rowspan', 'display', 'checked', 'type', 'border', 'value', 'style', 'href', 'alt', 'align', 'data-bbox', 'data-label'].

Guidelines:
* Inline math: Surround math with <math>...</math> tags. Math expressions should be rendered in KaTeX-compatible LaTeX. Use display for block math.
* Tables: Use colspan and rowspan attributes to match table structure.
* Formatting: Maintain consistent formatting with the image, including spacing, indentation, subscripts/superscripts, and special characters.
* Images: Include a description of any images in the alt attribute of an <img> tag. Do not fill out the src property. Describe in detail inside the div tag. Also convert charts to high fidelity data, and convert diagrams to mermaid.
* Forms: Mark checkboxes and radio buttons properly.
* Text: join lines together properly into paragraphs using <p>...</p> tags.  Use <br> tags for line breaks within paragraphs, but only when absolutely necessary to maintain meaning.
* Chemistry: Use <chem>...</chem> tags for chemical formulas with reactive SMILES.
* Lists: Preserve indents and proper list markers.
* Use the simplest possible HTML structure that accurately represents the content of the block.
* Make sure the text is accurate and easy for a human to read and interpret.  Reading order should be correct and natural.
""".strip()

_DROPPED_LABELS = {"blank-page", "page-header", "page-footer"}
_IMAGE_LABELS = {"image", "figure", "diagram"}
_MIN_IMAGE_AREA = 0.01


def _scale_to_fit(image: Image.Image) -> Image.Image:
    """Match Chandra's page scaling before sending an image to the model."""

    image = image.convert("RGB")
    width, height = image.size
    if width <= 0 or height <= 0:
        return image
    max_pixels = 3072 * 2048
    min_pixels = 1792 * 28
    grid = 28
    original_ar = width / height
    current = width * height
    scale = 1.0
    if current > max_pixels:
        scale = (max_pixels / current) ** 0.5
    elif current < min_pixels:
        scale = (min_pixels / current) ** 0.5
    width_blocks = max(1, round(width * scale / grid))
    height_blocks = max(1, round(width_blocks * (height / width)))
    while width_blocks * height_blocks * grid * grid > max_pixels:
        if width_blocks == 1 and height_blocks == 1:
            break
        if width_blocks == 1:
            height_blocks -= 1
            continue
        if height_blocks == 1:
            width_blocks -= 1
            continue
        width_loss = abs(((width_blocks - 1) / height_blocks) - original_ar)
        height_loss = abs((width_blocks / (height_blocks - 1)) - original_ar)
        if width_loss < height_loss:
            width_blocks -= 1
        else:
            height_blocks -= 1
    target = (width_blocks * grid, height_blocks * grid)
    if target != (width, height):
        image = image.resize(target, Image.Resampling.LANCZOS)
    return image


def _chandra_image(image: Image.Image) -> str:
    buffer = io.BytesIO()
    _scale_to_fit(image).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _pixel_bbox(image: Image.Image, x1: float, y1: float, x2: float, y2: float) -> list[float]:
    width, height = image.size
    left = max(0.0, min(float(width), x1 * width / 1000))
    top = max(0.0, min(float(height), y1 * height / 1000))
    right = max(0.0, min(float(width), x2 * width / 1000))
    bottom = max(0.0, min(float(height), y2 * height / 1000))
    if right < left:
        left, right = right, left
    if bottom < top:
        top, bottom = bottom, top
    return [left, top, right, bottom]


def _parse_bbox(value) -> list[float] | None:
    numbers = re.findall(r"-?\d+(?:\.\d+)?", str(value or ""))
    if len(numbers) < 4:
        return None
    x1, y1, x2, y2 = (float(number) for number in numbers[:4])
    if x2 <= x1 or y2 <= y1:
        return None
    return [x1, y1, x2, y2]


def _clean_raw(raw: str) -> str:
    text = raw.strip()
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I).strip()
    fenced = re.match(r"^```(?:html|markdown)?\s*\n?(.*?)\n?```$", text, flags=re.S | re.I)
    if fenced:
        text = fenced.group(1).strip()
    return text


def _label_name(label: str) -> str:
    lowered = label.casefold()
    if lowered == "section-header":
        return "SectionHeader"
    if lowered == "equation-block":
        return "Equation"
    if lowered == "table":
        return "Table"
    if lowered == "code-block":
        return "Code"
    return "".join(part.title() for part in label.replace("_", "-").split("-") if part) or "Text"


def _chandra_page(image: Image.Image, raw: str, grounding: bool) -> tuple[list[LayoutBlock], str]:
    text = _clean_raw(raw)
    if not text:
        return [], ""
    soup = BeautifulSoup(text, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    root = soup.body or soup
    divs = list(root.find_all("div", recursive=False))
    if not divs:
        divs = soup.find_all("div", attrs={"data-label": True})
    full_bbox = [0.0, 0.0, float(image.width), float(image.height)]
    if not divs:
        html = str(root) if soup.find(True) is not None else _markdown_html(text)
        polygon = [[0.0, 0.0], [float(image.width), 0.0], [float(image.width), float(image.height)], [0.0, float(image.height)]]
        block = LayoutBlock(
            "Text",
            full_bbox,
            polygon,
            html,
            0,
            width_percent=100.0,
            page_width=image.width,
            page_height=image.height,
        )
        return [block], blocks_to_markdown([block])

    blocks: list[LayoutBlock] = []
    for div in divs:
        label = str(div.get("data-label") or "Text").strip()
        lowered = label.casefold()
        if lowered in _DROPPED_LABELS:
            continue
        parsed = _parse_bbox(div.get("data-bbox"))
        bbox = _pixel_bbox(image, *parsed) if parsed is not None else list(full_bbox)
        if bbox[2] - bbox[0] < 2 or bbox[3] - bbox[1] < 2:
            continue
        polygon = [[bbox[0], bbox[1]], [bbox[2], bbox[1]], [bbox[2], bbox[3]], [bbox[0], bbox[3]]]
        width_percent = (bbox[2] - bbox[0]) / image.width * 100
        if lowered in _IMAGE_LABELS:
            img = div.find("img")
            description = str((img.get("alt") if img else "") or div.get_text(" ", strip=True)).strip()
            area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
            if grounding and area < image.width * image.height * _MIN_IMAGE_AREA:
                continue
            crop = _crop_bbox(image, bbox) if grounding else None
            blocks.append(
                LayoutBlock(
                    "Picture",
                    bbox,
                    polygon,
                    "",
                    len(blocks),
                    skipped=True,
                    crop=crop,
                    description=description,
                    width_percent=width_percent,
                    page_width=image.width,
                    page_height=image.height,
                )
            )
            continue
        inner = div.decode_contents().strip()
        if not inner:
            continue
        if div.find(True) is None:
            inner = f"<p>{inner}</p>"
        blocks.append(
            LayoutBlock(
                _label_name(label),
                bbox,
                polygon,
                inner,
                len(blocks),
                width_percent=width_percent,
                page_width=image.width,
                page_height=image.height,
            )
        )
    if not blocks:
        return [], ""
    return blocks, blocks_to_markdown(blocks)


def recognize_chandra(
    images: list[Image.Image],
    model: str,
    ocr_url: str,
    progress: ProgressCallback | None,
    grounding: bool = False,
    two_bit: bool = False,
) -> OCRResult:
    endpoint = chat_endpoint(ocr_url)
    pages: list[str] = []
    blocks = [] if grounding else None
    started = time.monotonic()
    for index, image in enumerate(images, start=1):
        model_image = quantize_two_bit(image) if two_bit else image
        content = [
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{_chandra_image(model_image)}"},
            },
            {"type": "text", "text": OCR_LAYOUT_PROMPT},
        ]
        payload = {
            "model": model_alias(model),
            "messages": [{"role": "user", "content": content}],
            "max_tokens": 12384,
            "temperature": 0.0,
            "top_p": 0.1,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        raw = chat_content(endpoint, payload, label="Chandra OCR", missing="tekstu", timeout=600)
        page_blocks, page_markdown = _chandra_page(image, raw, grounding)
        if grounding:
            blocks.append(page_blocks)
        pages.append(page_markdown)
        _report(progress, index, len(images), started)
    return OCRResult(blocks=blocks, markdown_pages=pages)


class ChandraEngine(EngineAdapter):
    key = "chandra"
    label = "Chandra OCR 2 IQ4_NL"
    catalog_label = "Chandra OCR 2 IQ4_NL"
    settings_label = "Chandra OCR 2 IQ4_NL (Ramalama)"
    default_model = CHANDRA_MODEL
    reference = CHANDRA_MODEL
    aliases = ("chandra", "chandra-2", "chandra-ocr-2", CHANDRA_MODEL)
    needs_server = True
    supports_grounding = True
    supports_mtp = True
    uses_parallel = True
    page_parallel = True
    page_blocks_use_markdown = True
    uses_dpi = True
    repairs_missed = True

    def load_page(self, path, dpi, page):
        images = load_pages(path, dpi, page_range=[page])
        return images[0] if images else None

    def page_output(self, config) -> str:
        return "blocks" if config.grounding else "markdown"

    def recognize_page(self, ctx: PageContext) -> PageResult:
        ctx.check_cancel()
        grounding = ctx.config.grounding
        result = recognize_chandra(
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
            raise PipelineError(code=CHANDRA_SERVER_DOWN)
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
        if path.suffix.lower() in {".pdf", *DJVU_SUFFIXES}:
            total_pages = page_count(path)
            if not total_pages:
                raise RuntimeError("Dokument nie zawiera stron.")
            ctx.file_pages(total_pages)
            pages: list[str] = []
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
                result = recognize_chandra(images, model, config.ocr_url, None, grounding, **({"two_bit": True} if getattr(config, "two_bit_input", False) else {}))
                pages.extend(result.markdown_pages)
                if grounding and result.blocks:
                    grounded_pages.extend((None, blocks) for blocks in result.blocks)
                processed += len(images)
                elapsed = max(time.monotonic() - started, 0.001)
                speed = processed / elapsed
                eta = max(total_pages - processed, 0) / speed if speed else 0
                ctx.report(processed, total_pages, elapsed, speed, eta)
                del images
            markdown = text_pages_to_markdown(name, pages)
            if grounding:
                export_doc = ExportDocument(
                    name,
                    grounded_pages,
                    layout=False,
                    cover=cover,
                    pdf_toc=pdf_toc(path),
                    source=path,
                    source_dpi=dpi,
                )
            else:
                export_doc = ExportDocument(
                    name,
                    [],
                    markdown_pages=pages,
                    cover=cover,
                    pdf_toc=pdf_toc(path),
                    source=path,
                    source_dpi=dpi,
                )
            return markdown, export_doc

        images = load_pages(path, dpi)
        if not images:
            raise RuntimeError("Dokument nie zawiera stron.")
        ctx.file_pages(len(images))
        result = recognize_chandra(images, model, config.ocr_url, ctx.report, grounding, **({"two_bit": True} if getattr(config, "two_bit_input", False) else {}))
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
                source=path,
                source_dpi=dpi,
            )
        return markdown, export_doc

    def repair_missed_pages(self, ctx: FileContext, document: ExportDocument, pages: list[int]) -> int:
        images = load_pages(ctx.path, ctx.render_dpi, page_range=pages)
        if not images:
            return 0
        selected = pages[: len(images)]
        result = recognize_chandra(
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

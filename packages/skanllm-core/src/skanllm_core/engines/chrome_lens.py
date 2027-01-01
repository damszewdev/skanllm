"""Chrome Lens adapter: optional cloud recognition with detailed paragraph geometry."""

from __future__ import annotations

import asyncio
import math
import time
from html import escape

from PIL import Image

from ..djvu import load_pages, page_count
from ..export import ExportDocument
from ..image_ops import quantize_two_bit
from ..markdown import document_to_markdown, normalize_bullet_markers, text_pages_to_markdown
from ..missed import update_repair
from ..ocr import LayoutBlock, OCRResult, ProgressCallback, _markdown_html, _report
from .base import EngineAdapter, FileContext, pdf_toc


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
    two_bit: bool = False,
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
                model_image = quantize_two_bit(image) if two_bit else image
                result = await api.process_image(model_image, output_format="detailed")
                blocks, markdown = _chrome_lens_page(image, result.get("detailed_blocks") or [])
                pages.append(blocks)
                markdown_pages.append(markdown)
                _report(progress, index, len(images), started)
        return pages, markdown_pages

    pages, markdown_pages = asyncio.run(recognize())
    return OCRResult(blocks=pages, markdown_pages=markdown_pages)


class ChromeLensEngine(EngineAdapter):
    key = "chrome-lens"
    label = "Chrome Lens"
    catalog_label = "Chrome Lens"
    default_model = "chrome-lens"
    reference = "chrome-lens"
    aliases = ("chrome-lens",)
    needs_server = False
    cloud = True
    mode = "cloud"
    supports_grounding = False
    uses_parallel = False
    uses_dpi = False
    repairs_missed = True
    catalog = False
    manageable = False

    def label_for(self, model: str) -> str:
        return self.label

    def status(self, installed_models: dict | None = None) -> dict:
        try:
            __import__("chrome_lens_py")
        except ImportError:
            return {"installed": False, "size": "—"}
        return {"installed": True, "size": "—"}

    def install(self, progress=None) -> None:
        raise RuntimeError("Chrome Lens jest pakietem Pythona, a nie modelem do pobrania.")

    def remove(self) -> None:
        raise RuntimeError("Chrome Lens jest pakietem Pythona, a nie modelem do usunięcia.")

    def repair_missed_pages(self, ctx: FileContext, document: ExportDocument, pages: list[int]) -> int:
        images = load_pages(ctx.path, ctx.render_dpi, page_range=pages)
        if not images:
            return 0
        selected = pages[: len(images)]
        result = recognize_chrome_lens(images, ctx.report, **({"two_bit": True} if getattr(ctx.config, "two_bit_input", False) else {}))
        return update_repair(
            document,
            selected,
            blocks=result.blocks,
            markdown_pages=result.markdown_pages,
        )

    def doctor_line(self, installed_models: dict | None = None) -> str:
        if self.status()["installed"]:
            return "Chrome Lens: gotowy (obrazy trafiają do Google)"
        return "Chrome Lens: brak pakietu chrome-lens-py"

    def recognize_file(self, ctx: FileContext) -> tuple[str, ExportDocument]:
        config = ctx.config
        path = ctx.path
        name = ctx.name
        dpi = ctx.render_dpi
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
                result = recognize_chrome_lens(images, None, **({"two_bit": True} if getattr(config, "two_bit_input", False) else {}))
                pages.extend(result.markdown_pages)
                if result.blocks:
                    grounded_pages.extend((None, blocks) for blocks in result.blocks)
                processed += len(images)
                elapsed = max(time.monotonic() - started, 0.001)
                speed = processed / elapsed
                eta = max(total_pages - processed, 0) / speed if speed else 0
                ctx.report(processed, total_pages, elapsed, speed, eta)
                del images
            if grounded_pages:
                markdown = document_to_markdown(name, (blocks for _, blocks in grounded_pages))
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
        result = recognize_chrome_lens(images, ctx.report, **({"two_bit": True} if getattr(ctx.config, "two_bit_input", False) else {}))
        if result.blocks:
            markdown = document_to_markdown(name, result.blocks)
            export_doc = ExportDocument(
                name,
                [(None, page) for page in result.blocks],
                layout=False,
                cover=images[0] if images else None,
                pdf_toc=pdf_toc(path),
                source=path,
                source_dpi=dpi,
            )
        else:
            markdown = text_pages_to_markdown(name, result.markdown_pages)
            export_doc = ExportDocument(
                name,
                [],
                markdown_pages=result.markdown_pages,
                cover=images[0] if images else None,
                pdf_toc=pdf_toc(path),
            )
        return markdown, export_doc

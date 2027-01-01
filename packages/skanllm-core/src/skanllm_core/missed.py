"""Detection and snapshots of pages that OCR left without content.

A finished OCR run can contain pages whose blocks are empty even though the
source scan has content.  They stay in the HTML as empty ``ocr-page`` sections.
This module detects those pages, can export their bitmaps to the visible
``missed pages/`` folder and provides helpers used by engine retry adapters.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from PIL import Image, ImageStat

from .export import IMAGE_LABELS, ExportDocument, page_bitmap, safe_stem
from .paths import missed_root

MISSED_OCR_LOOPS = 3
MISSED_IMAGE_SIZE = (1600, 1600)
MISSED_IMAGE_QUALITY = 85


def _block_has_error(block) -> bool:
    if getattr(block, "skipped", False):
        return False
    if getattr(block, "error", False):
        return True
    html = str(getattr(block, "html", "") or "")
    return 'class="ocr-error"' in html or "Błąd rozpoznawania tego bloku." in html


def page_has_error(blocks: list) -> bool:
    """Whether any OCR block on the page was marked as failed/capped."""

    return any(_block_has_error(block) for block in blocks or [])


def page_has_content(blocks: list) -> bool:
    """Whether a block list renders any visible text or image."""

    for block in blocks or []:
        label = str(getattr(block, "label", "") or "").lower().rstrip("+")
        if label in IMAGE_LABELS:
            if getattr(block, "crop", None) or getattr(block, "image_src", ""):
                return True
            if str(getattr(block, "html", "") or "").strip():
                return True
            continue
        if getattr(block, "skipped", False) or getattr(block, "error", False):
            continue
        if str(getattr(block, "html", "") or "").strip() or str(getattr(block, "text", "") or "").strip():
            return True
    return False


def missed_page_numbers(document: ExportDocument) -> list[int]:
    """Zero-based numbers of pages without content or with failed OCR blocks."""

    pages = getattr(document, "pages", None) or []
    if pages:
        return [
            number
            for number, (_image, blocks) in enumerate(pages)
            if page_has_error(blocks) or not page_has_content(blocks)
        ]
    markdown_pages = getattr(document, "markdown_pages", None)
    if markdown_pages is not None:
        return [number for number, page in enumerate(markdown_pages) if not str(page or "").strip()]
    return []


def page_looks_blank(image: Image.Image) -> bool:
    thumb = image.convert("L")
    thumb.thumbnail((64, 64))
    return ImageStat.Stat(thumb).stddev[0] < 6


def retryable_missed_pages(document: ExportDocument) -> list[int]:
    """Missed pages whose scan has content, so another OCR pass is worthwhile."""

    result = []
    for number in missed_page_numbers(document):
        image = page_bitmap(document, number)
        if image is not None and not page_looks_blank(image):
            result.append(number)
    return result


def update_repair(
    document: ExportDocument,
    pages: list[int],
    *,
    blocks: list[list] | None = None,
    markdown_pages: list[str] | None = None,
) -> int:
    """Apply freshly recognized pages to a document and return how many recovered."""

    before = set(missed_page_numbers(document))
    if markdown_pages is not None and getattr(document, "markdown_pages", None) is not None:
        for position, page_number in enumerate(pages):
            if position >= len(markdown_pages):
                break
            if not 0 <= page_number < len(document.markdown_pages):
                continue
            text = str(markdown_pages[position] or "").strip()
            if text:
                document.markdown_pages[page_number] = text
    if blocks is not None and getattr(document, "pages", None):
        for position, page_number in enumerate(pages):
            if position >= len(blocks):
                break
            if not 0 <= page_number < len(document.pages):
                continue
            new_blocks = blocks[position]
            if new_blocks:
                image, _old = document.pages[page_number]
                document.pages[page_number] = (image, new_blocks)
    after = set(missed_page_numbers(document))
    return len(before - after)


def write_missed_pages(
    output_dir: Path | str,
    documents: list[ExportDocument],
    *,
    preserve_existing: bool = False,
) -> list[Path]:
    """Write JPEG previews of every missed page into ``missed pages/``.

    The folder is recreated on every run so stale images from an earlier run
    never linger. With ``preserve_existing`` (used while some completed
    documents are still lazy), old previews are kept and only new ones are
    added.
    """

    root = missed_root(output_dir)
    if not preserve_existing:
        shutil.rmtree(root, ignore_errors=True)
    written: list[Path] = []
    used: set[str] = set()
    for document in documents:
        missed = missed_page_numbers(document)
        if not missed:
            continue
        base = safe_stem(Path(document.name).stem) or "dokument"
        stem = base
        serial = 2
        while stem.casefold() in used:
            stem = f"{base}-{serial}"
            serial += 1
        used.add(stem.casefold())
        for page_number in missed:
            image = page_bitmap(document, page_number)
            if image is None:
                continue
            if not root.exists():
                root.mkdir(parents=True, exist_ok=True)
            target = root / f"{stem}-page-{page_number + 1:04d}.jpg"
            preview = image.convert("RGB")
            preview.thumbnail(MISSED_IMAGE_SIZE, Image.Resampling.LANCZOS)
            preview.save(target, format="JPEG", quality=MISSED_IMAGE_QUALITY, optimize=True)
            written.append(target)
    if preserve_existing and root.exists():
        return sorted(root.glob("*.jpg"))
    if not written:
        shutil.rmtree(root, ignore_errors=True)
    return written

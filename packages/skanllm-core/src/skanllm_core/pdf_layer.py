"""Searchable PDF export: graft raw per-page OCR text onto the original scans."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Callable, Sequence

from PIL import Image, ImageSequence

from .djvu import DJVU_SUFFIXES, djvu_to_pdf, page_count
from .errors import PDF_LAYER_SOURCE_MISSING, PDF_LAYER_UNAVAILABLE, PipelineError

PDF_LAYER_DPI = 200


def _document_source(document) -> Path:
    source = getattr(document, "source", None)
    if source is None:
        raise PipelineError(code=PDF_LAYER_SOURCE_MISSING, params={"name": document.name})
    path = Path(source)
    if not path.is_file():
        raise PipelineError(code=PDF_LAYER_SOURCE_MISSING, params={"name": document.name})
    return path


def _document_pages(document, source: Path) -> int:
    suffix = source.suffix.lower()
    if suffix == ".pdf" or suffix in DJVU_SUFFIXES:
        try:
            return max(1, int(page_count(source)))
        except Exception:
            return 1
    if suffix in {".tif", ".tiff"}:
        try:
            with Image.open(source) as image:
                return max(1, int(getattr(image, "n_frames", 1)))
        except OSError:
            return 1
    return 1


def _document_texts(document, pages: int) -> list[str]:
    texts = getattr(document, "raw_text_pages", None)
    if texts is None:
        from .export import document_raw_text_pages

        texts = document_raw_text_pages(document)
    texts = [str(text or "") for text in texts]
    if len(texts) == pages:
        return texts
    if len(texts) == 1 and pages > 1:
        split = texts[0].split("\f")
        if len(split) == pages:
            return split
    return (texts + [""] * pages)[:pages]


def _image_to_pdf(source: Path, target: Path, dpi: int) -> Path:
    with Image.open(source) as image:
        frames = ImageSequence.Iterator(image) if image.format == "TIFF" else [image]
        first, *rest = [frame.convert("RGB") for frame in frames]
        first.save(target, "PDF", resolution=dpi, save_all=bool(rest), append_images=rest)
    return target


def _source_pdf(source: Path, directory: Path, dpi: int, index: int) -> Path:
    suffix = source.suffix.lower()
    if suffix == ".pdf":
        return source
    target = directory / f"source-{index:04d}.pdf"
    if suffix in DJVU_SUFFIXES:
        return djvu_to_pdf(source, target)
    return _image_to_pdf(source, target, dpi)


def _merge_pdfs(entries, directory: Path, dpi: int) -> Path:
    from pypdf import PdfWriter

    writer = PdfWriter()
    try:
        for index, (_document, source, _pages, _texts) in enumerate(entries):
            pdf_path = _source_pdf(source, directory, dpi, index)
            writer.append(str(pdf_path))
        target = directory / "merged.pdf"
        with target.open("wb") as handle:
            writer.write(handle)
        return target
    finally:
        writer.close()


def build_pdf_layer(
    documents: Sequence,
    target: Path,
    *,
    dpi: int = PDF_LAYER_DPI,
    progress: Callable[[dict], None] | None = None,
    force: bool = True,
    fill: bool = False,
):
    """Write one searchable PDF; multiple documents are merged in order."""

    documents = list(documents)
    if not documents:
        raise ValueError("Brak dokumentów do eksportu PDF.")
    try:
        from ocrgraft import graft
    except (ImportError, OSError) as error:
        raise PipelineError(code=PDF_LAYER_UNAVAILABLE) from error

    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    entries = []
    for document in documents:
        source = _document_source(document)
        pages = _document_pages(document, source)
        texts = _document_texts(document, pages)
        entries.append((document, source, pages, texts))
    label = target.stem
    total_pages = sum(entry[2] for entry in entries)

    def on_page(report) -> None:
        if progress is None:
            return
        index = int(getattr(report, "index", 0) or 0)
        progress({"type": "pdf-progress", "name": label, "current": index + 1, "total": total_pages})
        error = getattr(report, "error", "")
        if error:
            progress({"type": "flow-warning", "message": f"PDF {label}: strona {index + 1}: {error}"})

    with tempfile.TemporaryDirectory(prefix="skanllm-pdf-layer-") as directory:
        temporary = Path(directory)
        if len(entries) == 1:
            _document, source, _pages, texts = entries[0]
            source_pdf = _source_pdf(source, temporary, dpi, 0) if source.suffix.lower() in DJVU_SUFFIXES else source
            page_texts = texts
        else:
            source_pdf = _merge_pdfs(entries, temporary, dpi)
            page_texts = [text for _document, _source, _pages, texts in entries for text in texts]
        graft(
            source_pdf,
            target,
            page_texts,
            dpi=dpi,
            force=force,
            fill=fill,
            on_page=on_page,
        )
        return target

"""Shared OCR pipeline: uploads, OCR, DocLang/HTML import, local server lifecycle."""

from __future__ import annotations

import ctypes
import gc
import io
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import urlopen

from PIL import Image, ImageStat

from .export import EXPORT_FORMATS, IMAGE_LABELS, DocumentMetadata, ExportDocument, export_document, export_documents, import_html_document, safe_stem
from .flow import (
    DEFAULT_EDITOR_MODEL,
    MAX_LLM_PAGES,
    FlowEditor,
    document_markdown,
    editor_model,
    fix_document_flow,
    fix_documents_flow,
)
from .i18n import available_languages, load_catalog, system_language
from .markdown import combine_markdown, document_to_markdown, text_pages_to_markdown
from .djvu import DJVU_SUFFIXES, load_pages, page_count
from .ocr import (
    LIGHTON_MODEL,
    OCR_ENGINES,
    SURYA_MODEL,
    model_alias,
    normalize_url,
    recognize_chrome_lens,
    recognize_lighton,
    recognize_surya,
)
from .session import raw_html

OCR_LOCK = threading.Lock()
LARGE_DOCUMENT_PAGES = 40
PAGE_BATCH = 16
AUTO_BATCH_FILES = 50
PAGE_IMAGE_SIZE = (1400, 1400)
PAGE_IMAGE_QUALITY = 80
DOWNLOAD_DIR = TemporaryDirectory(prefix="skanllm-downloads-")
DOWNLOAD_ROOT = Path(DOWNLOAD_DIR.name)


class PipelineError(RuntimeError):
    """Raised when an OCR or import task cannot be completed."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class OcrUnavailable(PipelineError):
    """The OCR server stopped answering, so empty pages must not be saved."""


def _page_looks_blank(image) -> bool:
    thumb = image.convert("L")
    thumb.thumbnail((64, 64))
    return ImageStat.Stat(thumb).stddev[0] < 6


def _guard_pages(
    images,
    pages,
    start: int,
    offset: int = 0,
    streak: int = 0,
    on_streak=None,
) -> tuple[int, int]:
    """Stop on empty pages only when the server is actually down.

    Newspapers can have several text-less pages in a row; those stay empty.
    A dead server answers every request empty, which the health probe detects.
    """

    for index in range(max(0, start), min(len(pages), len(images))):
        if pages[index] or _page_looks_blank(images[index]):
            streak = 0
            continue
        streak += 1
        if streak < 3:
            continue
        number = offset + index + 1
        if on_streak is None:
            raise OcrUnavailable(
                f"Serwer OCR nie zwrócił treści {streak} kolejnych stron (do strony {number}). "
                "Zapis zatrzymany — sprawdź serwer i wznów sesję."
            )
        if on_streak():
            raise OcrUnavailable(
                f"Serwer OCR został zrestartowany po {streak} pustych stronach (do strony {number})."
            )
        streak = 0
    return len(pages), streak


class PipelineCancelled(PipelineError):
    """Raised when the user closes the app during OCR."""


class PipelinePaused(PipelineError):
    """Raised after the current batch when the user pauses the queue."""


def _safe_relative_path(filename: str) -> Path:
    if "\x00" in filename:
        raise PipelineError("Nazwa pliku zawiera niedozwolony znak.")
    path = PurePosixPath(filename.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise PipelineError(f"Nieprawidłowa nazwa pliku: {filename}")
    return Path(*path.parts)


def _prepare_inputs(uploads: list[tuple[str, bytes | Path]], root: Path) -> tuple[list[Path], list[str]]:
    """Resolve uploads to readable paths, copying only in-memory data.

    Desktop inputs arrive as paths on the user's disk, so they are read in place
    instead of being copied into /tmp (which may be a small tmpfs or quota).
    """

    from surya.input.load import SUPPORTED_FILE_EXTENSIONS

    supported = set(SUPPORTED_FILE_EXTENSIONS) | DJVU_SUFFIXES
    paths: list[Path] = []
    names: list[str] = []
    used = set()
    for filename, data in uploads:
        relative = _safe_relative_path(filename)
        if relative.suffix.lower() not in supported:
            raise PipelineError(f"Nieobsługiwany typ pliku: {filename}")
        source = Path(data) if isinstance(data, (str, Path)) else None
        if source is not None:
            if not source.is_file() or not source.stat().st_size:
                raise PipelineError(f"Plik jest pusty: {filename}")
        elif not data:
            raise PipelineError(f"Plik jest pusty: {filename}")
        candidate = relative
        serial = 2
        while candidate in used:
            candidate = relative.with_name(f"{relative.stem}-{serial}{relative.suffix}")
            serial += 1
        used.add(candidate)
        if source is not None:
            paths.append(source)
        else:
            target = root / candidate
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            paths.append(target)
        names.append(candidate.as_posix())
    return paths, names


def _batch_stems(
    documents: list[dict],
    output_format: str,
    output_dir: Path | None,
) -> list[str]:
    extension = ".md" if output_format == "markdown" else ".dclg" if output_format == "doclang" else f".{output_format}"
    used = set()
    stems = []
    for document in documents:
        base = safe_stem(document["name"])
        stem = base
        serial = 2
        while stem.casefold() in used or (
            output_dir is not None
            and (
                (output_dir / f"{stem}{extension}").exists()
                or (output_format != "markdown" and (output_dir / f"{stem}.html").exists())
            )
        ):
            stem = f"{base}-{serial}"
            serial += 1
        used.add(stem.casefold())
        stems.append(stem)
    return stems


PAGES_DIR = ".skanllm-pages"
CLEAN_DIR = "clean OCR"
REDACTION_DIR = "redaction"
EXPORT_DIR = "export"


def _drop_page_cache(document) -> None:
    """The page JPEG cache only exists for one export; originals are the source of truth."""

    paths = getattr(document, "page_images", None) or []
    if not paths:
        return
    parent = Path(paths[0]).parent
    if parent.name and parent.name != PAGES_DIR:
        shutil.rmtree(parent, ignore_errors=True)
    document.page_images = None


def _publish_clean_html(output_dir: Path | None, name: str, source: Path | str | None) -> Path | None:
    """Keep the raw OCR HTML in a visible folder, before any fixes run."""

    if output_dir is None or source is None:
        return None
    source = Path(source)
    if not source.is_file():
        return None
    target = Path(output_dir) / CLEAN_DIR / f"{safe_stem(name)}.html"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    except OSError:
        return None
    return target


def export_bundle(
    documents: list[ExportDocument],
    output_dir: Path,
    output_format: str,
    name: str,
    *,
    chunk_pages: int = 50,
    webp_images: bool = False,
    include_images: bool = True,
    keep_ocr_formats: bool = True,
    metadata: DocumentMetadata | None = None,
    toc: bool = True,
) -> Path:
    """Write the final format to ``export/`` and edited OCR to ``redaction/``."""

    output_dir = Path(output_dir)
    export_dir = output_dir / EXPORT_DIR
    redaction_dir = output_dir / REDACTION_DIR
    export_dir.mkdir(parents=True, exist_ok=True)
    stem = safe_stem(name)
    if output_format == "markdown":
        target = export_dir / f"{stem}.md"
        target.write_text(
            combine_markdown(document_markdown(document) for document in documents),
            encoding="utf-8",
        )
    else:
        target = export_documents(
            documents,
            export_dir,
            output_format,
            stem,
            chunk_pages=chunk_pages,
            webp_images=webp_images,
            include_images=include_images,
            keep_ocr_formats=False,
            metadata=metadata,
            toc=toc,
        )
        if output_format == "html":
            (export_dir / f"{stem}.dclg").unlink(missing_ok=True)
    redaction_dir.mkdir(parents=True, exist_ok=True)
    export_documents(
        documents,
        redaction_dir,
        "html",
        stem,
        chunk_pages=chunk_pages,
        webp_images=webp_images,
        include_images=include_images,
        keep_ocr_formats=False,
        metadata=metadata,
        toc=toc,
    )
    if keep_ocr_formats:
        export_documents(
            documents,
            redaction_dir,
            "doclang",
            stem,
            webp_images=webp_images,
            include_images=include_images,
            keep_ocr_formats=False,
            metadata=metadata,
            toc=toc,
        )
    else:
        (redaction_dir / f"{stem}.dclg").unlink(missing_ok=True)
    return target


def _page_images_dir(output_dir: Path | None, root: Path, index: int, name: str) -> Path:
    base = Path(output_dir) / PAGES_DIR if output_dir is not None else root / PAGES_DIR
    return base / f"{index:04d}-{safe_stem(name)}"


def _surya_batched(
    path,
    dpi,
    recognizer,
    parallel,
    report,
    check_cancel,
    session,
    index,
    name,
    pages_dir: Path | None = None,
    ensure_server=None,
    should_pause=None,
):
    """OCR a large document page batch by page batch, keeping only blocks in RAM.

    Page bitmaps go to ``pages_dir`` as JPEGs so exports can show the scans
    without holding every page in memory at once.
    """

    total = page_count(path)
    done = session.pages_done(index) if session is not None else 0
    blocks = session.load_blocks(index)[:done] if session is not None and done else []
    if done and blocks and all(not page for page in blocks):
        if session is not None:
            session.log("resume-reset", "checkpoint miał same puste strony, rozpoznaję od nowa", file=name, index=index)
        done = 0
        blocks = []
    cover = session.load_cover(index) if session is not None else None
    if cover is None and done:
        first_page = load_pages(path, dpi, page_range=[0])
        cover = first_page[0] if first_page else None
    page_images: list[Path] = []
    if pages_dir is not None:
        pages_dir.mkdir(parents=True, exist_ok=True)
        page_images = sorted(pages_dir.glob("page-*.jpg"))
    started = time.monotonic()
    for offset in range(done, total, PAGE_BATCH):
        check_cancel()
        if should_pause is not None and should_pause():
            raise PipelinePaused("Wstrzymano OCR po zapisaniu ostatniej partii.")
        batch = list(range(offset, min(offset + PAGE_BATCH, total)))
        images = load_pages(path, dpi, page_range=batch)
        if not images:
            continue
        if cover is None:
            cover = images[0]
        if pages_dir is not None:
            for shift, image in enumerate(images):
                target = pages_dir / f"page-{offset + shift + 1:04d}.jpg"
                preview = image.copy()
                preview.thumbnail(PAGE_IMAGE_SIZE, Image.Resampling.LANCZOS)
                preview.save(target, "JPEG", quality=PAGE_IMAGE_QUALITY, optimize=True)
            page_images = sorted(pages_dir.glob("page-*.jpg"))

        on_streak = (lambda: ensure_server(force=False)) if ensure_server is not None else None

        def checkpoint(_count, pages_so_far):
            nonlocal validated, empty_streak
            validated, empty_streak = _guard_pages(
                images, pages_so_far, validated, offset, empty_streak, on_streak
            )
            if session is None:
                return
            merged = blocks + pages_so_far
            partial = ExportDocument(name, [(None, page) for page in merged], layout=False)
            session.save_blocks(index, name, merged, complete=False, html=raw_html(partial))
            if should_pause is not None and should_pause():
                raise PipelinePaused("Wstrzymano OCR po zapisaniu ostatniej partii.")

        def batch_report(processed, _total, _elapsed, _speed, _eta, offset=offset):
            overall = offset + processed
            elapsed = max(time.monotonic() - started, 0.001)
            speed = max(overall - done, 0) / elapsed
            eta = (total - overall) / speed if speed else 0
            report(overall, total, elapsed, speed, eta)

        attempts = 0
        while True:
            validated = 0
            empty_streak = 0
            try:
                result = recognize_surya(
                    images,
                    recognizer,
                    parallel,
                    batch_report,
                    on_pages=checkpoint,
                    should_stop=check_cancel,
                )
                validated, empty_streak = _guard_pages(
                    images, result.blocks, validated, offset, empty_streak, on_streak
                )
            except OcrUnavailable as error:
                if attempts >= 1 or ensure_server is None:
                    raise
                attempts += 1
                if session is not None:
                    session.log("ocr-restart", f"restart serwera OCR: {error}", file=name, index=index)
                del images
                ensure_server(force=True)
                images = load_pages(path, dpi, page_range=batch)
                if not images:
                    raise OcrUnavailable("Serwer OCR nie zwrócił obrazów stron po restarcie.") from error
                continue
            break
        blocks.extend(result.blocks)
        if should_pause is not None and should_pause():
            raise PipelinePaused("Wstrzymano OCR po zapisaniu ostatniej partii.")
        del images
    return blocks, cover, total, page_images


def _repair_empty_pages(
    path,
    dpi,
    blocks,
    recognizer,
    parallel,
    progress,
    check_cancel,
    ensure_server,
    session,
    index,
    name,
    pages_dir: Path | None = None,
    should_pause=None,
):
    """Re-OCR pages that were saved empty although their scan has content."""

    empty = [number for number, page in enumerate(blocks) if not page]
    if not empty:
        return blocks, 0
    holes: list[int] = []
    for number in empty:
        preview = pages_dir / f"page-{number + 1:04d}.jpg" if pages_dir is not None else None
        image = None
        if preview is not None and preview.is_file():
            try:
                with Image.open(preview) as opened:
                    image = opened.convert("RGB")
            except OSError:
                image = None
        if image is None:
            rendered = load_pages(path, dpi, page_range=[number])
            image = rendered[0] if rendered else None
        if image is not None and not _page_looks_blank(image):
            holes.append(number)
    if not holes:
        return blocks, 0
    repaired = 0
    repair_started = time.monotonic()
    if progress is not None:
        progress({"type": "file-repair", "index": index, "name": name, "current": 0, "total": len(holes)})
    for offset in range(0, len(holes), PAGE_BATCH):
        check_cancel()
        if should_pause is not None and should_pause():
            raise PipelinePaused("Wstrzymano naprawę po zapisaniu ostatniej partii.")
        batch = holes[offset : offset + PAGE_BATCH]
        images = load_pages(path, dpi, page_range=batch)
        if not images:
            continue

        def repair_report(processed, _total, _elapsed, _speed, _eta, offset=offset):
            if progress is None:
                return
            overall = offset + processed
            elapsed = max(time.monotonic() - repair_started, 0.001)
            speed = overall / elapsed if overall else 0.0
            eta = (len(holes) - overall) / speed if speed else 0.0
            progress(
                {
                    "type": "page-progress",
                    "index": index,
                    "name": name,
                    "processed_pages": overall,
                    "total_pages": len(holes),
                    "elapsed_seconds": round(elapsed, 3),
                    "pages_per_second": round(speed, 3),
                    "eta_seconds": round(eta, 3),
                    "queue_eta_seconds": round(eta, 3),
                }
            )

        attempts = 0
        while True:
            try:
                result = recognize_surya(
                    images,
                    recognizer,
                    max(1, parallel),
                    repair_report,
                    should_stop=check_cancel,
                )
                _guard_pages(
                    images,
                    result.blocks,
                    0,
                    batch[0],
                    on_streak=(lambda: ensure_server(force=False)) if ensure_server is not None else None,
                )
            except OcrUnavailable:
                if attempts >= 1 or ensure_server is None:
                    raise
                attempts += 1
                ensure_server(force=True)
                images = load_pages(path, dpi, page_range=batch)
                if not images:
                    raise
                continue
            break
        for shift, number in enumerate(batch):
            if shift < len(result.blocks) and result.blocks[shift]:
                blocks[number] = result.blocks[shift]
                repaired += 1
        if session is not None:
            session.save_blocks(index, name, blocks, complete=True, html="")
        if should_pause is not None and should_pause():
            raise PipelinePaused("Wstrzymano naprawę po zapisaniu ostatniej partii.")
        if progress is not None:
            progress(
                {
                    "type": "file-repair",
                    "index": index,
                    "name": name,
                    "current": offset + len(batch),
                    "total": len(holes),
                }
            )
        del images
    return blocks, repaired


def _ocr_uploads(
    uploads: list[tuple[str, bytes | Path]],
    ocr_url: str,
    parallel: int,
    dpi: int,
    output_format: str = "markdown",
    output_dir: Path | None = None,
    filename: str = "document",
    *,
    batch: bool = False,
    engine: str = "surya",
    model: str = SURYA_MODEL,
    pandoc_chunk_pages: int = 50,
    webp_images: bool = True,
    grounding: bool = True,
    fix_flow: bool = False,
    flow_qwen: bool = False,
    flow_model: str = DEFAULT_EDITOR_MODEL,
    auto_unload: bool = False,
    metadata: DocumentMetadata | None = None,
    retain_exports: Callable[[list[ExportDocument]], None] | None = None,
    progress: Callable[[dict], None] | None = None,
    keep_ocr_formats: bool = True,
    fixes: dict | None = None,
    resume: bool = False,
    should_stop: Callable[[], bool] | None = None,
    should_pause: Callable[[], bool] | None = None,
    repair_empty: bool = True,
    auto_edit: bool = True,
    auto_export: bool = True,
    flow_thinking: bool = False,
) -> dict:
    from .server import _configure_surya, _natural_key, _server_info

    if output_format not in EXPORT_FORMATS:
        raise PipelineError(f"Nieobsługiwany format: {output_format}")
    if engine not in OCR_ENGINES:
        raise PipelineError(f"Nieobsługiwany silnik: {engine}")
    if engine == "lighton" and not model:
        model = LIGHTON_MODEL
    if engine == "surya":
        _configure_surya(ocr_url, parallel)
        healthy, models = _server_info(ocr_url)
        if not healthy:
            raise PipelineError("Serwer OCR nie odpowiada. Uruchom poleceniem skanllm serve.")
        if model_alias(model) not in models:
            raise PipelineError(f"Serwer OCR nie udostępnia modelu {model_alias(model)}.")
    elif engine == "lighton":
        healthy, models = _server_info(ocr_url)
        if not healthy:
            raise PipelineError("Serwer LightOnOCR nie odpowiada. Uruchom go w ustawieniach.")
        if model_alias(model) not in models:
            raise PipelineError(f"Serwer OCR nie udostępnia modelu {model_alias(model)}.")

    manager = None
    recognizer = None
    paddle_processor = None
    if engine == "surya":
        from surya.inference import SuryaInferenceManager
        from surya.recognition import RecognitionPredictor

        manager = SuryaInferenceManager()
        recognizer = RecognitionPredictor(manager)
    elif engine == "paddle":
        from .paddleocr import PaddleOCR

        paddle_processor = PaddleOCR()

    documents = []
    errors = []
    queue_started = time.monotonic()
    completed_durations: list[float] = []
    session = None
    if output_dir is not None:
        from .session import OcrSession

        if resume:
            session = OcrSession.find(output_dir)
        if session is None:
            session = OcrSession(output_dir, source=filename, engine=engine, dpi=dpi)
            session.start()
        else:
            session.log("resume", "wznawiam przerwaną sesję OCR", files=len(session.files))
            restored = session.inputs()
            if restored:
                uploads = restored
        if not resume and output_dir is not None:
            shutil.rmtree(Path(output_dir) / PAGES_DIR, ignore_errors=True)
        if not resume:
            ordered = sorted(uploads, key=lambda item: _natural_key(item[0]))
            for input_index, (input_name, input_data) in enumerate(ordered):
                session.add_input(input_index, input_name, input_data)
        session.log("start", "start OCR", engine=engine, dpi=dpi, files=len(uploads))

    def check_cancel():
        if should_stop is not None and should_stop():
            raise PipelineCancelled("Przerwano na życzenie użytkownika.")

    restarts = 0

    def ensure_server(*, force: bool = False) -> bool:
        nonlocal restarts
        if engine != "surya":
            return False
        healthy = False
        models: list[str] = []
        for _ in range(3):
            healthy, models = _server_info(ocr_url, timeout=15)
            if healthy:
                break
            time.sleep(1)
        if healthy and model_alias(model) in models:
            restarts = 0
            return False
        restarts += 1
        if restarts > 3:
            raise OcrUnavailable(
                "Serwer OCR restartował się już 3 razy i nadal nie odpowiada. "
                "Uruchom model ręcznie i wznów sesję."
            )
        if progress:
            progress(
                {
                    "type": "model-stage",
                    "stage": "Restartuję serwer OCR",
                    "stage_key": "progress.restart_model",
                    "model": model_alias(model),
                }
            )
        try:
            _stop_local_server()
        except PipelineError:
            pass
        _wait_server_down(ocr_url)
        try:
            _start_local_server(model, ocr_url, parallel=max(1, parallel), timeout=900)
            if progress:
                progress(
                    {
                        "type": "model-stage",
                        "stage": "Serwer OCR gotowy",
                        "stage_key": "progress.server_ready",
                        "model": model_alias(model),
                    }
                )
        except PipelineError as error:
            raise OcrUnavailable(
                f"Serwer OCR przestał odpowiadać i nie udało się go uruchomić: {error}. "
                "Uruchom serwer i wznów sesję."
            ) from error
        return True

    def finish_session():
        if session is not None and not errors:
            session.finish()

    paused = False
    try:
        with TemporaryDirectory(prefix="skanllm-inputs-") as directory:
            root = Path(directory)
            sources, source_names = _prepare_inputs(uploads, root)
            order = sorted(range(len(sources)), key=lambda item: _natural_key(source_names[item]))
            paths = [sources[item] for item in order]
            names = [source_names[item] for item in order]
            if not batch and len(paths) > AUTO_BATCH_FILES:
                batch = True
                if session is not None:
                    session.log("batch", "auto batch dla dużej kolejki", files=len(paths))
                if progress:
                    progress({"type": "output-stage", "stage": "Duża kolejka: tryb batch", "stage_key": "progress.auto_batch"})
            if progress:
                progress({"type": "start", "total": len(paths), "files": names, "engine": engine})
            for index, path in enumerate(paths):
                check_cancel()
                if should_pause is not None and should_pause():
                    paused = True
                    if session is not None:
                        session.log("pause", "wstrzymano kolejkę", files=len(paths))
                    break
                if engine == "surya":
                    ensure_server()
                name = names[index]
                if session is not None:
                    saved = session.entry(index)
                    if saved and saved.get("complete"):
                        if progress:
                            progress({"type": "file-loading", "index": index, "name": name})
                        pages = session.load_blocks(index)
                        markdown_pages = session.load_markdown(index)
                        saved_cover = session.load_cover(index)
                        repaired = 0
                        if engine == "surya" and pages and repair_empty:
                            try:
                                pages, repaired = _repair_empty_pages(
                                    path,
                                    dpi,
                                    pages,
                                    recognizer,
                                    max(1, parallel),
                                    progress,
                                    check_cancel,
                                    ensure_server,
                                    session,
                                    index,
                                    name,
                                    _page_images_dir(output_dir, root, index, name),
                                    should_pause=should_pause,
                                )
                            except OcrUnavailable as error:
                                if session is not None:
                                    session.log("repair-skip", f"pominięto naprawę: {error}", file=name, index=index)
                                if progress:
                                    progress({"type": "flow-warning", "message": str(error)})
                        if markdown_pages:
                            export_doc = ExportDocument(name, [], markdown_pages=markdown_pages, cover=saved_cover, pdf_toc=_pdf_toc(path))
                        else:
                            export_doc = ExportDocument(name, [(None, page) for page in pages], layout=False, cover=saved_cover, pdf_toc=_pdf_toc(path))
                        export_doc.metadata = metadata or DocumentMetadata(title=Path(name).stem, language=system_language())
                        if repaired and session is not None:
                            session.save_blocks(index, name, pages, complete=True, html=raw_html(export_doc))
                        saved_html = session.entry(index) or {}
                        _publish_clean_html(
                            output_dir,
                            name,
                            session.root / str(saved_html.get("html", "")) if saved_html.get("html") else None,
                        )
                        documents.append(
                            {
                                "index": index,
                                "name": name,
                                "markdown": document_markdown(export_doc) if not fix_flow else "",
                                "export": export_doc,
                            }
                        )
                        session.log("file-skip", "plik już rozpoznany", file=name, index=index)
                        if progress:
                            progress({"type": "file-done", "index": index, "name": name, "stage": "ocr"})
                        continue
                if progress:
                    progress({"type": "file-start", "index": index, "name": name})
                if session is not None:
                    session.log("file-start", "start pliku", file=name, index=index)
                try:
                    render_dpi = 400 if engine == "lighton" else dpi
                    cover = None

                    file_started = time.monotonic()

                    def queue_eta(processed: int, total: int, elapsed_file: float) -> float | None:
                        if processed <= 0 or total <= 0:
                            return None
                        average = (
                            sum(completed_durations) / len(completed_durations)
                            if completed_durations
                            else elapsed_file * total / processed
                        )
                        remaining_current = max(0.0, elapsed_file * (total - processed) / processed)
                        remaining_files = max(0, len(paths) - index - 1)
                        return remaining_current + average * remaining_files

                    def report(processed, total, elapsed, speed, eta):
                        if progress:
                            progress(
                                {
                                    "type": "page-progress",
                                    "index": index,
                                    "name": name,
                                    "processed_pages": processed,
                                    "total_pages": total,
                                    "elapsed_seconds": round(elapsed, 3),
                                    "pages_per_second": round(speed, 3),
                                    "eta_seconds": round(eta, 3),
                                    "queue_eta_seconds": queue_eta(processed, total, max(time.monotonic() - file_started, 0.001)),
                                }
                            )

                    if engine == "ocria":
                        from .ocria import parse_document

                        total_pages = page_count(path) if path.suffix.lower() in {".pdf", ".djvu", ".djv"} else 1
                        if progress:
                            progress({"type": "file-pages", "index": index, "name": name, "pages": total_pages})
                        markdown = parse_document(path, progress=None)
                        report(1, 1, max(time.monotonic() - file_started, 0.001), 1.0, 0.0)
                        export_doc = ExportDocument(
                            name,
                            [],
                            markdown_pages=[markdown],
                            cover=None,
                            pdf_toc=_pdf_toc(path),
                        )
                        large_surya = False
                    else:
                        large_surya = (
                            engine == "surya"
                            and path.suffix.lower() in {".pdf", ".djvu", ".djv"}
                            and page_count(path) > LARGE_DOCUMENT_PAGES
                        )
                    if large_surya:
                        total_pages = page_count(path)
                        if progress:
                            progress({"type": "file-pages", "index": index, "name": name, "pages": total_pages})
                        pages_dir = _page_images_dir(output_dir, root, index, name)
                        blocks, cover, total_pages, page_images = _surya_batched(
                            path, render_dpi, recognizer, max(1, parallel), report, check_cancel, session, index, name, pages_dir,
                            ensure_server=ensure_server,
                            should_pause=should_pause,
                        )
                        markdown = document_to_markdown(name, blocks)
                        export_doc = ExportDocument(
                            name,
                            [(None, page) for page in blocks],
                            page_images=page_images or None,
                            layout=True,
                            cover=cover,
                            pdf_toc=_pdf_toc(path),
                            source=path,
                            source_dpi=render_dpi,
                        )
                    elif engine == "ocria":
                        pass
                    elif engine == "paddle" and path.suffix.lower() in {".pdf", ".djvu", ".djv"}:
                        total_pages = page_count(path)
                        if not total_pages:
                            raise RuntimeError("Dokument nie zawiera stron.")
                        if progress:
                            progress({"type": "file-pages", "index": index, "name": name, "pages": total_pages})
                        done_pages = session.pages_done(index) if session is not None else 0
                        page_blocks = session.load_blocks(index)[:done_pages] if session is not None and done_pages else []
                        chunk_size = max(1, min(parallel, 2))
                        started = time.monotonic()
                        for offset in range(done_pages, total_pages, chunk_size):
                            check_cancel()
                            images = load_pages(
                                path,
                                render_dpi,
                                page_range=list(range(offset, min(offset + chunk_size, total_pages))),
                            )
                            if not images:
                                continue
                            if cover is None:
                                cover = images[0].copy()
                            for image in images:
                                check_cancel()
                                page_blocks.append(paddle_processor.process_page(image))
                                processed = len(page_blocks)
                                elapsed = max(time.monotonic() - started, 0.001)
                                speed = processed / elapsed if processed else 0
                                eta = max(total_pages - processed, 0) / speed if speed else 0
                                report(processed, total_pages, elapsed, speed, eta)
                            if session is not None:
                                partial = ExportDocument(
                                    name,
                                    [(None, page) for page in page_blocks],
                                    layout=False,
                                    pdf_toc=_pdf_toc(path),
                                )
                                session.save_blocks(index, name, page_blocks, complete=False, html=raw_html(partial))
                            if should_pause is not None and should_pause():
                                raise PipelinePaused("Wstrzymano OCR po zapisaniu ostatniej partii.")
                        markdown = document_to_markdown(name, page_blocks)
                        export_doc = ExportDocument(
                            name,
                            [(None, page) for page in page_blocks],
                            layout=False,
                            cover=cover,
                            pdf_toc=_pdf_toc(path),
                        )
                    elif engine in {"lighton", "chrome-lens"} and path.suffix.lower() == ".pdf":
                        total_pages = page_count(path)
                        if not total_pages:
                            raise RuntimeError("Dokument nie zawiera stron.")
                        if progress:
                            progress({"type": "file-pages", "index": index, "name": name, "pages": total_pages})
                        pages = []
                        grounded_pages = []
                        processed = 0
                        started = time.monotonic()
                        chunk_size = max(1, min(parallel, 4))
                        for offset in range(0, total_pages, chunk_size):
                            check_cancel()
                            images = load_pages(
                                path,
                                render_dpi,
                                page_range=list(range(offset, min(offset + chunk_size, total_pages))),
                            )
                            if not images:
                                continue
                            if cover is None:
                                cover = images[0]
                            if engine == "lighton":
                                result = recognize_lighton(images, model, ocr_url, None, grounding)
                            else:
                                result = recognize_chrome_lens(images, None)
                            pages.extend(result.markdown_pages)
                            if engine == "lighton" and grounding and result.blocks:
                                grounded_pages.extend((None, blocks) for blocks in result.blocks)
                            elif engine == "chrome-lens" and result.blocks:
                                grounded_pages.extend((None, blocks) for blocks in result.blocks)
                            processed += len(images)
                            elapsed = max(time.monotonic() - started, 0.001)
                            speed = processed / elapsed
                            eta = max(total_pages - processed, 0) / speed if speed else 0
                            report(processed, total_pages, elapsed, speed, eta)
                            del images
                        if engine == "chrome-lens" and grounded_pages:
                            markdown = document_to_markdown(name, (blocks for _, blocks in grounded_pages))
                            export_doc = ExportDocument(name, grounded_pages, layout=False, cover=cover, pdf_toc=_pdf_toc(path))
                        elif engine == "lighton" and grounding:
                            markdown = text_pages_to_markdown(name, pages)
                            export_doc = ExportDocument(name, grounded_pages, layout=False, cover=cover, pdf_toc=_pdf_toc(path))
                        else:
                            markdown = text_pages_to_markdown(name, pages)
                            export_doc = ExportDocument(name, [], markdown_pages=pages, cover=cover, pdf_toc=_pdf_toc(path))
                    else:
                        images = load_pages(path, render_dpi)
                        if not images:
                            raise RuntimeError("Dokument nie zawiera stron.")
                        if progress:
                            progress({"type": "file-pages", "index": index, "name": name, "pages": len(images)})
                        if engine == "surya":
                            done_pages = session.pages_done(index) if session is not None else 0
                            already = session.load_blocks(index)[:done_pages] if session is not None and done_pages else []
                            if done_pages and already and all(not page for page in already):
                                if session is not None:
                                    session.log("resume-reset", "checkpoint miał same puste strony, rozpoznaję od nowa", file=name, index=index)
                                done_pages = 0
                                already = []
                            if done_pages and progress:
                                progress({"type": "file-pages", "index": index, "name": name, "pages": len(images)})
                            tail = images[done_pages:]
                            attempts = 0
                            validated = 0
                            empty_streak = 0

                            def checkpoint(count, new_pages):
                                nonlocal validated, empty_streak
                                validated, empty_streak = _guard_pages(
                                    tail, new_pages, validated, done_pages, empty_streak,
                                    lambda: ensure_server(force=False),
                                )
                                if session is not None:
                                    merged = already + new_pages
                                    partial = ExportDocument(name, [(None, page) for page in merged], layout=False, pdf_toc=_pdf_toc(path))
                                    session.save_blocks(index, name, merged, complete=False, html=raw_html(partial))
                                    if should_pause is not None and should_pause():
                                        raise PipelinePaused("Wstrzymano OCR po zapisaniu ostatniej partii.")

                            while True:
                                validated = 0
                                empty_streak = 0
                                try:
                                    result = recognize_surya(
                                        tail, recognizer, max(1, parallel), report,
                                        on_pages=checkpoint, should_stop=check_cancel,
                                    )
                                    validated, empty_streak = _guard_pages(
                                        tail, result.blocks, validated, done_pages, empty_streak,
                                        lambda: ensure_server(force=False),
                                    )
                                except OcrUnavailable as error:
                                    if attempts >= 1 or engine != "surya":
                                        raise
                                    attempts += 1
                                    if session is not None:
                                        session.log("ocr-restart", f"restart serwera OCR: {error}", file=name, index=index)
                                    ensure_server(force=True)
                                    continue
                                break
                            if should_pause is not None and should_pause():
                                raise PipelinePaused("Wstrzymano OCR po zapisaniu ostatniej partii.")
                            blocks = already + result.blocks
                            if not grounding:
                                blocks = [
                                    [
                                        block
                                        for block in page
                                        if str(getattr(block, "label", "")).lower() not in IMAGE_LABELS
                                    ]
                                    for page in blocks
                                ]
                            markdown = document_to_markdown(name, blocks)
                            export_doc = ExportDocument(
                                name,
                                list(zip(images, blocks)),
                                cover=images[0] if images else None,
                                pdf_toc=_pdf_toc(path),
                                source=path,
                                source_dpi=render_dpi,
                            )
                            if session is not None:
                                session.save_blocks(index, name, blocks, complete=False, html=raw_html(export_doc))
                        elif engine == "paddle":
                            page_blocks = []
                            started = time.monotonic()
                            for page_number, image in enumerate(images, start=1):
                                check_cancel()
                                page_blocks.append(paddle_processor.process_page(image))
                                elapsed = max(time.monotonic() - started, 0.001)
                                speed = page_number / elapsed
                                eta = max(len(images) - page_number, 0) / speed if speed else 0
                                report(page_number, len(images), elapsed, speed, eta)
                            markdown = document_to_markdown(name, page_blocks)
                            export_doc = ExportDocument(
                                name,
                                [(None, page) for page in page_blocks],
                                layout=False,
                                cover=images[0] if images else None,
                                pdf_toc=_pdf_toc(path),
                                source=path,
                                source_dpi=render_dpi,
                            )
                        elif engine == "lighton":
                            result = recognize_lighton(images, model, ocr_url, report, grounding)
                            markdown = text_pages_to_markdown(name, result.markdown_pages)
                            if grounding:
                                export_doc = ExportDocument(
                                    name,
                                    [(None, blocks) for blocks in result.blocks or []],
                                    layout=False,
                                    cover=images[0] if images else None,
                                    pdf_toc=_pdf_toc(path),
                                    source=path,
                                    source_dpi=render_dpi,
                                )
                            else:
                                export_doc = ExportDocument(name, [], markdown_pages=result.markdown_pages, cover=images[0] if images else None, pdf_toc=_pdf_toc(path))
                        else:
                            result = recognize_chrome_lens(images, report)
                            if result.blocks:
                                markdown = document_to_markdown(name, result.blocks)
                                export_doc = ExportDocument(
                                    name,
                                    [(None, page) for page in result.blocks],
                                    layout=False,
                                    cover=images[0] if images else None,
                                    pdf_toc=_pdf_toc(path),
                                    source=path,
                                    source_dpi=render_dpi,
                                )
                            else:
                                markdown = text_pages_to_markdown(name, result.markdown_pages)
                                export_doc = ExportDocument(name, [], markdown_pages=result.markdown_pages, cover=images[0] if images else None, pdf_toc=_pdf_toc(path))
                    if export_doc.metadata is None:
                        export_doc.metadata = DocumentMetadata(title=Path(name).stem, language=system_language())
                    if batch and export_doc.cover is not None:
                        thumbnail = export_doc.cover.copy()
                        thumbnail.thumbnail((800, 800))
                        export_doc.cover = thumbnail
                    if session is not None:
                        clean_ocr = raw_html(export_doc)
                        if export_doc.pages:
                            saved_html = session.save_blocks(index, name, [blocks for _, blocks in export_doc.pages], complete=True, html=clean_ocr)
                        else:
                            session.save_markdown(index, name, export_doc.markdown_pages or [], complete=True)
                            saved_html = session.save(index, name, clean_ocr, pages=len(export_doc.markdown_pages or []), complete=True)
                        _publish_clean_html(output_dir, name, saved_html)
                        if export_doc.cover is not None:
                            session.save_cover(index, export_doc.cover)
                        elif export_doc.pages and export_doc.pages[0][0] is not None:
                            session.save_cover(index, export_doc.pages[0][0])
                        session.log("file-done", "plik rozpoznany", file=name, index=index, pages=len(export_doc.pages) or len(export_doc.markdown_pages or []))
                    documents.append(
                        {
                            "index": index,
                            "name": name,
                            "markdown": markdown,
                            "export": export_doc,
                            "path": path,
                        }
                    )
                    if batch and export_doc.pages:
                        documents[-1]["images_stripped"] = True
                        export_doc.pages = [(None, blocks) for _, blocks in export_doc.pages]
                    completed_durations.append(max(time.monotonic() - file_started, 0.001))
                    average = sum(completed_durations) / len(completed_durations)
                    queue_eta_value = average * max(0, len(paths) - index - 1)
                    if progress:
                        progress(
                            {
                                "type": "file-done",
                                "index": index,
                                "name": name,
                                "stage": "ocr",
                                "queue_eta_seconds": round(queue_eta_value, 3),
                            }
                        )
                except PipelinePaused:
                    paused = True
                    if session is not None:
                        session.log("pause", "wstrzymano kolejkę", file=name, index=index)
                    break
                except PipelineCancelled:
                    raise
                except Exception as error:
                    errors.append(f"{name}: {error}")
                    if session is not None:
                        session.log_error(f"plik nie został rozpoznany: {name}", error, file=name, index=index)
                    if progress:
                        progress({"type": "file-error", "index": index, "name": name, "error": str(error)})
    finally:
        if manager is not None:
            manager.stop()

    if paused:
        if progress:
            progress({"type": "paused", "message": "Wstrzymano po zapisaniu ostatniej partii."})
        return {
            "ok": True,
            "paused": True,
            "markdown": "",
            "files": [],
            "errors": [],
            "format": output_format,
            "engine": engine,
            "results": [],
        }

    gc.collect()
    export_data = [document["export"] for document in documents]
    if metadata is not None:
        for document in export_data:
            document.metadata = metadata
    for document in documents:
        document["markdown"] = document_markdown(document["export"])
    if fix_flow and export_data and auto_edit:
        if session is not None:
            session.log("fix-start", "poprawki po OCR", documents=len(export_data))
        if progress:
            progress(
                {
                    "type": "edit-start",
                    "documents": len(export_data),
                    "pages": sum(len(document.pages) or len(document.markdown_pages or []) for document in export_data),
                }
            )
        validator = None
        validator_started = False
        ocr_was_running = False
        editor = editor_model(flow_model)
        if flow_qwen:
            parsed = urlsplit(normalize_url(ocr_url))
            if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}:
                raise PipelineError("Redaktor AI wymaga lokalnego adresu serwera HTTP.")
            healthy, models = _server_info(ocr_url)
            ocr_was_running = healthy and model_alias(model) in models
            if progress:
                progress({"type": "flow-stage", "stage": f"Zwalniam pamięć i uruchamiam {editor.label}", "stage_key": "progress.editor_start", "model": editor.label})
        try:
            if flow_qwen:
                try:
                    _stop_local_server()
                    _wait_server_down(ocr_url)
                    draft_model = ensure_editor_draft(editor, progress)
                    _start_local_server(
                        editor.reference,
                        ocr_url,
                        ctx_size=editor.ctx_size,
                        parallel=1,
                        timeout=900,
                        draft_model=draft_model,
                        spec_type=editor.spec_type if draft_model is not None else None,
                    )
                    validator_started = True
                    validator = FlowEditor(
                    ocr_url, editor.reference, editor.label, spec=editor, thinking=flow_thinking
                )
                except Exception as error:
                    if progress:
                        progress({"type": "flow-warning", "message": f"{editor.label} niedostępny: {error}. Używam tylko skryptów."})
            reports = fix_documents_flow(
                export_data,
                validator=validator,
                fixes=fixes,
                progress=lambda stage, current, total: progress(
                    {"type": "flow-progress", "stage": stage, "current": current, "total": total}
                ) if progress else None,
                document_progress=lambda index, total, document: progress(
                    {
                        "type": "edit-document",
                        "index": index,
                        "total": total,
                        "name": document.name,
                        "pages": len(document.pages) or len(document.markdown_pages or []),
                    }
                ) if progress else None,
            )
        finally:
            if validator_started:
                _stop_local_server()
            if flow_qwen and ocr_was_running and not auto_unload:
                _start_local_server(model, ocr_url)
        if progress and any(report.llm_skipped for report in reports):
            progress(
                {
                    "type": "flow-warning",
                    "message": f"Duży dokument: pominięto poprawki LLM (limit {MAX_LLM_PAGES} stron).",
                }
            )
        if session is not None:
            session.log("fix-done", "poprawki po OCR zakończone", documents=len(export_data))
        if validator is not None and validator.last_error and progress:
            progress({"type": "flow-warning", "message": f"{editor.label}: {validator.last_error}. Pozostałe decyzje podjęły skrypty."})
        for document in documents:
            document["markdown"] = document_markdown(document["export"])
        if progress:
            progress(
                {
                    "type": "flow-done",
                    "repeated_removed": sum(report.repeated_removed for report in reports),
                    "blocks_merged": sum(report.blocks_merged for report in reports),
                    "pages_reordered": sum(report.pages_reordered for report in reports),
                    "headings": sum(report.headings for report in reports),
                    "scanned_toc_removed": any(report.scanned_toc_removed for report in reports),
                    "model_requests": sum(report.model_requests for report in reports),
                }
            )
    if retain_exports:
        retain_exports(export_data)
    if not auto_export:
        finish_session()
        if progress:
            progress({"type": "ocr-done", "documents": len(export_data)})
        return {
            "ok": not errors,
            "stage": "ocr",
            "markdown": "",
            "files": [document["name"] for document in documents],
            "errors": errors,
            "format": output_format,
            "engine": engine,
            "results": [],
        }
    if batch:
        payload = {
            "ok": not errors,
            "markdown": "",
            "files": [document["name"] for document in documents],
            "errors": errors,
            "format": output_format,
            "engine": engine,
            "results": [],
        }
        if not documents:
            finish_session()
            return payload
        if progress:
            progress({"type": "output-stage", "stage": "Zapisuję wyniki batch", "stage_key": "progress.saving_batch"})
        stems = _batch_stems(documents, output_format, output_dir)
        for document, export_doc, stem in zip(documents, export_data, stems):
            name = document["name"]
            try:
                if (
                    document.get("images_stripped")
                    and export_doc.pages
                    and not getattr(export_doc, "page_images", None)
                ):
                    source = Path(document["path"])
                    render_dpi = 400 if engine == "lighton" else dpi
                    images = load_pages(source, render_dpi)
                    if len(images) == len(export_doc.pages):
                        export_doc.pages = list(
                            zip(images, [blocks for _, blocks in export_doc.pages])
                        )
                document["markdown"] = document_markdown(export_doc)
                if output_dir is not None:
                    target = export_bundle(
                        [export_doc],
                        output_dir,
                        output_format,
                        stem,
                        chunk_pages=pandoc_chunk_pages,
                        webp_images=webp_images,
                        include_images=grounding,
                        keep_ocr_formats=keep_ocr_formats,
                    )
                elif output_format == "markdown":
                    token = secrets.token_hex(16)
                    target = DOWNLOAD_ROOT / token / f"{stem}.md"
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(document["markdown"], encoding="utf-8")
                    export_document(export_doc, target.parent, "doclang", stem=stem, include_images=grounding, keep_ocr_formats=keep_ocr_formats)
                else:
                    token = secrets.token_hex(16)
                    target = export_document(
                        export_doc,
                        DOWNLOAD_ROOT / token,
                        output_format,
                        stem=stem,
                        chunk_pages=pandoc_chunk_pages,
                        webp_images=webp_images,
                        include_images=grounding,
                keep_ocr_formats=keep_ocr_formats,
            )
                result = {
                    "name": name,
                    "filename": target.name,
                    "markdown": document["markdown"],
                }
                if output_dir is not None:
                    result["saved_path"] = str(target)
                else:
                    result["download_id"] = token
                    result["download_url"] = f"/api/download/{token}/{target.name}"
                payload["results"].append(result)
            except Exception as error:
                message = f"{name}: {error}"
                errors.append(message)
                payload["ok"] = False
            finally:
                if document.get("images_stripped") and export_doc.pages:
                    export_doc.pages = [(None, blocks) for _, blocks in export_doc.pages]
                _drop_page_cache(export_doc)
        payload["errors"] = errors
        finish_session()
        return payload

    if progress:
        progress({"type": "output-stage", "stage": "Scalam i zapisuję wynik", "stage_key": "progress.saving_result"})
    markdown = combine_markdown(document["markdown"] for document in documents)
    payload = {
        "ok": not errors,
        "markdown": markdown,
        "files": [document["name"] for document in documents],
        "errors": errors,
        "format": output_format,
        "engine": engine,
    }
    if not export_data:
        finish_session()
        return payload

    stem = safe_stem(filename)
    if session is not None:
        session.log("export-start", "eksport", format=output_format)
    try:
        if output_dir is not None:
            target = export_bundle(
                export_data,
                output_dir,
                output_format,
                stem,
                chunk_pages=pandoc_chunk_pages,
                webp_images=webp_images,
                include_images=grounding,
                keep_ocr_formats=keep_ocr_formats,
            )
            payload["saved_path"] = str(target)
        else:
            token = secrets.token_hex(16)
            root = DOWNLOAD_ROOT / token
            root.mkdir(parents=True, exist_ok=True)
            if output_format == "markdown":
                target = root / f"{stem}.md"
                target.write_text(markdown, encoding="utf-8")
                export_documents(
                    export_data,
                    root,
                    "doclang",
                    stem,
                    include_images=grounding,
                    keep_ocr_formats=keep_ocr_formats,
                )
            else:
                target = export_documents(
                    export_data,
                    root,
                    output_format,
                    stem,
                    chunk_pages=pandoc_chunk_pages,
                    webp_images=webp_images,
                    include_images=grounding,
                    keep_ocr_formats=keep_ocr_formats,
                )
            payload["download_id"] = token
            payload["download_url"] = f"/api/download/{token}/{target.name}"
    except Exception as error:
        if session is not None:
            session.log_error("eksport nie powiódł się", error, format=output_format)
        raise PipelineError(str(error)) from error
    if session is not None:
        session.log("export-done", "eksport zakończony", format=output_format)
    for document in export_data:
        _drop_page_cache(document)
    finish_session()
    return payload


def _import_doclang(
    content: bytes,
    name: str,
    output_format: str,
    output_dir: Path | None,
    filename: str,
    *,
    pandoc_chunk_pages: int = 50,
    webp_images: bool = False,
    include_images: bool = True,
    retain_exports: Callable[[list[ExportDocument]], None] | None = None,
    progress: Callable[[dict], None] | None = None,
    keep_ocr_formats: bool = True,
    fixes: dict | None = None,
) -> dict:
    from .doclang import doclang_to_export, validate_doclang
    from .doclang_rules import derive_toc, normalize_doclang
    from .export import TocEntry

    xml = normalize_doclang(content.decode("utf-8", errors="replace"))
    validate_doclang(xml)
    document = doclang_to_export(xml, name)
    document.pdf_toc = [
        TocEntry(entry["level"], entry["title"], "", entry["page"]) for entry in derive_toc(xml)
    ]
    if progress:
        progress({"type": "file-start", "index": 0, "name": name})
    fix_documents_flow([document], validate_order=False, fixes=fixes)
    if retain_exports:
        retain_exports([document])
    markdown = document_markdown(document)
    stem = safe_stem(filename or Path(name).stem)

    if output_dir is not None:
        target = export_bundle(
            [document],
            output_dir,
            output_format,
            filename or Path(name).stem,
            chunk_pages=pandoc_chunk_pages,
            webp_images=webp_images,
            include_images=include_images,
            keep_ocr_formats=keep_ocr_formats,
        )
        payload = {
            "ok": True,
            "markdown": markdown,
            "files": [name],
            "errors": [],
            "format": output_format,
            "engine": "doclang",
            "saved_path": str(target),
        }
        if keep_ocr_formats:
            payload["doclang_path"] = str(output_dir / REDACTION_DIR / f"{stem}.dclg")
        elif output_format == "doclang":
            payload["doclang_path"] = str(target)
        return payload

    token = secrets.token_hex(16)
    root = DOWNLOAD_ROOT / token
    root.mkdir(parents=True, exist_ok=True)
    if output_format == "doclang":
        target = root / f"{stem}.dclg"
        target.write_text(xml, encoding="utf-8")
    elif output_format == "markdown":
        target = root / f"{stem}.md"
        target.write_text(markdown, encoding="utf-8")
        (root / f"{stem}.dclg").write_text(xml, encoding="utf-8")
    else:
        target = export_document(
            document,
            root,
            output_format,
            stem=stem,
            chunk_pages=pandoc_chunk_pages,
            webp_images=webp_images,
            include_images=include_images,
            keep_ocr_formats=keep_ocr_formats,
        )
    return {
        "ok": True,
        "markdown": markdown,
        "files": [name],
        "errors": [],
        "format": output_format,
        "engine": "doclang",
        "download_id": token,
        "download_url": f"/api/download/{token}/{target.name}",
        "filename": target.name,
    }


def _import_html(
    content: bytes,
    name: str,
    url: str,
    output_format: str,
    output_dir: Path | None,
    filename: str,
    *,
    pandoc_chunk_pages: int = 50,
    webp_images: bool = False,
    include_images: bool = True,
    fix_flow: bool = True,
    flow_qwen: bool = True,
    flow_model: str = DEFAULT_EDITOR_MODEL,
    metadata: DocumentMetadata | None = None,
    retain_exports: Callable[[list[ExportDocument]], None] | None = None,
    progress: Callable[[dict], None] | None = None,
    keep_ocr_formats: bool = True,
    fixes: dict | None = None,
) -> dict:
    document = import_html_document(name, content)
    if metadata is not None:
        document.metadata = metadata
    if progress:
        progress({"type": "file-start", "index": 0, "name": name})
    markdown = document_markdown(document)
    if fix_flow:
        if progress:
            progress(
                {
                    "type": "edit-start",
                    "documents": 1,
                    "pages": len(document.pages) or len(document.markdown_pages or []),
                }
            )
        validator = None
        validator_started = False
        editor = editor_model(flow_model)
        if flow_qwen:
            parsed = urlsplit(normalize_url(url))
            if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}:
                raise PipelineError("Redaktor AI wymaga lokalnego adresu serwera HTTP.")
            if progress:
                progress({"type": "flow-stage", "stage": f"Zwalniam pamięć i uruchamiam {editor.label}", "stage_key": "progress.editor_start", "model": editor.label})
            try:
                _stop_local_server()
                _start_local_server(editor.reference, url, ctx_size=editor.ctx_size, parallel=1, timeout=900)
                validator_started = True
                validator = FlowEditor(url, editor.reference, editor.label, spec=editor)
            except Exception as error:
                if progress:
                    progress({"type": "flow-warning", "message": f"{editor.label} niedostępny: {error}. Używam tylko skryptów."})
        try:
            reports = fix_documents_flow(
                [document],
                validator=validator,
                fixes=fixes,
                validate_order=False,
                progress=lambda stage, current, total: progress(
                    {"type": "flow-progress", "stage": stage, "current": current, "total": total}
                ) if progress else None,
                document_progress=lambda index, total, document: progress(
                    {
                        "type": "edit-document",
                        "index": index,
                        "total": total,
                        "name": document.name,
                        "pages": len(document.pages) or len(document.markdown_pages or []),
                    }
                ) if progress else None,
            )
        finally:
            if validator_started:
                _stop_local_server()
        if validator is not None and validator.last_error and progress:
            progress({"type": "flow-warning", "message": f"{editor.label}: {validator.last_error}. Pozostałe decyzje podjęły skrypty."})
        if progress and any(report.llm_skipped for report in reports):
            progress(
                {
                    "type": "flow-warning",
                    "message": f"Duży dokument: pominięto poprawki LLM (limit {MAX_LLM_PAGES} stron).",
                }
            )
        markdown = document_markdown(document)
        if progress:
            progress(
                {
                    "type": "flow-done",
                    "repeated_removed": sum(report.repeated_removed for report in reports),
                    "blocks_merged": sum(report.blocks_merged for report in reports),
                    "pages_reordered": sum(report.pages_reordered for report in reports),
                    "headings": sum(report.headings for report in reports),
                    "scanned_toc_removed": any(report.scanned_toc_removed for report in reports),
                    "model_requests": sum(report.model_requests for report in reports),
                }
            )
    if retain_exports:
        retain_exports([document])
    stem = safe_stem(filename or Path(name).stem)
    payload = {
        "ok": True,
        "markdown": markdown,
        "files": [name],
        "errors": [],
        "format": output_format,
        "engine": "html",
    }
    if progress:
        progress({"type": "output-stage", "stage": "Zapisuję wynik", "stage_key": "progress.saving_result"})
    if output_dir is not None:
        target = export_bundle(
            [document],
            output_dir,
            output_format,
            stem,
            chunk_pages=pandoc_chunk_pages,
            webp_images=webp_images,
            include_images=include_images,
            keep_ocr_formats=keep_ocr_formats,
        )
        payload["saved_path"] = str(target)
    elif output_format == "markdown":
        return payload
    else:
        token = secrets.token_hex(16)
        target = export_document(
            document,
            DOWNLOAD_ROOT / token,
            output_format,
            stem=stem,
            chunk_pages=pandoc_chunk_pages,
            webp_images=webp_images,
            include_images=include_images,
            keep_ocr_formats=keep_ocr_formats,
        )
        payload["download_id"] = token
        payload["download_url"] = f"/api/download/{token}/{target.name}"
        payload["filename"] = target.name
    return payload


def _pdf_toc(path: Path):
    if path.suffix.lower() != ".pdf":
        return None
    try:
        with path.open("rb") as handle:
            if handle.read(5) != b"%PDF-":
                return None
    except OSError:
        return None
    try:
        from .toc import assign_anchors, extract_pdf_toc

        entries = assign_anchors(extract_pdf_toc(path))
        return entries or None
    except Exception:
        return None


def _pdf_page_count(path: Path) -> int:
    from surya.input.load import open_pdf

    document = open_pdf(str(path))
    try:
        return len(document)
    finally:
        document.close()


def _server_port(url: str) -> int:
    parsed = urlsplit(normalize_url(url))
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise PipelineError("Uruchamianie serwera wymaga adresu HTTP na localhost.")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if not 1 <= port <= 65535:
        raise PipelineError("Nieprawidłowy port serwera OCR.")
    return port


EDITOR_MODEL_DIR = Path.home() / ".local" / "share" / "skanllm" / "models"


def ensure_editor_draft(editor, progress: Callable[[dict], None] | None = None) -> Path | None:
    """Download the optional speculative draft model and return its local path."""

    if not editor.draft_url or not editor.draft_filename:
        return None
    target = EDITOR_MODEL_DIR / editor.draft_filename
    if target.is_file() and target.stat().st_size > 0:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".part")
    if progress:
        progress({"type": "model-stage", "stage": f"Pobieram model draft: {editor.label}"})
    try:
        with urlopen(editor.draft_url, timeout=120) as response, temporary.open("wb") as stream:
            total = int(response.headers.get("Content-Length", 0) or 0)
            received = 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                stream.write(chunk)
                received += len(chunk)
                if progress and total:
                    progress(
                        {
                            "type": "model-stage",
                            "stage": f"Pobieram model draft: {editor.label} ({received * 100 // total}%)",
                        }
                    )
        temporary.replace(target)
        return target
    except Exception as error:
        temporary.unlink(missing_ok=True)
        if progress:
            progress({"type": "flow-warning", "message": f"Nie udało się pobrać modelu draft: {error}. Używam modelu bez draftu."})
        return None


def _start_local_server(
    model: str,
    url: str,
    *,
    ctx_size: int | None = None,
    parallel: int = 4,
    timeout: int = 360,
    draft_model: Path | None = None,
    spec_type: str | None = None,
) -> None:
    from .server import _ramalama, _runtime

    _ramalama()
    _runtime()
    command = [
        sys.executable,
        "-m",
        "skanllm_app",
        "serve",
        "--detach",
        "--port",
        str(_server_port(url)),
        "--model",
        model,
        "--parallel",
        str(parallel),
    ]
    if ctx_size is not None:
        command.extend(["--ctx-size", str(ctx_size)])
    if draft_model is not None:
        command.extend(["--model-draft", f"file://{draft_model}"])
    if spec_type:
        command.extend(["--spec-type", spec_type])
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0:
        details = (result.stderr or result.stdout).strip()
        raise PipelineError(details or "Nie udało się uruchomić serwera OCR.")


def _wait_server_down(url: str, timeout: float = 60.0) -> None:
    """Give the old model time to leave RAM before another one starts."""

    from .server import _server_info

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        healthy, _ = _server_info(url)
        if not healthy:
            return
        time.sleep(0.5)


def _stop_local_server() -> None:
    from .server import CONTAINER_NAME, _ramalama

    result = subprocess.run(
        [_ramalama(), "stop", CONTAINER_NAME, "--ignore"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != 0:
        details = (result.stderr or result.stdout).strip()
        raise PipelineError(details or "Nie udało się zatrzymać serwera OCR.")


@contextmanager
def managed_local_server(
    engine: str,
    model: str,
    url: str,
    parallel: int,
    *,
    progress: Callable[[dict], None] | None = None,
):
    if engine in {"chrome-lens", "ocria", "paddle"}:
        yield
        return
    from .server import _server_info

    alias = model_alias(model)
    healthy, models = _server_info(url)
    if not healthy or alias not in models:
        if healthy:
            _stop_local_server()
        if progress:
            progress({"type": "model-stage", "stage": f"Ładuję model {alias}", "stage_key": "progress.load_model", "model": alias})
        _start_local_server(model, url, parallel=parallel)
    try:
        yield
    finally:
        if progress:
            progress({"type": "model-stage", "stage": "Zwalniam model z pamięci", "stage_key": "progress.unload_model"})
        try:
            _stop_local_server()
        except PipelineError as error:
            if progress:
                progress({"type": "model-warning", "message": error.message})


def _engine_status(engine: str, model: str, url: str) -> dict:
    if engine == "paddle":
        from .paddleocr import status

        state = status()
        if state["installed"]:
            message = "PaddleOCR lokalnie gotowy (CPU)."
        elif not state["runtime"]:
            message = "Brak biblioteki ONNX Runtime."
        else:
            message = "Pobierz modele PaddleOCR w Ustawienia → Modele (~270 MB)."
        return {"ok": bool(state["installed"]), "engine": engine, "message": message}
    if engine == "ocria":
        from .ocria import status

        state = status()
        return {
            "ok": bool(state["installed"]),
            "engine": engine,
            "message": "OCRia-nano gotowa." if state["installed"] else "Zainstaluj OCRia-nano w Ustawienia → Modele.",
        }
    if engine == "chrome-lens":
        try:
            __import__("chrome_lens_py")
        except ImportError:
            return {"ok": False, "engine": engine, "message": "Brak pakietu chrome-lens-py."}
        return {"ok": True, "engine": engine, "message": "Chrome Lens gotowy. Obrazy trafią do Google."}
    if engine not in OCR_ENGINES:
        return {"ok": False, "engine": engine, "message": "Nieobsługiwany silnik."}
    from .server import _server_info

    healthy, models = _server_info(url)
    alias = model_alias(model)
    return {
        "ok": healthy and alias in models,
        "engine": engine,
        "url": normalize_url(url),
        "model": alias,
        "models": models,
    }

def _load_ready_document(path: Path) -> ExportDocument:
    """Import a ready OCR artifact (DocLang or HTML) without touching the output directory."""

    suffix = path.suffix.lower()
    if suffix == ".dclg":
        from .doclang import doclang_to_export, validate_doclang

        xml = path.read_text(encoding="utf-8")
        validate_doclang(xml)
        return doclang_to_export(xml, path.name)
    if suffix in {".html", ".htm"}:
        return import_html_document(path.name, path.read_bytes())
    raise PipelineError(f"Nieobsługiwany plik gotowego OCR: {path.name}")


def edit_documents(
    documents,
    *,
    ocr_url: str,
    model: str = SURYA_MODEL,
    parallel: int = 4,
    flow_qwen: bool = True,
    flow_model: str = DEFAULT_EDITOR_MODEL,
    fixes: dict | None = None,
    progress: Callable[[dict], None] | None = None,
    auto_unload: bool = True,
    flow_thinking: bool = False,
    should_pause: Callable[[], bool] | None = None,
) -> list:
    """Run post-OCR fixes and the optional AI editor on already loaded documents."""

    if not documents:
        return []
    if progress:
        progress(
            {
                "type": "edit-start",
                "documents": len(documents),
                "pages": sum(len(document.pages) or len(document.markdown_pages or []) for document in documents),
            }
        )
    from .server import _server_info

    validator = None
    validator_started = False
    ocr_was_running = False
    editor = editor_model(flow_model)
    if flow_qwen:
        parsed = urlsplit(normalize_url(ocr_url))
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}:
            raise PipelineError("Redaktor AI wymaga lokalnego adresu serwera HTTP.")
        healthy, models = _server_info(ocr_url)
        ocr_was_running = healthy and model_alias(model) in models
        if progress:
            progress(
                {
                    "type": "flow-stage",
                    "stage": f"Zwalniam pamięć i uruchamiam {editor.label}",
                    "stage_key": "progress.editor_start",
                    "model": editor.label,
                }
            )
    try:
        if flow_qwen:
            try:
                _stop_local_server()
                _wait_server_down(ocr_url)
                draft_model = ensure_editor_draft(editor, progress)
                _start_local_server(
                    editor.reference,
                    ocr_url,
                    ctx_size=editor.ctx_size,
                    parallel=1,
                    timeout=900,
                    draft_model=draft_model,
                    spec_type=editor.spec_type if draft_model is not None else None,
                )
                validator_started = True
                validator = FlowEditor(
                        ocr_url, editor.reference, editor.label, spec=editor, thinking=flow_thinking
                    )
            except Exception as error:
                if progress:
                    progress({"type": "flow-warning", "message": f"{editor.label} niedostępny: {error}. Używam tylko skryptów."})
        reports = fix_documents_flow(
            documents,
            validator=validator,
            fixes=fixes,
            progress=lambda stage, current, total: progress(
                {"type": "flow-progress", "stage": stage, "current": current, "total": total}
            ) if progress else None,
            document_progress=lambda index, total, document: progress(
                {
                    "type": "edit-document",
                    "index": index,
                    "total": total,
                    "name": document.name,
                    "pages": len(document.pages) or len(document.markdown_pages or []),
                }
            ) if progress else None,
            should_pause=should_pause,
        )
        if progress and any(report.llm_skipped for report in reports):
            progress(
                {
                    "type": "flow-warning",
                    "message": f"Duży dokument: pominięto poprawki LLM (limit {MAX_LLM_PAGES} stron).",
                }
            )
    finally:
        if validator_started:
            _stop_local_server()
        if flow_qwen and ocr_was_running and not auto_unload:
            _start_local_server(model, ocr_url)
    if validator is not None and validator.last_error and progress:
        progress({"type": "flow-warning", "message": f"{editor.label}: {validator.last_error}. Pozostałe decyzje podjęły skrypty."})
    return reports


def _import_ready(
    paths: list[Path],
    output_dir: Path,
    output_format: str = "markdown",
    filename: str = "document",
    *,
    pandoc_chunk_pages: int = 50,
    webp_images: bool = True,
    include_images: bool = True,
    metadata: DocumentMetadata | None = None,
    retain_exports: Callable[[list[ExportDocument]], None] | None = None,
    progress: Callable[[dict], None] | None = None,
    keep_ocr_formats: bool = True,
    fixes: dict | None = None,
    auto_edit: bool = True,
    auto_export: bool = True,
) -> dict:
    """Import several ready HTML/DocLang files as one document and export it."""

    if output_format not in EXPORT_FORMATS:
        raise PipelineError(f"Nieobsługiwany format: {output_format}")
    documents: list[ExportDocument] = []
    errors: list[str] = []
    total = len(paths)
    if progress:
        progress({"type": "start", "total": total, "files": [path.name for path in paths], "engine": "ready"})
    for index, path in enumerate(paths):
        if progress:
            progress({"type": "file-start", "index": index, "name": path.name})
        try:
            document = _load_ready_document(path)
            if auto_edit:
                fix_document_flow(document, fixes=fixes)
            if metadata is not None:
                document.metadata = metadata
            documents.append(document)
            if progress:
                progress({"type": "file-done", "index": index, "name": path.name, "stage": "ready"})
        except Exception as error:
            errors.append(f"{path.name}: {error}")
            if progress:
                progress({"type": "file-error", "index": index, "name": path.name, "error": str(error)})
    if progress:
        progress({"type": "output-stage", "stage": "Zapisuję wynik", "stage_key": "progress.saving_result"})
    markdown = combine_markdown(document_markdown(document) for document in documents)
    if retain_exports:
        retain_exports(documents)
    payload = {
        "ok": not errors,
        "markdown": markdown,
        "files": [path.name for path in paths],
        "errors": errors,
        "format": output_format,
        "engine": "ready",
    }
    if not auto_export:
        payload["stage"] = "import"
        payload["markdown"] = ""
        return payload
    if not documents:
        return payload
    target = export_bundle(
        documents,
        output_dir,
        output_format,
        filename,
        chunk_pages=pandoc_chunk_pages,
        webp_images=webp_images,
        include_images=include_images,
        keep_ocr_formats=keep_ocr_formats,
    )
    payload["saved_path"] = str(target)
    return payload

"""Surya 2.5 adapter: local Ramalama server, batched large PDFs and empty-page repair."""

from __future__ import annotations

import os
import threading
import time

from PIL import Image, ImageStat

from .. import server
from ..djvu import load_pages, page_count
from ..errors import (
    OCR_EMPTY_PAGES,
    OCR_MODEL_MISSING,
    OCR_NO_IMAGES_AFTER_RESTART,
    OCR_RESTART_FAILED,
    OCR_RESTART_LIMIT,
    OCR_RESTARTED_EMPTY,
    OCR_SERVER_DOWN,
    PAUSED,
    OcrUnavailable,
    PipelineError,
    PipelinePaused,
)
from ..export import IMAGE_LABELS, ExportDocument
from ..image_ops import quantize_two_bit
from ..llm import model_alias, normalize_url
from ..markdown import document_to_markdown
from ..ocr import OCRResult, SURYA_MODEL, ProgressCallback
from ..session import raw_html
from .base import EngineAdapter, FileContext, PageContext, PageResult, Runtime, pdf_toc

LARGE_DOCUMENT_PAGES = 40
PAGE_BATCH = 16
PAGE_IMAGE_SIZE = (1400, 1400)
PAGE_IMAGE_QUALITY = 80


def configure_surya(url: str, parallel: int) -> None:
    """Point Surya's predictor at the local llama.cpp server before importing it."""

    normalized = normalize_url(url)
    model_id = model_alias(SURYA_MODEL)
    os.environ["SURYA_INFERENCE_BACKEND"] = "llamacpp"
    os.environ["SURYA_INFERENCE_URL"] = normalized
    os.environ["SURYA_MODEL_CHECKPOINT"] = model_id
    os.environ["SURYA_INFERENCE_PARALLEL"] = str(parallel)
    os.environ["DISABLE_TQDM"] = "true"
    os.environ.setdefault("SURYA_INFERENCE_LOGPROBS", "false")
    try:
        from surya.settings import settings

        settings.SURYA_INFERENCE_BACKEND = "llamacpp"
        settings.SURYA_INFERENCE_URL = normalized
        settings.SURYA_MODEL_CHECKPOINT = model_id
        settings.SURYA_INFERENCE_PARALLEL = parallel
        settings.DISABLE_TQDM = True
    except ImportError:
        pass


def recognize_surya(
    images,
    recognizer,
    chunk_size: int,
    progress: ProgressCallback | None,
    on_pages=None,
    should_stop=None,
    two_bit: bool = False,
) -> OCRResult:
    from ..ocr import _report

    pages = []
    started = time.monotonic()
    for offset in range(0, len(images), chunk_size):
        if should_stop is not None:
            should_stop()
        chunk = images[offset : offset + chunk_size]
        model_chunk = [quantize_two_bit(image) for image in chunk] if two_bit else chunk
        results = list(recognizer(model_chunk, full_page=True))
        new_pages = [result.blocks for result in results]
        pages.extend(new_pages)
        if on_pages is not None:
            on_pages(len(pages), pages)
        _report(progress, min(offset + len(chunk), len(images)), len(images), started)
    return OCRResult(blocks=pages)


def _page_looks_blank(image) -> bool:
    thumb = image.convert("L")
    thumb.thumbnail((64, 64))
    return ImageStat.Stat(thumb).stddev[0] < 6


def _guard_pages(images, pages, start: int, offset: int = 0, streak: int = 0, on_streak=None) -> tuple[int, int]:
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
            raise OcrUnavailable(code=OCR_EMPTY_PAGES, params={"streak": streak, "page": number})
        if on_streak():
            raise OcrUnavailable(code=OCR_RESTARTED_EMPTY, params={"streak": streak, "page": number})
        streak = 0
    return len(pages), streak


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
    pages_dir=None,
    ensure_server=None,
    should_pause=None,
    two_bit=False,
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
            session.save_blocks(index, name, [], complete=False)
            session.log("resume-reset", "checkpoint miał same puste strony, rozpoznaję od nowa", file=name, index=index)
        done = 0
        blocks = []
    cover = session.load_cover(index) if session is not None else None
    if cover is None and done:
        first_page = load_pages(path, dpi, page_range=[0])
        cover = first_page[0] if first_page else None
    page_images = []
    if pages_dir is not None:
        pages_dir.mkdir(parents=True, exist_ok=True)
        page_images = sorted(pages_dir.glob("page-*.jpg"))
    started = time.monotonic()
    for offset in range(done, total, PAGE_BATCH):
        check_cancel()
        if should_pause is not None and should_pause():
            raise PipelinePaused(code=PAUSED)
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
        batch_saved = 0

        def checkpoint(_count, pages_so_far):
            nonlocal validated, empty_streak, batch_saved
            validated, empty_streak = _guard_pages(
                images, pages_so_far, validated, offset, empty_streak, on_streak
            )
            if session is None:
                return
            new_pages = pages_so_far[batch_saved:]
            if new_pages:
                session.append_blocks(index, name, new_pages)
                batch_saved = len(pages_so_far)
            if should_pause is not None and should_pause():
                raise PipelinePaused(code=PAUSED)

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
                    **({"two_bit": True} if two_bit else {}),
                )
                validated, empty_streak = _guard_pages(
                    images, result.blocks, validated, offset, empty_streak, on_streak
                )
            except OcrUnavailable as error:
                if attempts >= 1 or ensure_server is None:
                    raise
                attempts += 1
                if session is not None:
                    session.save_blocks(index, name, blocks, complete=False)
                    session.log("ocr-restart", f"restart serwera OCR: {error}", file=name, index=index)
                batch_saved = 0
                del images
                ensure_server(force=True)
                images = load_pages(path, dpi, page_range=batch)
                if not images:
                    raise OcrUnavailable(code=OCR_NO_IMAGES_AFTER_RESTART) from error
                continue
            break
        if session is not None and batch_saved < len(result.blocks):
            session.append_blocks(index, name, result.blocks[batch_saved:])
        blocks.extend(result.blocks)
        if should_pause is not None and should_pause():
            raise PipelinePaused(code=PAUSED)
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
    pages_dir=None,
    should_pause=None,
    only=None,
    two_bit=False,
):
    """Re-OCR pages that were saved empty although their scan has content."""

    from ..errors import PAUSED_REPAIR

    if only is None:
        empty = [number for number, page in enumerate(blocks) if not page]
    else:
        empty = [number for number in only if 0 <= number < len(blocks)]
    if not empty:
        return blocks, 0
    holes = []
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
            raise PipelinePaused(code=PAUSED_REPAIR)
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
                    **({"two_bit": True} if two_bit else {}),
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
            raise PipelinePaused(code=PAUSED_REPAIR)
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


class SuryaRuntime(Runtime):
    def __init__(self, config, recognizer, manager, progress=None):
        self.model = config.model or SURYA_MODEL
        self.url = config.ocr_url
        self.parallel = config.parallel
        self.recognizer = recognizer
        self.manager = manager
        self.progress = progress
        self.restarts = 0
        self.generation = 0
        self._lock = threading.RLock()
        self._started = False

    def before_file(self) -> None:
        self.ensure_server()
        with self._lock:
            if not self._started and self.manager is not None and hasattr(self.manager, "start"):
                self.manager.start()
                self._started = True

    def ensure_server(self, *, force: bool = False) -> bool:
        with self._lock:
            healthy = False
            models: list[str] = []
            for _ in range(3):
                healthy, models = server._server_info(self.url, timeout=15)
                if healthy:
                    break
                time.sleep(1)
            if healthy and model_alias(self.model) in models:
                self.restarts = 0
                return False
            self.restarts += 1
            if self.restarts > 3:
                raise OcrUnavailable(code=OCR_RESTART_LIMIT)
            if self.progress:
                self.progress(
                    {
                        "type": "model-stage",
                        "stage": "Restartuję serwer OCR",
                        "stage_key": "progress.restart_model",
                        "model": model_alias(self.model),
                    }
                )
            try:
                server._stop_local_server()
            except PipelineError:
                pass
            server._wait_server_down(self.url)
            try:
                server._start_local_server(self.model, self.url, parallel=max(1, self.parallel), timeout=900)
                self.generation += 1
                if self.progress:
                    self.progress(
                        {
                            "type": "model-stage",
                            "stage": "Serwer OCR gotowy",
                            "stage_key": "progress.server_ready",
                            "model": model_alias(self.model),
                        }
                    )
            except PipelineError as error:
                raise OcrUnavailable(code=OCR_RESTART_FAILED, params={"error": error}) from error
            return True

    def close(self) -> None:
        if self.manager is not None:
            self.manager.stop()


class SuryaEngine(EngineAdapter):
    key = "surya"
    label = "Surya 2.5 Q8_0"
    catalog_label = "Surya 2.5 Q8_0"
    default_model = SURYA_MODEL
    reference = SURYA_MODEL
    aliases = ("surya", "surya-2.5", SURYA_MODEL)
    needs_server = True
    supports_grounding = True
    uses_parallel = True
    page_parallel = True
    page_previews = True
    uses_dpi = True
    repairs_empty = True
    repairs_missed = True

    def preflight(self, config) -> None:
        configure_surya(config.ocr_url, config.parallel)
        healthy, models = server._server_info(config.ocr_url)
        if not healthy:
            raise PipelineError(code=OCR_SERVER_DOWN)
        model = self.model_for(config)
        if model_alias(model) not in models:
            raise PipelineError(code=OCR_MODEL_MISSING, params={"model": model_alias(model)})

    def open(self, config, *, progress=None) -> SuryaRuntime:
        from surya.inference import SuryaInferenceManager
        from surya.recognition import RecognitionPredictor

        manager = SuryaInferenceManager()
        recognizer = RecognitionPredictor(manager)
        return SuryaRuntime(config, recognizer, manager, progress)

    def load_page(self, path, dpi, page):
        images = load_pages(path, dpi, page_range=[page])
        return images[0] if images else None

    def recognize_page(self, ctx: PageContext) -> PageResult:
        ctx.check_cancel()
        generation = getattr(ctx.runtime, "generation", None)
        result = recognize_surya(
            [ctx.image],
            ctx.runtime.recognizer,
            1,
            None,
            should_stop=ctx.check_cancel,
            **({"two_bit": True} if getattr(ctx.config, "two_bit_input", False) else {}),
        )
        blocks = result.blocks[0] if result.blocks else []
        if not blocks and not _page_looks_blank(ctx.image):
            restarted = ctx.ensure_server(force=False)
            if restarted or (generation is not None and getattr(ctx.runtime, "generation", generation) != generation):
                raise OcrUnavailable(code=OCR_RESTARTED_EMPTY)
        if not ctx.config.grounding:
            blocks = [
                block
                for block in blocks
                if str(getattr(block, "label", "")).lower() not in IMAGE_LABELS
            ]
        return PageResult(blocks=blocks)

    def repair_saved_blocks(self, ctx: FileContext, blocks: list) -> tuple[list, int]:
        return _repair_empty_pages(
            ctx.path,
            ctx.render_dpi,
            blocks,
            ctx.runtime.recognizer,
            max(1, ctx.config.parallel),
            ctx.progress,
            ctx.check_cancel,
            ctx.ensure_server,
            ctx.session,
            ctx.index,
            ctx.name,
            ctx.pages_dir,
            should_pause=ctx.should_pause,
            two_bit=bool(getattr(ctx.config, "two_bit_input", False)),
        )

    def repair_missed_pages(self, ctx: FileContext, document: ExportDocument, pages: list[int]) -> int:
        if document.markdown_pages is not None or not document.pages:
            return 0
        blocks = [page for _image, page in document.pages]
        blocks, repaired = _repair_empty_pages(
            ctx.path,
            ctx.render_dpi,
            blocks,
            ctx.runtime.recognizer,
            max(1, ctx.config.parallel),
            ctx.progress,
            ctx.check_cancel,
            ctx.ensure_server,
            ctx.session,
            ctx.index,
            ctx.name,
            ctx.pages_dir,
            should_pause=ctx.should_pause,
            only=pages,
            two_bit=bool(getattr(ctx.config, "two_bit_input", False)),
        )
        if repaired:
            document.pages = [
                (image, updated)
                for (image, _old), updated in zip(document.pages, blocks)
            ]
        return repaired

    def recognize_file(self, ctx: FileContext) -> tuple[str, ExportDocument]:
        config = ctx.config
        path = ctx.path
        name = ctx.name
        dpi = ctx.render_dpi
        parallel = max(1, config.parallel)
        grounding = config.grounding
        session = ctx.session
        index = ctx.index
        progress = ctx.progress
        report = ctx.report
        check_cancel = ctx.check_cancel
        ensure_server = ctx.ensure_server
        should_pause = ctx.should_pause
        if path.suffix.lower() in {".pdf", ".djvu", ".djv"} and page_count(path) > LARGE_DOCUMENT_PAGES:
            total_pages = page_count(path)
            ctx.file_pages(total_pages)
            blocks, cover, _total_pages, page_images = _surya_batched(
                path,
                dpi,
                ctx.runtime.recognizer,
                parallel,
                report,
                check_cancel,
                session,
                index,
                name,
                ctx.pages_dir,
                ensure_server=ensure_server,
                should_pause=should_pause,
                two_bit=bool(getattr(config, "two_bit_input", False)),
            )
            markdown = document_to_markdown(name, blocks)
            export_doc = ExportDocument(
                name,
                [(None, page) for page in blocks],
                page_images=page_images or None,
                layout=True,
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
        done_pages = session.pages_done(index) if session is not None else 0
        already = session.load_blocks(index)[:done_pages] if session is not None and done_pages else []
        if done_pages and already and all(not page for page in already):
            if session is not None:
                session.log("resume-reset", "checkpoint miał same puste strony, rozpoznaję od nowa", file=name, index=index)
            done_pages = 0
            already = []
        if done_pages and progress:
            ctx.file_pages(len(images))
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
                partial = ExportDocument(name, [(None, page) for page in merged], layout=False, pdf_toc=pdf_toc(path))
                session.save_blocks(index, name, merged, complete=False, html=raw_html(partial))
                ctx.check_pause()

        while True:
            validated = 0
            empty_streak = 0
            try:
                result = recognize_surya(
                    tail, ctx.runtime.recognizer, parallel, report,
                    on_pages=checkpoint, should_stop=check_cancel,
                    **({"two_bit": True} if getattr(config, "two_bit_input", False) else {}),
                )
                validated, empty_streak = _guard_pages(
                    tail, result.blocks, validated, done_pages, empty_streak,
                    lambda: ensure_server(force=False),
                )
            except OcrUnavailable as error:
                if attempts >= 1:
                    raise
                attempts += 1
                if session is not None:
                    session.log("ocr-restart", f"restart serwera OCR: {error}", file=name, index=index)
                ensure_server(force=True)
                continue
            break
        ctx.check_pause()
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
            pdf_toc=pdf_toc(path),
            source=path,
            source_dpi=dpi,
        )
        if session is not None:
            session.save_blocks(index, name, blocks, complete=False, html=raw_html(export_doc))
        return markdown, export_doc

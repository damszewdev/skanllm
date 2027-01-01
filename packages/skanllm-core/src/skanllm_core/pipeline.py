"""Shared OCR pipeline: uploads, OCR, DocLang/HTML import, local server lifecycle."""

from __future__ import annotations

import gc
import os
import secrets
import shutil
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from PIL import Image

from . import engines, server
from .config import RunConfig
from .errors import (
    CANCELLED,
    EDITOR_LOCAL_ONLY,
    EMPTY_FILE,
    INVALID_FILENAME,
    INVALID_FILENAME_NAME,
    UNSUPPORTED_FILE_TYPE,
    UNSUPPORTED_READY_FILE,
    OcrUnavailable,
    PipelineCancelled,
    PipelineError,
    PipelinePaused,
)
from .export import (
    DocumentMetadata,
    ExportDocument,
    LazyExportDocument,
    document_raw_text_pages,
    export_document,
    export_documents,
    import_html_document,
    safe_stem,
)
from .editors import FlowEditor, editor_model
from .engines.base import PageContext, PageResult, pdf_toc
from .flow import (
    document_markdown,
    fix_document_flow,
    fix_documents_flow,
)
from .i18n import system_language
from .llm import model_alias, normalize_url
from .markdown import blocks_to_markdown, combine_markdown, document_to_markdown, text_pages_to_markdown
from .missed import (
    MISSED_OCR_LOOPS,
    missed_page_numbers,
    retryable_missed_pages,
    write_missed_pages,
)
from .djvu import DJVU_SUFFIXES, load_pages, page_count
from .paths import (
    PAGES_DIR,
    clean_html as clean_html_path,
    export_root,
    page_images as page_images_dir,
    pages_root,
    redaction_file,
    redaction_root,
    sources_root,
)
from .session import raw_html

AUTO_BATCH_FILES = 50
PAGE_PREFETCH_PAGES = 20
PAGE_PREVIEW_SIZE = (1400, 1400)
PAGE_PREVIEW_QUALITY = 80
DOWNLOAD_DIR = TemporaryDirectory(prefix="skanllm-downloads-")
DOWNLOAD_ROOT = Path(DOWNLOAD_DIR.name)


def _safe_relative_path(filename: str) -> Path:
    if "\x00" in filename:
        raise PipelineError(code=INVALID_FILENAME)
    path = PurePosixPath(filename.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise PipelineError(code=INVALID_FILENAME_NAME, params={"filename": filename})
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
            raise PipelineError(code=UNSUPPORTED_FILE_TYPE, params={"filename": filename})
        source = Path(data) if isinstance(data, (str, Path)) else None
        if source is not None:
            if not source.is_file() or not source.stat().st_size:
                raise PipelineError(code=EMPTY_FILE, params={"filename": filename})
        elif not data:
            raise PipelineError(code=EMPTY_FILE, params={"filename": filename})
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


def _drop_page_cache(document) -> None:
    """The page JPEG cache only exists for one export; originals are the source of truth."""

    cached = getattr(document, "page_images", None) or []
    if not cached:
        return
    parent = Path(cached[0]).parent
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
    target = clean_html_path(output_dir, safe_stem(name))
    try:
        if target.is_file() and target.stat().st_size == source.stat().st_size and target.stat().st_mtime >= source.stat().st_mtime:
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    except OSError:
        return None
    return target


def write_redaction(
    documents: list[ExportDocument],
    output_dir: Path,
    name: str,
    *,
    chunk_pages: int = 50,
    webp_images: bool = False,
    two_bit_images: bool = False,
    two_bit_cover: bool = False,
    include_images: bool = True,
    keep_ocr_formats: bool = True,
    metadata: DocumentMetadata | None = None,
    toc: bool = True,
    progress: Callable[[dict], None] | None = None,
) -> Path:
    """Write the edited HTML and optional DocLang to ``redaction/``."""

    output_dir = Path(output_dir)
    redaction_dir = redaction_root(output_dir)
    redaction_dir.mkdir(parents=True, exist_ok=True)
    stem = safe_stem(name)
    target = export_documents(
        documents,
        redaction_dir,
        "html",
        stem,
        chunk_pages=chunk_pages,
        webp_images=webp_images,
        two_bit_images=two_bit_images,
        two_bit_cover=two_bit_cover,
        include_images=include_images,
        keep_ocr_formats=False,
        metadata=metadata,
        toc=toc,
        progress=progress,
    )
    if keep_ocr_formats:
        export_documents(
            documents,
            redaction_dir,
            "doclang",
            stem,
            webp_images=webp_images,
            two_bit_images=two_bit_images,
            two_bit_cover=two_bit_cover,
            include_images=include_images,
            keep_ocr_formats=False,
            metadata=metadata,
            toc=toc,
            progress=progress,
        )
    else:
        (redaction_dir / f"{stem}.dclg").unlink(missing_ok=True)
    return target


def export_bundle(
    documents: list[ExportDocument],
    output_dir: Path,
    output_format: str,
    name: str,
    *,
    chunk_pages: int = 50,
    webp_images: bool = False,
    two_bit_images: bool = False,
    two_bit_cover: bool = False,
    include_images: bool = True,
    keep_ocr_formats: bool = True,
    metadata: DocumentMetadata | None = None,
    toc: bool = True,
    progress: Callable[[dict], None] | None = None,
    publish_redaction: bool = True,
) -> Path:
    """Write the final format to ``export/`` and edited OCR to ``redaction/``."""

    output_dir = Path(output_dir)
    export_dir = export_root(output_dir)
    export_dir.mkdir(parents=True, exist_ok=True)
    stem = safe_stem(name)
    if publish_redaction:
        write_redaction(
            documents,
            output_dir,
            name,
            chunk_pages=chunk_pages,
            webp_images=webp_images,
            two_bit_images=two_bit_images,
            two_bit_cover=two_bit_cover,
            include_images=include_images,
            keep_ocr_formats=keep_ocr_formats,
            metadata=metadata,
            toc=toc,
            progress=progress,
        )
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
            two_bit_images=two_bit_images,
            two_bit_cover=two_bit_cover,
            include_images=include_images,
            keep_ocr_formats=False,
            metadata=metadata,
            toc=toc,
            progress=progress,
        )
        if output_format == "html":
            (export_dir / f"{stem}.dclg").unlink(missing_ok=True)
    return target

def _page_images_dir(output_dir: Path | None, root: Path, index: int, name: str) -> Path:
    return page_images_dir(output_dir, root, index, safe_stem(name))


def _persist_cover(
    source_cache: Path,
    index: int,
    name: str,
    *,
    source_path: Path | None = None,
    image=None,
) -> Path | None:
    """Persist a small cover thumbnail next to sources without keeping PIL images in RAM."""

    target = source_cache / f"{index:04d}-{safe_stem(name)}.cover.jpg"
    if target.is_file():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    if source_path is not None:
        source_path = Path(source_path)
        if source_path.is_file():
            try:
                os.link(source_path, target)
                return target
            except OSError:
                try:
                    shutil.copyfile(source_path, target)
                    return target
                except OSError:
                    pass
    if image is not None:
        try:
            prepared = image.convert("RGB")
            prepared.thumbnail((1200, 1200))
            prepared.save(target, format="JPEG", quality=82, optimize=True)
            return target
        except OSError:
            return None
    return None


def _persist_source(
    source_cache: Path,
    root: Path,
    index: int,
    path: Path,
    name: str,
    *,
    session_root: Path | None = None,
) -> Path:
    """Keep uploaded source files for the PDF layer after the input/session folder closes."""

    path = Path(path)
    inside_temp = False
    try:
        path.resolve().relative_to(root.resolve())
        inside_temp = True
    except ValueError:
        pass
    if not inside_temp and session_root is not None:
        try:
            path.resolve().relative_to(Path(session_root).resolve())
            inside_temp = True
        except ValueError:
            pass
    if not inside_temp:
        return path
    target = source_cache / f"{index:04d}-{safe_stem(name)}{path.suffix.lower()}"
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file() or target.stat().st_size != path.stat().st_size:
        shutil.copyfile(path, target)
    return target


def queue_page_counts(paths: list[Path]) -> list[int]:
    """Upfront page inventory for the queue: document pages plus one per image."""

    counts: list[int] = []
    for path in paths:
        if Path(path).suffix.lower() in {".pdf", *DJVU_SUFFIXES}:
            try:
                count = int(page_count(Path(path)))
            except Exception:
                count = 1
            counts.append(max(1, count))
        else:
            counts.append(1)
    return counts


class QueueEta:
    """Queue ETA using the average speed of the last 50 processed pages."""

    WINDOW_PAGES = 50

    def __init__(self, page_counts: list[int]):
        self.page_counts = [max(1, int(count)) for count in page_counts]
        self.total_pages = sum(self.page_counts)
        self.finished_pages = 0
        self.observed_pages = 0
        self.started: float | None = None
        self.active_pages: dict[int, int] = {}
        self.file_progress: dict[int, int] = {}
        self.recorded_pages = 0
        self._completion_times: deque[float] = deque(maxlen=self.WINDOW_PAGES + 1)
        self._last_completion_time = 0.0
        self._paused_at: float | None = None
        self._paused_total = 0.0
        self._lock = threading.RLock()

    def start_file(self, index: int, now: float) -> None:
        with self._lock:
            if self.started is None:
                self.started = now
            self.active_pages.setdefault(index, self.file_progress.get(index, 0))

    def seed_progress(self, index: int, done: int) -> None:
        """Mark already checkpointed pages as done without counting their speed."""

        with self._lock:
            total = self.page_counts[index] if index < len(self.page_counts) else max(1, int(done))
            value = max(0, min(int(done), total))
            self.file_progress[index] = value
            self.active_pages[index] = value

    def pause(self, now: float | None = None) -> None:
        with self._lock:
            if self.started is not None and self._paused_at is None:
                self._paused_at = time.monotonic() if now is None else now

    def resume(self, now: float | None = None) -> None:
        with self._lock:
            if self._paused_at is not None:
                current = time.monotonic() if now is None else now
                self._paused_total += max(0.0, current - self._paused_at)
                self._paused_at = None

    def _active_elapsed_locked(self, now: float | None = None) -> float:
        if self.started is None:
            return 0.0
        if now is None:
            now = time.monotonic()
        end = self._paused_at if self._paused_at is not None else now
        return max(0.0, end - self.started - self._paused_total)

    def active_elapsed(self, now: float | None = None) -> float:
        with self._lock:
            return self._active_elapsed_locked(now)

    def _remaining_locked(self) -> int:
        return max(0, self.total_pages - self.finished_pages - sum(self.active_pages.values()))

    def pages_done(self) -> int:
        with self._lock:
            return max(0, min(self.total_pages, self.total_pages - self._remaining_locked()))

    def _rolling_speed_locked(self, now: float | None = None) -> float | None:
        if self.recorded_pages <= 0:
            return None
        elapsed = self._active_elapsed_locked(now)
        if elapsed <= 0:
            return None
        if self.recorded_pages <= self.WINDOW_PAGES:
            return self.recorded_pages / max(elapsed, 0.001)
        if len(self._completion_times) >= self.WINDOW_PAGES + 1:
            span = self._completion_times[-1] - self._completion_times[0]
            if span > 0.001:
                return self.WINDOW_PAGES / span
        return self.recorded_pages / max(elapsed, 0.001)

    def rolling_speed(self, now: float | None = None) -> float | None:
        with self._lock:
            return self._rolling_speed_locked(now)

    def _rolling_eta_locked(self, now: float | None = None) -> float | None:
        remaining = self._remaining_locked()
        if remaining == 0:
            return 0.0
        speed = self._rolling_speed_locked(now)
        if speed is None or speed <= 0:
            return None
        return remaining / speed

    def finish_file(self, index: int, *, counted: bool = True, now: float | None = None) -> float | None:
        with self._lock:
            self.active_pages.pop(index, None)
            pages = self.page_counts[index] if index < len(self.page_counts) else 1
            self.finished_pages += pages
            if counted:
                self.observed_pages += pages
            if self.recorded_pages > 0:
                return self._rolling_eta_locked(now)
            return self.eta(now=now)

    def page_progress(self, index: int, processed: int, now: float | None = None) -> float | None:
        """Record page completions and return ETA from the rolling average speed."""

        with self._lock:
            if now is None:
                now = time.monotonic()
            total = self.page_counts[index] if index < len(self.page_counts) else max(1, processed)
            done = max(0, min(int(processed), total))
            previous = self.file_progress.get(index, 0)
            if done < previous:
                done = previous
            if done > previous:
                delta = done - previous
                self.file_progress[index] = done
                self.recorded_pages += delta
                if self.started is None:
                    self.started = now
                completed_at = max(0.0, self._active_elapsed_locked(now))
                if completed_at > self._last_completion_time:
                    start = self._last_completion_time
                    span = completed_at - start
                    self._completion_times.extend(
                        start + span * step / delta for step in range(1, delta + 1)
                    )
                else:
                    self._completion_times.extend([completed_at] * delta)
                self._last_completion_time = max(self._last_completion_time, completed_at)
            self.active_pages[index] = done
            if self.started is None:
                self.started = now
            return self._rolling_eta_locked(now)

    def eta(
        self,
        *,
        current_index: int | None = None,
        processed: int = 0,
        now: float | None = None,
    ) -> float | None:
        with self._lock:
            remaining = self.total_pages - self.finished_pages
            observed = self.observed_pages
            if current_index is not None:
                total = self.page_counts[current_index] if current_index < len(self.page_counts) else max(1, processed)
                done = max(0, min(int(processed), total))
                remaining -= done
                observed += done
            remaining = max(0, remaining)
            if remaining == 0:
                return 0.0
            if self.started is None or observed <= 0:
                return None
            elapsed = max(self._active_elapsed_locked(now), 0.001)
            return remaining * elapsed / observed


def _queue_progress_fields(queue: QueueEta, now: float | None = None) -> dict:
    if now is None:
        now = time.monotonic()
    speed = queue.rolling_speed(now)
    return {
        "queue_elapsed_seconds": round(queue.active_elapsed(now), 3),
        "queue_pages_per_second": None if speed is None else round(speed, 3),
        "queue_pages_done": queue.pages_done(),
        "queue_pages_total": queue.total_pages,
    }


def _serialized_progress(progress: Callable[[dict], None] | None):
    """Keep progress callbacks from concurrent workers from interleaving."""

    if progress is None:
        return None
    lock = threading.Lock()

    def emit(event: dict) -> None:
        with lock:
            progress(event)

    return emit


def _missed_export_document(document: dict, session):
    """Resolve a lazy document when its checkpoint still has missed pages."""

    export_doc = document["export"]
    if getattr(export_doc, "is_deferred", False):
        stored_missed = session.missed_pages(document["index"]) if session is not None else None
        if not stored_missed:
            return None
        export_doc = export_doc.resolve()
        document["export"] = export_doc
    return export_doc


def _has_retryable_missed_pages(documents: list[dict], session) -> bool:
    for document in documents:
        export_doc = _missed_export_document(document, session)
        if export_doc is not None and retryable_missed_pages(export_doc):
            return True
    return False


def _save_missed_repair(
    document: dict,
    export_doc,
    repaired: int,
    *,
    session,
    output_dir: Path | None,
) -> None:
    if not repaired or session is None:
        return
    name = document["name"]
    index = document["index"]
    clean_ocr = raw_html(export_doc)
    if export_doc.markdown_pages is not None and not export_doc.pages:
        session.save_markdown(index, name, export_doc.markdown_pages, complete=True)
        saved_html = session.save(
            index,
            name,
            clean_ocr,
            pages=len(export_doc.markdown_pages),
            complete=True,
        )
    else:
        saved_html = session.save_blocks(
            index,
            name,
            [blocks for _image, blocks in export_doc.pages],
            complete=True,
            html=clean_ocr,
        )
    session.set_missed_pages(index, missed_page_numbers(export_doc))
    _publish_clean_html(output_dir, name, saved_html)


def _repair_missed_once(
    document: dict,
    export_doc,
    retryable: list[int],
    *,
    config: RunConfig,
    adapter,
    runtime,
    session,
    output_dir: Path | None,
    root: Path,
    progress: Callable[[dict], None] | None,
    check_cancel: Callable[[], None],
    should_pause: Callable[[], bool] | None,
    round_number: int,
    rounds: int,
    fallback: bool = False,
) -> int:
    index = document["index"]
    name = document["name"]
    model_name = adapter.label_for(adapter.model_for(config))
    if progress:
        event = {
            "type": "missed-pages",
            "stage": (
                f"Ponawiam OCR pominiętych stron ({model_name}, model zapasowy)"
                if fallback
                else f"Ponawiam OCR pominiętych stron ({round_number}/{rounds})"
            ),
            "stage_key": "progress.missed_pages_fallback" if fallback else "progress.missed_pages",
            "index": index,
            "name": name,
            "round": round_number,
            "rounds": rounds,
            "pages": [number + 1 for number in retryable],
            "total": len(retryable),
        }
        if fallback:
            event["engine"] = adapter.key
            event["model"] = model_name
        progress(event)
    if session is not None:
        session.log(
            "missed-fallback" if fallback else "missed-ocr",
            (
                f"ponawiam OCR pominiętych stron modelem zapasowym {model_name} ({round_number}/{rounds})"
                if fallback
                else f"ponawiam OCR pominiętych stron (próba {round_number}/{rounds})"
            ),
            file=name,
            index=index,
            pages=[number + 1 for number in retryable],
        )

    def report(processed, total, elapsed, speed, eta, index=index, name=name):
        if not progress:
            return
        payload = {
            "type": "page-progress",
            "index": index,
            "name": name,
            "processed_pages": processed,
            "total_pages": total,
            "elapsed_seconds": round(elapsed, 3),
            "pages_per_second": round(speed, 3),
            "eta_seconds": round(eta, 3),
            "queue_eta_seconds": round(eta, 3),
        }
        if fallback:
            payload["engine"] = adapter.key
        progress(payload)

    ctx = engines.FileContext(
        name=name,
        path=Path(document["path"]),
        index=index,
        config=config,
        runtime=runtime,
        session=session,
        progress=progress,
        report=report,
        check_cancel=check_cancel,
        should_pause=should_pause,
        ensure_server=runtime.ensure_server,
        pages_dir=_page_images_dir(output_dir, root, index, name),
        render_dpi=adapter.render_dpi(config.dpi),
    )
    repaired = adapter.repair_missed_pages(ctx, export_doc, retryable)
    if repaired:
        _save_missed_repair(
            document,
            export_doc,
            repaired,
            session=session,
            output_dir=output_dir,
        )
        if session is not None:
            session.log(
                "missed-fallback-done" if fallback else "missed-done",
                f"uzupełniono {repaired} stron" + (f" ({model_name})" if fallback else ""),
                file=name,
                index=index,
            )
        if progress:
            progress(
                {
                    "type": "missed-repaired",
                    "index": index,
                    "name": name,
                    "repaired": repaired,
                    "remaining": len(missed_page_numbers(export_doc)),
                }
            )
    return repaired


def _retry_missed_pages(
    documents: list[dict],
    *,
    config: RunConfig,
    adapter,
    runtime,
    session,
    output_dir: Path | None,
    root: Path,
    progress: Callable[[dict], None] | None,
    check_cancel: Callable[[], None],
    should_pause: Callable[[], bool] | None,
) -> None:
    """Best-effort extra OCR passes over pages that were left empty."""

    if not config.force_missed_ocr:
        return
    if getattr(adapter, "repairs_missed", False):
        for document in documents:
            export_doc = _missed_export_document(document, session)
            if export_doc is None:
                continue
            for round_number in range(1, MISSED_OCR_LOOPS + 1):
                retryable = retryable_missed_pages(export_doc)
                if not retryable:
                    break
                try:
                    _repair_missed_once(
                        document,
                        export_doc,
                        retryable,
                        config=config,
                        adapter=adapter,
                        runtime=runtime,
                        session=session,
                        output_dir=output_dir,
                        root=root,
                        progress=progress,
                        check_cancel=check_cancel,
                        should_pause=should_pause,
                        round_number=round_number,
                        rounds=MISSED_OCR_LOOPS,
                    )
                except (PipelineCancelled, PipelinePaused):
                    raise
                except Exception as error:  # noqa: BLE001 - retrying is best effort
                    if session is not None:
                        session.log(
                            "missed-skip",
                            f"pominięto ponowienie OCR: {error}",
                            file=document["name"],
                            index=document["index"],
                        )
                    if progress:
                        progress({"type": "flow-warning", "message": str(error)})
                    break

    if not getattr(config, "fallback_ocr", False):
        return
    seen = {adapter.key}
    for engine_key in (
        getattr(config, "fallback_engine_2", "chandra"),
        getattr(config, "fallback_engine_3", "pleias"),
    ):
        if not engine_key or engine_key in seen:
            continue
        seen.add(engine_key)
        if not _has_retryable_missed_pages(documents, session):
            break
        try:
            fallback_adapter = engines.get(engine_key)
        except PipelineError as error:
            if progress:
                progress({"type": "flow-warning", "message": str(error)})
            continue
        if not getattr(fallback_adapter, "repairs_missed", False):
            continue
        fallback_config = config.replace(
            engine=engine_key,
            model=fallback_adapter.default_model,
            parallel=1,
            force_missed_ocr=False,
        )
        runtime_fallback = None
        try:
            with managed_local_server(fallback_config, progress=progress):
                fallback_adapter.preflight(fallback_config)
                runtime_fallback = fallback_adapter.open(fallback_config, progress=progress)
                try:
                    runtime_fallback.before_file()
                    for document in documents:
                        check_cancel()
                        if should_pause is not None and should_pause():
                            raise PipelinePaused()
                        export_doc = _missed_export_document(document, session)
                        if export_doc is None:
                            continue
                        retryable = retryable_missed_pages(export_doc)
                        if not retryable:
                            continue
                        _repair_missed_once(
                            document,
                            export_doc,
                            retryable,
                            config=fallback_config,
                            adapter=fallback_adapter,
                            runtime=runtime_fallback,
                            session=session,
                            output_dir=output_dir,
                            root=root,
                            progress=progress,
                            check_cancel=check_cancel,
                            should_pause=should_pause,
                            round_number=1,
                            rounds=1,
                            fallback=True,
                        )
                finally:
                    runtime_fallback.close()
        except (PipelineCancelled, PipelinePaused):
            raise
        except Exception as error:  # noqa: BLE001 - fallback is best effort
            if session is not None:
                session.log(
                    "missed-fallback-skip",
                    f"pominięto model zapasowy {engine_key}: {error}",
                )
            if progress:
                progress({"type": "flow-warning", "message": f"{engine_key}: {error}"})
            continue

def _ocr_uploads(
    config: RunConfig,
    uploads: list[tuple[str, bytes | Path]],
    *,
    retain_exports: Callable[[list[ExportDocument]], None] | None = None,
    progress: Callable[[dict], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    should_pause: Callable[[], bool] | None = None,
) -> dict:
    ocr_url = config.ocr_url
    dpi = config.dpi
    output_format = config.output_format
    output_dir = config.output_dir
    filename = config.filename
    batch = config.batch
    engine = config.engine
    adapter = engines.get(engine)
    model = adapter.model_for(config)
    pandoc_chunk_pages = config.pandoc_chunk_pages
    webp_images = config.webp_images
    two_bit_images = bool(getattr(config, "two_bit_images", False))
    two_bit_cover = bool(getattr(config, "two_bit_cover", False))
    need_cover = output_format == "epub"
    grounding = config.grounding
    fix_flow = config.fix_flow
    metadata = config.metadata
    keep_ocr_formats = config.keep_ocr_formats
    fixes = config.fixes
    resume = config.resume
    repair_empty = config.repair_empty
    auto_edit = config.auto_edit
    auto_export = config.auto_export
    full_workflow = bool(getattr(config, "full_workflow", False))

    from .server import _natural_key

    progress = _serialized_progress(progress)
    adapter.preflight(config)
    runtime = adapter.open(config, progress=progress)

    documents = []
    errors = []
    session = None
    resuming = False
    if output_dir is not None:
        from .session import OcrSession

        if resume:
            session = OcrSession.find(output_dir)
        if session is None:
            session = OcrSession(
                output_dir,
                source=filename,
                engine=engine,
                dpi=dpi,
                full_workflow=full_workflow,
            )
            session.start()
        else:
            resuming = True
            if full_workflow:
                session.mark_full_workflow()
            saved_progress = session.progress()
            session.log(
                "resume",
                "wznawiam przerwaną sesję OCR",
                files=saved_progress["total_files"],
                total_pages=saved_progress["total_pages"],
                completed_pages=saved_progress["completed_pages"],
            )
        if not resuming:
            shutil.rmtree(pages_root(output_dir), ignore_errors=True)
            shutil.rmtree(sources_root(output_dir), ignore_errors=True)
            ordered = sorted(uploads, key=lambda item: _natural_key(item[0]))
            for input_index, (input_name, input_data) in enumerate(ordered):
                session.add_input(input_index, input_name, input_data)
        session.log("start", "start OCR", engine=engine, dpi=dpi, files=len(session.files))

    def check_cancel():
        if should_stop is not None and should_stop():
            raise PipelineCancelled(code=CANCELLED)

    def finish_session():
        if session is not None and not errors:
            session.finish()

    paused = False
    queue = None
    try:
        with TemporaryDirectory(prefix="skanllm-inputs-") as directory:
            root = Path(directory)
            source_cache = (
                sources_root(output_dir)
                if output_dir is not None
                else DOWNLOAD_ROOT / f"sources-{secrets.token_hex(8)}"
            )
            planned = session.planned_documents() if resuming and session is not None else None
            restored_sources = session.input_sources() if resuming and session is not None and planned else []
            if planned and restored_sources and len(restored_sources) == len(planned):
                paths = [path for _name, path in restored_sources]
                names = [str(document["name"]) for document in planned]
                page_counts = [max(1, int(document["total_pages"])) for document in planned]
            else:
                if resuming and session is not None:
                    legacy = session.inputs()
                    if legacy:
                        uploads = legacy
                sources, source_names = _prepare_inputs(uploads, root)
                order = sorted(range(len(sources)), key=lambda item: _natural_key(source_names[item]))
                paths = [sources[item] for item in order]
                names = [source_names[item] for item in order]
                page_counts = queue_page_counts(paths)
                if session is not None:
                    session.plan(
                        [
                            {"index": index, "name": names[index], "total_pages": page_counts[index]}
                            for index in range(len(paths))
                        ]
                    )
            queue = QueueEta(page_counts)
            if not batch and len(paths) > AUTO_BATCH_FILES:
                batch = True
                if session is not None:
                    session.log("batch", "auto batch dla dużej kolejki", files=len(paths))
                if progress:
                    progress({"type": "output-stage", "stage": "Duża kolejka: tryb batch", "stage_key": "progress.auto_batch"})
            if progress:
                progress(
                    {
                        "type": "start",
                        "total": len(paths),
                        "files": names,
                        "engine": engine,
                        "total_pages": queue.total_pages,
                        "queue_elapsed_seconds": 0.0,
                        "queue_pages_per_second": None,
                        "queue_pages_done": 0,
                        "queue_pages_total": queue.total_pages,
                    }
                )
            def finalize_document(index: int, path: Path, name: str, markdown: str, export_doc: ExportDocument, render_dpi: int) -> Path:
                if export_doc.metadata is None:
                    export_doc.metadata = DocumentMetadata(title=Path(name).stem, language=system_language())
                if not need_cover:
                    export_doc.cover = None
                    export_doc.cover_path = None
                elif batch and export_doc.cover is not None:
                    thumbnail = export_doc.cover.copy()
                    thumbnail.thumbnail((800, 800))
                    export_doc.cover = thumbnail
                persisted = _persist_source(source_cache, root, index, path, name, session_root=session.root if session is not None else None)
                export_doc.source = persisted
                export_doc.source_dpi = render_dpi
                export_doc.raw_text_pages = document_raw_text_pages(export_doc)
                if session is not None:
                    clean_ocr = raw_html(export_doc)
                    if export_doc.pages:
                        saved_html = session.save_blocks(index, name, [blocks for _, blocks in export_doc.pages], complete=True, html=clean_ocr)
                    else:
                        session.save_markdown(index, name, export_doc.markdown_pages or [], complete=True)
                        saved_html = session.save(index, name, clean_ocr, pages=len(export_doc.markdown_pages or []), complete=True)
                    _publish_clean_html(output_dir, name, saved_html)
                    cover_path = None
                    if need_cover and export_doc.cover is not None:
                        session.save_cover(index, export_doc.cover)
                        cover_path = _persist_cover(
                            source_cache,
                            index,
                            name,
                            source_path=session.cover_path(index),
                        )
                    elif need_cover and export_doc.pages and export_doc.pages[0][0] is not None:
                        session.save_cover(index, export_doc.pages[0][0])
                        cover_path = _persist_cover(
                            source_cache,
                            index,
                            name,
                            source_path=session.cover_path(index),
                        )
                    elif need_cover and export_doc.cover_path is not None:
                        cover_path = _persist_cover(
                            source_cache,
                            index,
                            name,
                            source_path=Path(export_doc.cover_path),
                        )
                    if cover_path is not None:
                        export_doc.cover = None
                        export_doc.cover_path = cover_path
                    session.set_missed_pages(index, missed_page_numbers(export_doc))
                    session.log("file-done", "plik rozpoznany", file=name, index=index, pages=len(export_doc.pages) or len(export_doc.markdown_pages or []))
                entry = {
                    "index": index,
                    "name": name,
                    "markdown": markdown,
                    "export": export_doc,
                    "path": persisted,
                }
                if batch and export_doc.pages:
                    entry["images_stripped"] = True
                    export_doc.pages = [(None, blocks) for _, blocks in export_doc.pages]
                documents.append(entry)
                return persisted

            def lazy_completed_document(index: int, path: Path, name: str) -> LazyExportDocument:
                session_ref = session
                entry_snapshot = session_ref.snapshot(index) if session_ref is not None else {}
                render_dpi = adapter.render_dpi(dpi)

                def load() -> ExportDocument:
                    if session_ref is None:
                        return ExportDocument(name, [], metadata=metadata or DocumentMetadata(title=Path(name).stem, language=system_language()))
                    read_root = session_ref.read_root()
                    source_path = session_ref.input_source_entry(entry_snapshot, root=read_root)
                    if source_path is None or not source_path.is_file():
                        source_path = path
                    cover_target = None
                    if need_cover:
                        cover_source = session_ref.cover_path_entry(entry_snapshot)
                        cover_target = _persist_cover(
                            source_cache,
                            index,
                            name,
                            source_path=cover_source,
                        )
                    pages = session_ref.load_blocks_entry(entry_snapshot)
                    markdown_pages = session_ref.load_markdown_entry(entry_snapshot)
                    persisted = _persist_source(
                        source_cache,
                        root,
                        index,
                        source_path,
                        name,
                        session_root=read_root,
                    )
                    if markdown_pages:
                        doc = ExportDocument(
                            name,
                            [],
                            markdown_pages=markdown_pages,
                            cover_path=cover_target,
                            pdf_toc=pdf_toc(source_path),
                            source=persisted,
                            source_dpi=render_dpi,
                        )
                    else:
                        doc = ExportDocument(
                            name,
                            [(None, page) for page in pages],
                            layout=False,
                            cover_path=cover_target,
                            pdf_toc=pdf_toc(source_path),
                            source=persisted,
                            source_dpi=render_dpi,
                        )
                    doc.metadata = metadata or DocumentMetadata(title=Path(name).stem, language=system_language())
                    doc.raw_text_pages = document_raw_text_pages(doc)
                    return doc

                return LazyExportDocument(
                    load,
                    name,
                    metadata=metadata or DocumentMetadata(title=Path(name).stem, language=system_language()),
                )

            def process_file(index: int, path: Path) -> dict:
                try:
                    check_cancel()
                except PipelineCancelled:
                    return {"status": "cancelled", "index": index}
                if should_pause is not None and should_pause():
                    return {"status": "paused", "index": index}
                name = names[index]
                pages_dir = _page_images_dir(output_dir, root, index, name)
                if session is not None:
                    saved = session.entry(index)
                    if saved and saved.get("complete"):
                        if progress:
                            progress({"type": "file-loading", "index": index, "name": name})
                        export_doc = lazy_completed_document(index, path, name)
                        saved_html = session.entry(index) or {}
                        html_name = str(saved_html.get("html", "") or "")
                        if html_name:
                            _publish_clean_html(output_dir, name, session.read_root() / html_name)
                        source_path = session.input_source_entry(saved, root=session.read_root()) or path
                        documents.append(
                            {
                                "index": index,
                                "name": name,
                                "markdown": "",
                                "export": export_doc,
                                "path": source_path,
                            }
                        )
                        session.log("file-skip", "plik już rozpoznany", file=name, index=index)
                        now = time.monotonic()
                        queue_eta_value = queue.finish_file(index, counted=False, now=now)
                        if progress:
                            progress(
                                {
                                    "type": "file-done",
                                    "index": index,
                                    "name": name,
                                    "stage": "ocr",
                                    "queue_eta_seconds": None
                                    if queue_eta_value is None
                                    else round(queue_eta_value, 3),
                                    **_queue_progress_fields(queue, now=now),
                                }
                            )
                        return {"status": "done", "index": index}
                if session is not None:
                    done_before = session.pages_done(index)
                    if done_before:
                        queue.seed_progress(index, done_before)
                if progress:
                    progress({"type": "file-start", "index": index, "name": name})
                if session is not None:
                    session.log("file-start", "start pliku", file=name, index=index)
                    session.mark_status(index, "in_progress")
                try:
                    render_dpi = adapter.render_dpi(dpi)
                    file_started = time.monotonic()
                    queue.start_file(index, file_started)

                    def report(processed, total, elapsed, speed, eta, index=index, name=name):
                        now = time.monotonic()
                        queue_eta_value = queue.page_progress(index, processed, now=now)
                        if progress:
                            queue_fields = _queue_progress_fields(queue, now=now)
                            queue_speed = queue_fields["queue_pages_per_second"]
                            queue_eta = None if queue_eta_value is None else round(queue_eta_value, 3)
                            progress(
                                {
                                    "type": "page-progress",
                                    "index": index,
                                    "name": name,
                                    "processed_pages": processed,
                                    "total_pages": total,
                                    "elapsed_seconds": round(elapsed, 3),
                                    "pages_per_second": round(speed, 3) if queue_speed is None else queue_speed,
                                    "eta_seconds": round(eta, 3) if queue_eta is None else queue_eta,
                                    "queue_eta_seconds": queue_eta,
                                    **queue_fields,
                                }
                            )

                    ctx = engines.FileContext(
                        name=name,
                        path=path,
                        index=index,
                        config=config,
                        runtime=runtime,
                        session=session,
                        progress=progress,
                        report=report,
                        check_cancel=check_cancel,
                        should_pause=should_pause,
                        ensure_server=runtime.ensure_server,
                        pages_dir=pages_dir,
                        render_dpi=render_dpi,
                    )
                    markdown, export_doc = adapter.recognize_file(ctx)
                    finalize_document(index, path, name, markdown, export_doc, render_dpi)
                    now = time.monotonic()
                    queue_eta_value = queue.finish_file(index, now=now)
                    if progress:
                        progress(
                            {
                                "type": "file-done",
                                "index": index,
                                "name": name,
                                "stage": "ocr",
                                "queue_eta_seconds": None
                                if queue_eta_value is None
                                else round(queue_eta_value, 3),
                                **_queue_progress_fields(queue, now=now),
                            }
                        )
                    return {"status": "done", "index": index}
                except PipelinePaused:
                    if session is not None:
                        session.log("pause", "wstrzymano kolejkę", file=name, index=index)
                    return {"status": "paused", "index": index}
                except PipelineCancelled:
                    return {"status": "cancelled", "index": index}
                except Exception as error:
                    if session is not None:
                        session.log_error(f"plik nie został rozpoznany: {name}", error, file=name, index=index)
                        session.mark_status(index, "error", error=error)
                    now = time.monotonic()
                    queue_eta_value = queue.finish_file(index, counted=False, now=now)
                    if progress:
                        progress(
                            {
                                "type": "file-error",
                                "index": index,
                                "name": name,
                                "error": str(error),
                                "queue_eta_seconds": None
                                if queue_eta_value is None
                                else round(queue_eta_value, 3),
                                **_queue_progress_fields(queue, now=now),
                            }
                        )
                    return {"status": "error", "index": index, "message": f"{name}: {error}"}

            def run_page_queue(active_indices: list[int]) -> bool:
                if not active_indices:
                    return False
                render_dpi = adapter.render_dpi(dpi)
                mode = adapter.page_output(config)
                parallel = max(1, int(config.parallel))
                states: dict[int, dict] = {}
                for index in active_indices:
                    name = names[index]
                    path = paths[index]
                    total = page_counts[index]
                    done_initial = 0
                    existing: list[PageResult] = []
                    if session is not None:
                        done_initial = max(0, min(session.pages_done(index), total))
                        if mode == "blocks":
                            loaded = session.load_blocks(index)
                            if done_initial and loaded and adapter.repairs_empty and all(not page for page in loaded[:done_initial]):
                                session.save_blocks(index, name, [], complete=False)
                                session.log("resume-reset", "checkpoint miał same puste strony, rozpoznaję od nowa", file=name, index=index)
                                done_initial = 0
                                loaded = []
                            done_initial = min(done_initial, len(loaded))
                            for page_blocks in loaded[:done_initial]:
                                page_markdown = blocks_to_markdown(page_blocks) if adapter.page_blocks_use_markdown else None
                                existing.append(PageResult(blocks=page_blocks, markdown=page_markdown))
                        else:
                            loaded_markdown = session.load_markdown(index)
                            if done_initial and all(not str(page or "").strip() for page in loaded_markdown[:done_initial]):
                                session.save_markdown(index, name, [], complete=False)
                                session.log("resume-reset", "checkpoint miał same puste strony, rozpoznaję od nowa", file=name, index=index)
                                done_initial = 0
                                loaded_markdown = []
                            done_initial = min(done_initial, len(loaded_markdown))
                            existing = [PageResult(markdown=str(page or "")) for page in loaded_markdown[:done_initial]]
                    if session is not None and session.pages_done(index) != done_initial:
                        if mode == "blocks":
                            session.save_blocks(
                                index,
                                name,
                                [item.blocks if item.blocks is not None else [] for item in existing],
                                complete=False,
                            )
                        else:
                            session.save_markdown(
                                index,
                                name,
                                [item.markdown or "" for item in existing],
                                complete=False,
                            )
                    states[index] = {
                        "index": index,
                        "name": name,
                        "path": path,
                        "pages_dir": _page_images_dir(output_dir, root, index, name),
                        "render_dpi": render_dpi,
                        "total": total,
                        "mode": mode,
                        "done_initial": done_initial,
                        "next_page": done_initial,
                        "completed": done_initial,
                        "results": existing + [None] * max(0, total - len(existing)),
                        "pending": {},
                        "started": False,
                        "started_at": None,
                        "cover": None,
                        "failed": False,
                        "finalized": False,
                    }
                    if done_initial:
                        queue.seed_progress(index, done_initial)

                def start_state(state: dict) -> None:
                    if state["started"]:
                        return
                    state["started"] = True
                    now = time.monotonic()
                    state["started_at"] = now
                    index = state["index"]
                    name = state["name"]
                    queue.start_file(index, now)
                    if progress:
                        progress({"type": "file-start", "index": index, "name": name})
                        progress({"type": "file-pages", "index": index, "name": name, "pages": state["total"]})
                    if session is not None:
                        session.log("file-start", "start pliku", file=name, index=index)
                        session.mark_status(index, "in_progress")

                def emit_page_progress(state: dict, now: float) -> None:
                    index = state["index"]
                    processed = state["completed"]
                    queue_eta_value = queue.page_progress(index, processed, now=now)
                    if not progress:
                        return
                    elapsed = max(now - (state["started_at"] or now), 0.001)
                    new_done = max(0, processed - state["done_initial"])
                    speed = new_done / elapsed if new_done else 0.0
                    eta = (state["total"] - processed) / speed if speed else 0.0
                    queue_fields = _queue_progress_fields(queue, now=now)
                    queue_speed = queue_fields["queue_pages_per_second"]
                    queue_eta = None if queue_eta_value is None else round(queue_eta_value, 3)
                    progress(
                        {
                            "type": "page-progress",
                            "index": index,
                            "name": state["name"],
                            "processed_pages": processed,
                            "total_pages": state["total"],
                            "elapsed_seconds": round(elapsed, 3),
                            "pages_per_second": round(speed, 3) if queue_speed is None else queue_speed,
                            "eta_seconds": round(eta, 3) if queue_eta is None else queue_eta,
                            "queue_eta_seconds": queue_eta,
                            **queue_fields,
                        }
                    )

                errors_local: list[tuple[int, str]] = []

                def fail_state(index: int, state: dict, error: Exception) -> None:
                    if state["failed"] or state["finalized"]:
                        return
                    state["failed"] = True
                    state["results"] = []
                    state["pending"].clear()
                    state["cover"] = None
                    if session is not None:
                        session.log_error(f"plik nie został rozpoznany: {state['name']}", error, file=state["name"], index=index)
                        session.mark_status(index, "error", error=error)
                    now = time.monotonic()
                    queue_eta_value = queue.finish_file(index, counted=False, now=now)
                    errors_local.append((index, f"{state['name']}: {error}"))
                    if progress:
                        progress(
                            {
                                "type": "file-error",
                                "index": index,
                                "name": state["name"],
                                "error": str(error),
                                "queue_eta_seconds": None
                                if queue_eta_value is None
                                else round(queue_eta_value, 3),
                                **_queue_progress_fields(queue, now=now),
                            }
                        )

                def finalize_state(state: dict) -> None:
                    if state["finalized"] or state["failed"]:
                        return
                    index = state["index"]
                    name = state["name"]
                    path = state["path"]
                    total = state["total"]
                    results = state["results"]
                    cover = state["cover"] if need_cover else None
                    cover_path = None
                    if need_cover and cover is None and session is not None:
                        cover_path = session.cover_path(index)
                    if need_cover and cover is None and cover_path is None and total:
                        try:
                            cover = adapter.load_page(path, state["render_dpi"], 0)
                        except Exception:
                            cover = None
                    if state["mode"] == "blocks":
                        blocks_pages = [r.blocks if r is not None and r.blocks is not None else [] for r in results]
                        if adapter.page_blocks_use_markdown:
                            page_markdown = [
                                r.markdown
                                if r is not None and r.markdown is not None
                                else blocks_to_markdown(r.blocks if r is not None and r.blocks else [])
                                for r in results
                            ]
                            markdown = text_pages_to_markdown(name, page_markdown)
                            export_doc = ExportDocument(
                                name,
                                [(None, blocks) for blocks in blocks_pages],
                                layout=False,
                                cover=cover,
                                cover_path=cover_path,
                                pdf_toc=pdf_toc(path),
                                source=path,
                                source_dpi=state["render_dpi"],
                            )
                        else:
                            markdown = document_to_markdown(name, blocks_pages)
                            page_images = None
                            if adapter.page_previews:
                                paths_list: list[Path] = []
                                all_present = True
                                for number in range(total):
                                    preview = state["pages_dir"] / f"page-{number + 1:04d}.jpg"
                                    if not preview.is_file():
                                        try:
                                            image = adapter.load_page(path, state["render_dpi"], number)
                                        except Exception:
                                            image = None
                                        if image is not None:
                                            state["pages_dir"].mkdir(parents=True, exist_ok=True)
                                            thumb = image.copy()
                                            thumb.thumbnail(PAGE_PREVIEW_SIZE, Image.Resampling.LANCZOS)
                                            thumb.save(preview, "JPEG", quality=PAGE_PREVIEW_QUALITY, optimize=True)
                                    if preview.is_file():
                                        paths_list.append(preview)
                                    else:
                                        all_present = False
                                page_images = paths_list if paths_list and all_present else None
                            export_doc = ExportDocument(
                                name,
                                [(None, blocks) for blocks in blocks_pages],
                                page_images=page_images,
                                layout=True,
                                cover=cover,
                                cover_path=cover_path,
                                pdf_toc=pdf_toc(path),
                                source=path,
                                source_dpi=state["render_dpi"],
                            )
                    else:
                        markdown_pages = [r.markdown if r is not None and r.markdown is not None else "" for r in results]
                        markdown = text_pages_to_markdown(name, markdown_pages)
                        export_doc = ExportDocument(
                            name,
                            [],
                            markdown_pages=markdown_pages,
                            cover=cover,
                            cover_path=cover_path,
                            pdf_toc=pdf_toc(path),
                            source=path,
                            source_dpi=state["render_dpi"],
                        )
                    finalize_document(index, path, name, markdown, export_doc, state["render_dpi"])
                    state["finalized"] = True
                    state["results"] = []
                    state["cover"] = None
                    now = time.monotonic()
                    queue_eta_value = queue.finish_file(index, now=now)
                    if progress:
                        progress(
                            {
                                "type": "file-done",
                                "index": index,
                                "name": name,
                                "stage": "ocr",
                                "queue_eta_seconds": None
                                if queue_eta_value is None
                                else round(queue_eta_value, 3),
                                **_queue_progress_fields(queue, now=now),
                            }
                        )

                def run_page_job(index: int, page: int):
                    state = states[index]
                    check_cancel()
                    if should_pause is not None and should_pause():
                        raise PipelinePaused()
                    image = adapter.load_page(state["path"], state["render_dpi"], page)
                    if image is None:
                        empty = PageResult(blocks=[] if state["mode"] == "blocks" else None, markdown="" if state["mode"] == "markdown" else None)
                        return empty, None
                    if adapter.page_previews:
                        state["pages_dir"].mkdir(parents=True, exist_ok=True)
                        preview = image.copy()
                        preview.thumbnail(PAGE_PREVIEW_SIZE, Image.Resampling.LANCZOS)
                        preview.save(
                            state["pages_dir"] / f"page-{page + 1:04d}.jpg",
                            "JPEG",
                            quality=PAGE_PREVIEW_QUALITY,
                            optimize=True,
                        )
                    if should_pause is not None and should_pause():
                        raise PipelinePaused()
                    page_ctx = PageContext(
                        name=state["name"],
                        path=state["path"],
                        index=index,
                        page=page,
                        config=config,
                        runtime=runtime,
                        image=image,
                        check_cancel=check_cancel,
                        ensure_server=runtime.ensure_server,
                        should_pause=should_pause,
                    )
                    attempts = 0
                    while True:
                        try:
                            result = adapter.recognize_page(page_ctx)
                            break
                        except OcrUnavailable:
                            if attempts >= 1:
                                raise
                            attempts += 1
                            runtime.ensure_server(force=True)
                    return result, image if page == 0 and need_cover else None

                for index in active_indices:
                    state = states[index]
                    if state["next_page"] >= state["total"]:
                        start_state(state)
                        try:
                            finalize_state(state)
                        except Exception as error:
                            fail_state(index, state, error)

                def page_jobs():
                    for index in active_indices:
                        state = states[index]
                        if state["failed"] or state["finalized"]:
                            continue
                        for page in range(state["next_page"], state["total"]):
                            yield index, page

                jobs = iter(page_jobs())
                window: deque[tuple[int, int]] = deque()
                in_flight: dict = {}
                paused_queue = False
                cancelled_queue = False

                def fill_window() -> None:
                    while len(window) + len(in_flight) < PAGE_PREFETCH_PAGES:
                        try:
                            window.append(next(jobs))
                        except StopIteration:
                            break

                def submit_ready() -> None:
                    while len(in_flight) < parallel and window:
                        index, page = window.popleft()
                        state = states[index]
                        if state["failed"] or state["finalized"]:
                            continue
                        start_state(state)
                        in_flight[executor.submit(run_page_job, index, page)] = (index, page)

                check_cancel()
                if should_pause is not None and should_pause():
                    paused_queue = True
                else:
                    executor = ThreadPoolExecutor(max_workers=parallel)
                    try:
                        fill_window()
                        submit_ready()
                        while in_flight:
                            done, _ = wait(list(in_flight), return_when=FIRST_COMPLETED)
                            for future in done:
                                index, page = in_flight.pop(future)
                                state = states[index]
                                try:
                                    outcome = future.result()
                                except PipelinePaused:
                                    paused_queue = True
                                    continue
                                except PipelineCancelled:
                                    cancelled_queue = True
                                    continue
                                except Exception as error:
                                    fail_state(index, state, error)
                                    continue
                                if state["failed"] or state["finalized"]:
                                    continue
                                result, cover = outcome
                                if cover is not None and state["cover"] is None:
                                    state["cover"] = cover
                                state["pending"][page] = result
                                state["results"][page] = result
                                state["completed"] += 1
                                new_pages: list[PageResult] = []
                                while state["next_page"] in state["pending"]:
                                    new_pages.append(state["pending"].pop(state["next_page"]))
                                    state["next_page"] += 1
                                if new_pages and session is not None:
                                    if state["mode"] == "blocks":
                                        session.append_blocks(
                                            index,
                                            state["name"],
                                            [item.blocks if item is not None and item.blocks is not None else [] for item in new_pages],
                                        )
                                    else:
                                        session.append_markdown(
                                            index,
                                            state["name"],
                                            [item.markdown if item is not None and item.markdown is not None else "" for item in new_pages],
                                        )
                                emit_page_progress(state, time.monotonic())
                                if state["next_page"] >= state["total"] and all(
                                    item is not None for item in state["results"][: state["total"]]
                                ):
                                    try:
                                        finalize_state(state)
                                    except Exception as error:
                                        fail_state(index, state, error)
                            try:
                                check_cancel()
                            except PipelineCancelled:
                                cancelled_queue = True
                            if cancelled_queue or paused_queue or (should_pause is not None and should_pause()):
                                if should_pause is not None and should_pause():
                                    paused_queue = True
                                window.clear()
                                continue
                            fill_window()
                            submit_ready()
                    finally:
                        for future in in_flight:
                            future.cancel()
                        executor.shutdown(wait=True, cancel_futures=True)
                for index, message in sorted(errors_local):
                    errors.append(message)
                if cancelled_queue:
                    raise PipelineCancelled(code=CANCELLED)
                return paused_queue

            parallel = max(1, int(config.parallel))
            if getattr(adapter, "page_parallel", False) and parallel > 1:
                complete_indices: list[int] = []
                active_indices: list[int] = []
                for index in range(len(paths)):
                    saved = session.entry(index) if session is not None else None
                    if saved and saved.get("complete"):
                        complete_indices.append(index)
                    else:
                        active_indices.append(index)
                if should_pause is not None and should_pause():
                    paused = True
                    if session is not None:
                        session.log("pause", "wstrzymano kolejkę", files=len(paths))
                else:
                    runtime.before_file()
                    for index in complete_indices:
                        check_cancel()
                        if should_pause is not None and should_pause():
                            paused = True
                            break
                        result = process_file(index, paths[index])
                        status = result.get("status")
                        if status == "error":
                            errors.append(str(result.get("message") or ""))
                        elif status == "cancelled":
                            raise PipelineCancelled(code=CANCELLED)
                        elif status == "paused":
                            paused = True
                            break
                    if not paused and active_indices:
                        if run_page_queue(active_indices):
                            paused = True
                            if session is not None:
                                session.log("pause", "wstrzymano kolejkę", files=len(paths))
                    documents.sort(key=lambda item: int(item.get("index", 0)))
            else:
                for index, path in enumerate(paths):
                    check_cancel()
                    if should_pause is not None and should_pause():
                        paused = True
                        if session is not None:
                            session.log("pause", "wstrzymano kolejkę", files=len(paths))
                        break
                    runtime.before_file()
                    result = process_file(index, path)
                    status = result.get("status")
                    if status == "error":
                        errors.append(str(result.get("message") or ""))
                    elif status == "cancelled":
                        raise PipelineCancelled(code=CANCELLED)
                    elif status == "paused":
                        paused = True
                        break
            if not paused and documents and config.force_missed_ocr:
                try:
                    _retry_missed_pages(
                        documents,
                        config=config,
                        adapter=adapter,
                        runtime=runtime,
                        session=session,
                        output_dir=output_dir,
                        root=root,
                        progress=progress,
                        check_cancel=check_cancel,
                        should_pause=should_pause,
                    )
                except PipelinePaused:
                    paused = True
                    if session is not None:
                        session.log("pause", "wstrzymano ponawianie pominiętych stron")
    finally:
        runtime.close()

    if paused:
        if queue is not None:
            queue.pause()
        if progress:
            progress(
                {
                    "type": "paused",
                    "message": "Wstrzymano po zapisaniu ostatniej partii.",
                    **(_queue_progress_fields(queue) if queue is not None else {}),
                }
            )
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
    deferred_present = any(getattr(document, "is_deferred", False) for document in export_data)
    missed_paths: list[Path] = []
    if output_dir is not None:
        visible_exports = (
            [document for document in export_data if not getattr(document, "is_deferred", False)]
            if deferred_present
            else export_data
        )
        missed_paths = write_missed_pages(
            output_dir,
            visible_exports,
            preserve_existing=deferred_present,
        )
    if metadata is not None:
        for document in export_data:
            document.metadata = metadata
    if auto_export:
        for document in documents:
            document["markdown"] = document_markdown(document["export"])
    if fix_flow and export_data and auto_edit:
        if session is not None:
            session.log("fix-start", "poprawki po OCR", documents=len(export_data))
        edit_documents(export_data, config.replace(model=model), progress=progress)
        if auto_export:
            for document in documents:
                document["markdown"] = document_markdown(document["export"])
        if session is not None:
            session.log("fix-done", "poprawki po OCR zakończone", documents=len(export_data))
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
            "missed_pages": [str(path) for path in missed_paths],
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
            "missed_pages": [str(path) for path in missed_paths],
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
                    images = load_pages(source, adapter.render_dpi(dpi))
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
                        two_bit_images=two_bit_images,
                        two_bit_cover=two_bit_cover,
                        include_images=grounding,
                        keep_ocr_formats=keep_ocr_formats,
                        progress=progress,
                    )
                elif output_format == "markdown":
                    token = secrets.token_hex(16)
                    target = DOWNLOAD_ROOT / token / f"{stem}.md"
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(document["markdown"], encoding="utf-8")
                    export_document(
                        export_doc,
                        target.parent,
                        "doclang",
                        stem=stem,
                        two_bit_images=two_bit_images,
                        two_bit_cover=two_bit_cover,
                        include_images=grounding,
                        keep_ocr_formats=keep_ocr_formats,
                    )
                else:
                    token = secrets.token_hex(16)
                    target = export_document(
                        export_doc,
                        DOWNLOAD_ROOT / token,
                        output_format,
                        stem=stem,
                        chunk_pages=pandoc_chunk_pages,
                        webp_images=webp_images,
                        two_bit_images=two_bit_images,
                        two_bit_cover=two_bit_cover,
                        include_images=grounding,
                        keep_ocr_formats=keep_ocr_formats,
                        progress=progress,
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
                release = getattr(export_doc, "release", None)
                if callable(release):
                    release()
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
        "missed_pages": [str(path) for path in missed_paths],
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
                two_bit_images=two_bit_images,
                two_bit_cover=two_bit_cover,
                include_images=grounding,
                keep_ocr_formats=keep_ocr_formats,
                progress=progress,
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
                    two_bit_images=two_bit_images,
                    two_bit_cover=two_bit_cover,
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
                    two_bit_images=two_bit_images,
                    two_bit_cover=two_bit_cover,
                    include_images=grounding,
                    keep_ocr_formats=keep_ocr_formats,
                    progress=progress,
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
    config: RunConfig,
    *,
    retain_exports: Callable[[list[ExportDocument]], None] | None = None,
    progress: Callable[[dict], None] | None = None,
) -> dict:
    output_format = config.output_format
    output_dir = config.output_dir
    filename = config.filename
    pandoc_chunk_pages = config.pandoc_chunk_pages
    webp_images = config.webp_images
    two_bit_images = bool(getattr(config, "two_bit_images", False))
    two_bit_cover = bool(getattr(config, "two_bit_cover", False))
    include_images = config.grounding
    keep_ocr_formats = config.keep_ocr_formats
    fixes = config.fixes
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
            two_bit_images=two_bit_images,
            two_bit_cover=two_bit_cover,
            include_images=include_images,
            keep_ocr_formats=keep_ocr_formats,
            progress=progress,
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
            payload["doclang_path"] = str(redaction_file(output_dir, stem, ".dclg"))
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
            two_bit_images=two_bit_images,
            two_bit_cover=two_bit_cover,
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
    config: RunConfig,
    *,
    retain_exports: Callable[[list[ExportDocument]], None] | None = None,
    progress: Callable[[dict], None] | None = None,
) -> dict:
    output_format = config.output_format
    output_dir = config.output_dir
    filename = config.filename
    pandoc_chunk_pages = config.pandoc_chunk_pages
    webp_images = config.webp_images
    two_bit_images = bool(getattr(config, "two_bit_images", False))
    two_bit_cover = bool(getattr(config, "two_bit_cover", False))
    include_images = config.grounding
    fix_flow = config.fix_flow
    metadata = config.metadata
    keep_ocr_formats = config.keep_ocr_formats
    document = import_html_document(name, content)
    if metadata is not None:
        document.metadata = metadata
    if progress:
        progress({"type": "file-start", "index": 0, "name": name})
    markdown = document_markdown(document)
    if fix_flow:
        edit_documents([document], config.replace(fix_flow=True), progress=progress, validate_order=False)
        markdown = document_markdown(document)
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
            two_bit_images=two_bit_images,
            two_bit_cover=two_bit_cover,
            include_images=include_images,
            keep_ocr_formats=keep_ocr_formats,
            progress=progress,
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
            two_bit_images=two_bit_images,
            two_bit_cover=two_bit_cover,
            include_images=include_images,
            keep_ocr_formats=keep_ocr_formats,
        )
        payload["download_id"] = token
        payload["download_url"] = f"/api/download/{token}/{target.name}"
        payload["filename"] = target.name
    return payload


@contextmanager
def managed_local_server(
    config: RunConfig,
    *,
    progress: Callable[[dict], None] | None = None,
):
    adapter = engines.get(config.engine)
    if not adapter.needs_server:
        yield
        return
    model = adapter.model_for(config)
    url = config.ocr_url
    parallel = config.parallel
    alias = model_alias(model)
    healthy, models = server._server_info(url)
    if not healthy or alias not in models:
        if healthy:
            server._stop_local_server()
        if progress:
            progress({"type": "model-stage", "stage": f"Ładuję model {alias}", "stage_key": "progress.load_model", "model": alias})
        server._start_local_server(model, url, parallel=parallel)
    try:
        yield
    finally:
        if progress:
            progress({"type": "model-stage", "stage": "Zwalniam model z pamięci", "stage_key": "progress.unload_model"})
        try:
            server._stop_local_server()
        except PipelineError as error:
            if progress:
                progress({"type": "model-warning", "message": error.message})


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
    raise PipelineError(code=UNSUPPORTED_READY_FILE, params={"filename": path.name})


def edit_documents(
    documents,
    config: RunConfig,
    *,
    progress: Callable[[dict], None] | None = None,
    should_pause: Callable[[], bool] | None = None,
    validate_order: bool = True,
) -> list:
    """Run post-OCR fixes and the optional AI editor on already loaded documents."""

    if not documents:
        return []
    for index, document in enumerate(documents):
        if getattr(document, "is_deferred", False):
            documents[index] = document.resolve()
    ocr_url = config.ocr_url
    model = config.model
    flow_qwen = config.flow_qwen
    flow_model = config.flow_model
    fixes = config.fixes
    auto_unload = config.auto_unload
    flow_thinking = config.flow_thinking
    if progress:
        progress(
            {
                "type": "edit-start",
                "documents": len(documents),
                "pages": sum(len(document.pages) or len(document.markdown_pages or []) for document in documents),
            }
        )
    validator = None
    validator_started = False
    ocr_was_running = False
    editor = editor_model(flow_model)
    if flow_qwen:
        parsed = urlsplit(normalize_url(ocr_url))
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}:
            raise PipelineError(code=EDITOR_LOCAL_ONLY)
        healthy, models = server._server_info(ocr_url)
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
                server._stop_local_server()
                server._wait_server_down(ocr_url)
                draft_model = editor.ensure_draft(progress)
                server._start_local_server(
                    editor.reference,
                    ocr_url,
                    ctx_size=editor.ctx_size,
                    parallel=1,
                    timeout=900,
                    draft_model=draft_model,
                    spec_type=editor.spec_type if draft_model is not None else None,
                )
                validator_started = True
                validator = FlowEditor(ocr_url, editor.reference, editor.label, spec=editor, thinking=flow_thinking)
            except Exception as error:
                if progress:
                    progress({"type": "flow-warning", "message": f"{editor.label} niedostępny: {error}. Używam tylko skryptów."})
        reports = fix_documents_flow(
            documents,
            validator=validator,
            fixes=fixes,
            validate_order=validate_order,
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
                    "message": "Poprawki LLM wyłączone (SKANLLM_LLM_MAX_PAGES=0); działają tylko skrypty.",
                }
            )
    finally:
        if validator_started:
            server._stop_local_server()
        if flow_qwen and ocr_was_running and not auto_unload:
            server._start_local_server(model, ocr_url)
    if validator is not None and validator.last_error and progress:
        progress({"type": "flow-warning", "message": f"{editor.label}: {validator.last_error}. Pozostałe decyzje podjęły skrypty."})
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
    return reports


def _import_ready(
    paths: list[Path],
    config: RunConfig,
    *,
    retain_exports: Callable[[list[ExportDocument]], None] | None = None,
    progress: Callable[[dict], None] | None = None,
) -> dict:
    """Import several ready HTML/DocLang files as one document and export it."""

    output_dir = config.output_dir
    output_format = config.output_format
    filename = config.filename
    pandoc_chunk_pages = config.pandoc_chunk_pages
    webp_images = config.webp_images
    two_bit_images = bool(getattr(config, "two_bit_images", False))
    two_bit_cover = bool(getattr(config, "two_bit_cover", False))
    include_images = config.grounding
    metadata = config.metadata
    keep_ocr_formats = config.keep_ocr_formats
    fixes = config.fixes
    auto_edit = config.auto_edit
    auto_export = config.auto_export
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
    if retain_exports:
        retain_exports(documents)
    payload = {
        "ok": not errors,
        "markdown": "",
        "files": [path.name for path in paths],
        "errors": errors,
        "format": output_format,
        "engine": "ready",
    }
    if not auto_export:
        payload["stage"] = "import"
        return payload
    markdown = combine_markdown(document_markdown(document) for document in documents)
    payload["markdown"] = markdown
    if not documents:
        return payload
    target = export_bundle(
        documents,
        output_dir,
        output_format,
        filename,
        chunk_pages=pandoc_chunk_pages,
        webp_images=webp_images,
        two_bit_images=two_bit_images,
        two_bit_cover=two_bit_cover,
        include_images=include_images,
        keep_ocr_formats=keep_ocr_formats,
        progress=progress,
    )
    payload["saved_path"] = str(target)
    return payload

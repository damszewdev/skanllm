from __future__ import annotations

import ctypes
import io
import json
import mimetypes
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Callable
from contextlib import contextmanager
from email import policy
from email.errors import MessageError
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from .export import EXPORT_FORMATS, IMAGE_LABELS, DocumentMetadata, ExportDocument, export_document, export_documents, import_html_document, safe_stem
from .flow import DEFAULT_EDITOR_MODEL, FlowEditor, document_markdown, editor_model, fix_documents_flow
from .i18n import available_languages, load_catalog, system_language
from .markdown import combine_markdown, document_to_markdown, text_pages_to_markdown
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

UI_DIR = Path(__file__).with_name("ui")
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
OCR_LOCK = threading.Lock()
DOWNLOAD_DIR = TemporaryDirectory(prefix="skanllm-downloads-")
DOWNLOAD_ROOT = Path(DOWNLOAD_DIR.name)


class HTTPError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _parse_uploads(content_type: str, body: bytes) -> list[tuple[str, bytes]]:
    uploads, _ = _parse_form(content_type, body)
    return uploads


def _parse_form(content_type: str, body: bytes) -> tuple[list[tuple[str, bytes]], dict[str, str]]:
    header = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
    message = BytesParser(policy=policy.default).parsebytes(header + body)
    uploads = []
    fields = {}
    for part in message.iter_parts():
        if part.get_content_disposition() != "form-data":
            continue
        filename = part.get_filename()
        if filename:
            uploads.append((filename, part.get_payload(decode=True) or b""))
        else:
            name = part.get_param("name", header="content-disposition")
            if name:
                fields[name] = (part.get_payload(decode=True) or b"").decode("utf-8", errors="replace")
    return uploads, fields


def _output_directory(value: str) -> Path | None:
    if not value:
        return None
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise HTTPError(400, "Folder zapisu musi mieć ścieżkę bezwzględną.")
    path = path.resolve()
    if path.exists() and not path.is_dir():
        raise HTTPError(400, "Wybrana ścieżka nie jest folderem.")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _safe_relative_path(filename: str) -> Path:
    if "\x00" in filename:
        raise HTTPError(400, "Nazwa pliku zawiera niedozwolony znak.")
    path = PurePosixPath(filename.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise HTTPError(400, f"Nieprawidłowa nazwa pliku: {filename}")
    return Path(*path.parts)


def _save_uploads(uploads: list[tuple[str, bytes]], root: Path) -> list[Path]:
    from surya.input.load import SUPPORTED_FILE_EXTENSIONS

    paths = []
    used = set()
    for filename, data in uploads:
        relative = _safe_relative_path(filename)
        if relative.suffix.lower() not in SUPPORTED_FILE_EXTENSIONS:
            raise HTTPError(400, f"Nieobsługiwany typ pliku: {filename}")
        if not data:
            raise HTTPError(400, f"Plik jest pusty: {filename}")
        candidate = relative
        serial = 2
        while candidate in used:
            candidate = relative.with_name(f"{relative.stem}-{serial}{relative.suffix}")
            serial += 1
        used.add(candidate)
        target = root / candidate
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        paths.append(target)
    return paths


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


def _ocr_uploads(
    uploads: list[tuple[str, bytes]],
    ocr_url: str,
    parallel: int,
    dpi: int,
    output_format: str = "markdown",
    output_dir: Path | None = None,
    filename: str = "scany",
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
) -> dict:
    from .cli import _configure_surya, _natural_key, _server_info

    if output_format not in EXPORT_FORMATS:
        raise HTTPError(400, f"Nieobsługiwany format: {output_format}")
    if engine not in OCR_ENGINES:
        raise HTTPError(400, f"Nieobsługiwany silnik: {engine}")
    if engine == "lighton" and not model:
        model = LIGHTON_MODEL
    if engine == "surya":
        _configure_surya(ocr_url, parallel)
        healthy, models = _server_info(ocr_url)
        if not healthy:
            raise HTTPError(503, "Serwer OCR nie odpowiada. Uruchom poleceniem skanllm serve.")
        if model_alias(model) not in models:
            raise HTTPError(503, f"Serwer OCR nie udostępnia modelu {model_alias(model)}.")
    elif engine == "lighton":
        healthy, models = _server_info(ocr_url)
        if not healthy:
            raise HTTPError(503, "Serwer LightOnOCR nie odpowiada. Uruchom go w ustawieniach.")
        if model_alias(model) not in models:
            raise HTTPError(503, f"Serwer OCR nie udostępnia modelu {model_alias(model)}.")

    from surya.input.load import load_from_file

    manager = None
    recognizer = None
    if engine == "surya":
        from surya.inference import SuryaInferenceManager
        from surya.recognition import RecognitionPredictor

        manager = SuryaInferenceManager()
        recognizer = RecognitionPredictor(manager)

    documents = []
    errors = []
    try:
        with TemporaryDirectory(prefix="skanllm-web-") as directory:
            root = Path(directory)
            paths = sorted(_save_uploads(uploads, root), key=_natural_key)
            names = [path.relative_to(root).as_posix() for path in paths]
            if progress:
                progress({"type": "start", "total": len(paths), "files": names, "engine": engine})
            for index, path in enumerate(paths):
                name = names[index]
                if progress:
                    progress({"type": "file-start", "index": index, "name": name})
                try:
                    render_dpi = 400 if engine == "lighton" else dpi
                    cover = None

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
                                }
                            )

                    if engine in {"lighton", "chrome-lens"} and path.suffix.lower() == ".pdf":
                        total_pages = _pdf_page_count(path)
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
                            images, _ = load_from_file(
                                str(path),
                                page_range=list(range(offset, min(offset + chunk_size, total_pages))),
                                dpi=render_dpi,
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
                            processed += len(images)
                            elapsed = max(time.monotonic() - started, 0.001)
                            speed = processed / elapsed
                            eta = max(total_pages - processed, 0) / speed if speed else 0
                            report(processed, total_pages, elapsed, speed, eta)
                            del images
                        markdown = text_pages_to_markdown(name, pages)
                        if engine == "lighton" and grounding:
                            export_doc = ExportDocument(name, grounded_pages, layout=False, cover=cover, pdf_toc=_pdf_toc(path))
                        else:
                            export_doc = ExportDocument(name, [], markdown_pages=pages, cover=cover, pdf_toc=_pdf_toc(path))
                    else:
                        images, _ = load_from_file(str(path), dpi=render_dpi)
                        if not images:
                            raise RuntimeError("Dokument nie zawiera stron.")
                        if progress:
                            progress({"type": "file-pages", "index": index, "name": name, "pages": len(images)})
                        if engine == "surya":
                            result = recognize_surya(images, recognizer, max(1, parallel), report)
                            blocks = result.blocks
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
                            export_doc = ExportDocument(name, list(zip(images, blocks)), cover=images[0] if images else None, pdf_toc=_pdf_toc(path))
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
                                )
                            else:
                                export_doc = ExportDocument(name, [], markdown_pages=result.markdown_pages, cover=images[0] if images else None, pdf_toc=_pdf_toc(path))
                        else:
                            result = recognize_chrome_lens(images, report)
                            markdown = text_pages_to_markdown(name, result.markdown_pages)
                            export_doc = ExportDocument(name, [], markdown_pages=result.markdown_pages, cover=images[0] if images else None, pdf_toc=_pdf_toc(path))
                    if export_doc.metadata is None:
                        export_doc.metadata = DocumentMetadata(title=Path(name).stem, language=system_language())
                    documents.append(
                        {
                            "index": index,
                            "name": name,
                            "markdown": markdown,
                            "export": export_doc,
                        }
                    )
                    if progress:
                        progress({"type": "file-done", "index": index, "name": name, "stage": "ocr"})
                except Exception as error:
                    errors.append(f"{name}: {error}")
                    if progress:
                        progress({"type": "file-error", "index": index, "name": name, "error": str(error)})
    finally:
        if manager is not None:
            manager.stop()

    export_data = [document["export"] for document in documents]
    if metadata is not None:
        for document in export_data:
            document.metadata = metadata
    for document in documents:
        document["markdown"] = document_markdown(document["export"])
    if fix_flow and export_data:
        validator = None
        validator_started = False
        ocr_was_running = False
        editor = editor_model(flow_model)
        if flow_qwen:
            parsed = urlsplit(normalize_url(ocr_url))
            if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}:
                raise HTTPError(400, "Redaktor AI wymaga lokalnego adresu serwera HTTP.")
            healthy, models = _server_info(ocr_url)
            ocr_was_running = healthy and model_alias(model) in models
            if progress:
                progress({"type": "flow-stage", "stage": f"Zwalniam pamięć i uruchamiam {editor.label}", "stage_key": "progress.editor_start", "model": editor.label})
        try:
            if flow_qwen:
                try:
                    _stop_local_server()
                    _start_local_server(editor.reference, ocr_url, ctx_size=editor.ctx_size, parallel=1, timeout=900)
                    validator_started = True
                    validator = FlowEditor(ocr_url, editor.reference, editor.label, spec=editor)
                except Exception as error:
                    if progress:
                        progress({"type": "flow-warning", "message": f"{editor.label} niedostępny: {error}. Używam tylko skryptów."})
            reports = fix_documents_flow(
                export_data,
                validator=validator,
                progress=lambda stage, current, total: progress(
                    {"type": "flow-progress", "stage": stage, "current": current, "total": total}
                ) if progress else None,
            )
        finally:
            if validator_started:
                _stop_local_server()
            if flow_qwen and ocr_was_running and not auto_unload:
                _start_local_server(model, ocr_url)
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
            return payload
        if progress:
            progress({"type": "output-stage", "stage": "Zapisuję wyniki batch", "stage_key": "progress.saving_batch"})
        stems = _batch_stems(documents, output_format, output_dir)
        for document, export_doc, stem in zip(documents, export_data, stems):
            name = document["name"]
            try:
                if output_format == "markdown":
                    content = document["markdown"]
                    if output_dir is not None:
                        target = output_dir / f"{stem}.md"
                        target.write_text(content, encoding="utf-8")
                    else:
                        token = secrets.token_hex(16)
                        target = DOWNLOAD_ROOT / token / f"{stem}.md"
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_text(content, encoding="utf-8")
                    export_document(export_doc, target.parent, "doclang", stem=stem, include_images=grounding)
                elif output_dir is not None:
                    target = export_document(
                        export_doc,
                        output_dir,
                        output_format,
                        stem=stem,
                        chunk_pages=pandoc_chunk_pages,
                        webp_images=webp_images,
                        include_images=grounding,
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
                        include_images=grounding,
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
        payload["errors"] = errors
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
        return payload

    stem = safe_stem(filename)
    try:
        if output_format == "markdown":
            if output_dir is not None:
                target = output_dir / f"{stem}.md"
                target.write_text(markdown, encoding="utf-8")
                payload["saved_path"] = str(target)
                export_documents(export_data, output_dir, "doclang", stem, include_images=grounding)
        elif output_dir is not None:
            target = export_documents(
                export_data,
                output_dir,
                output_format,
                stem,
                chunk_pages=pandoc_chunk_pages,
                webp_images=webp_images,
                include_images=grounding,
            )
            payload["saved_path"] = str(target)
        else:
            token = secrets.token_hex(16)
            target = export_documents(
                export_data,
                DOWNLOAD_ROOT / token,
                output_format,
                stem,
                chunk_pages=pandoc_chunk_pages,
                webp_images=webp_images,
                include_images=grounding,
            )
            payload["download_id"] = token
            payload["download_url"] = f"/api/download/{token}/{target.name}"
    except Exception as error:
        raise HTTPError(500, str(error)) from error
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
    fix_documents_flow([document], validate_order=False)
    if retain_exports:
        retain_exports([document])
    markdown = document_markdown(document)
    stem = safe_stem(filename or Path(name).stem)

    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        if output_format == "doclang":
            target = output_dir / f"{stem}.dclg"
            target.write_text(xml, encoding="utf-8")
        elif output_format == "markdown":
            target = output_dir / f"{stem}.md"
            target.write_text(markdown, encoding="utf-8")
            (output_dir / f"{stem}.dclg").write_text(xml, encoding="utf-8")
        else:
            target = export_document(
                document,
                output_dir,
                output_format,
                stem=stem,
                chunk_pages=pandoc_chunk_pages,
                webp_images=webp_images,
                include_images=include_images,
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
        if output_format != "doclang" and (output_dir / f"{stem}.dclg").exists():
            payload["doclang_path"] = str(output_dir / f"{stem}.dclg")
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
) -> dict:
    document = import_html_document(name, content)
    if metadata is not None:
        document.metadata = metadata
    if progress:
        progress({"type": "file-start", "index": 0, "name": name})
    markdown = document_markdown(document)
    if fix_flow:
        validator = None
        validator_started = False
        editor = editor_model(flow_model)
        if flow_qwen:
            parsed = urlsplit(normalize_url(url))
            if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}:
                raise HTTPError(400, "Redaktor AI wymaga lokalnego adresu serwera HTTP.")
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
                validate_order=False,
                progress=lambda stage, current, total: progress(
                    {"type": "flow-progress", "stage": stage, "current": current, "total": total}
                ) if progress else None,
            )
        finally:
            if validator_started:
                _stop_local_server()
        if validator is not None and validator.last_error and progress:
            progress({"type": "flow-warning", "message": f"{editor.label}: {validator.last_error}. Pozostałe decyzje podjęły skrypty."})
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
    if output_format == "markdown":
        if output_dir is not None:
            target = output_dir / f"{stem}.md"
            target.write_text(markdown, encoding="utf-8")
            payload["saved_path"] = str(target)
            export_document(document, output_dir, "doclang", stem=stem, include_images=include_images)
        return payload
    if output_dir is not None:
        target = export_document(
            document,
            output_dir,
            output_format,
            stem=stem,
            chunk_pages=pandoc_chunk_pages,
            webp_images=webp_images,
            include_images=include_images,
        )
        payload["saved_path"] = str(target)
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
        raise HTTPError(400, "Uruchamianie serwera wymaga adresu HTTP na localhost.")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if not 1 <= port <= 65535:
        raise HTTPError(400, "Nieprawidłowy port serwera OCR.")
    return port


def _start_local_server(
    model: str,
    url: str,
    *,
    ctx_size: int | None = None,
    parallel: int = 4,
    timeout: int = 360,
) -> None:
    from .cli import _ramalama, _runtime

    _ramalama()
    _runtime()
    command = [
        sys.executable,
        "-m",
        "skanllm",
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
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0:
        details = (result.stderr or result.stdout).strip()
        raise HTTPError(500, details or "Nie udało się uruchomić serwera OCR.")


def _stop_local_server() -> None:
    from .cli import CONTAINER_NAME, _ramalama

    result = subprocess.run(
        [_ramalama(), "stop", CONTAINER_NAME, "--ignore"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != 0:
        details = (result.stderr or result.stdout).strip()
        raise HTTPError(500, details or "Nie udało się zatrzymać serwera OCR.")


@contextmanager
def managed_local_server(
    engine: str,
    model: str,
    url: str,
    parallel: int,
    *,
    progress: Callable[[dict], None] | None = None,
):
    if engine == "chrome-lens":
        yield
        return
    from .cli import _server_info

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
        except HTTPError as error:
            if progress:
                progress({"type": "model-warning", "message": error.message})


def _engine_status(engine: str, model: str, url: str) -> dict:
    if engine == "chrome-lens":
        try:
            __import__("chrome_lens_py")
        except ImportError:
            return {"ok": False, "engine": engine, "message": "Brak pakietu chrome-lens-py."}
        return {"ok": True, "engine": engine, "message": "Chrome Lens gotowy. Obrazy trafią do Google."}
    if engine not in OCR_ENGINES:
        return {"ok": False, "engine": engine, "message": "Nieobsługiwany silnik."}
    from .cli import _server_info

    healthy, models = _server_info(url)
    alias = model_alias(model)
    return {
        "ok": healthy and alias in models,
        "engine": engine,
        "url": normalize_url(url),
        "model": alias,
        "models": models,
    }


def _make_handler(ocr_url: str, parallel: int, dpi: int):
    class Handler(BaseHTTPRequestHandler):
        server_version = "skanllm"

        def _local_request(self) -> bool:
            port = self.server.server_address[1]
            host = self.headers.get("Host", "")
            hostname, _, host_port = host.partition(":")
            if hostname not in {"127.0.0.1", "localhost"}:
                return False
            if host_port and host_port.isdigit() and int(host_port) != port:
                return False
            origin = self.headers.get("Origin")
            if origin:
                try:
                    parsed = urlsplit(origin)
                except ValueError:
                    return False
                if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}:
                    return False
                if parsed.port and parsed.port != port:
                    return False
            # Requests without Origin (top-level GET) may only come from this page.
            return self.headers.get("Sec-Fetch-Site") in {None, "same-origin", "none"}

        def _headers(self, status: int, content_type: str, length: int, disposition: str | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            if disposition:
                self.send_header("Content-Disposition", disposition)
            if status >= 400:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "connect-src 'self'; img-src 'self' data:; object-src 'none'; "
                "base-uri 'none'; frame-ancestors 'none'",
            )
            self.end_headers()

        def _json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._headers(status, "application/json; charset=utf-8", len(body))
            self.wfile.write(body)

        def _stream_headers(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "connect-src 'self'; img-src 'self' data:; object-src 'none'; "
                "base-uri 'none'; frame-ancestors 'none'",
            )
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

        def _stream_event(self, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
            try:
                self.wfile.write(body)
                self.wfile.flush()
            except OSError:
                pass

        def _download_batch(self) -> None:
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1 or length > 64 * 1024:
                    raise HTTPError(400, "Nieprawidłowa lista plików.")
                payload = json.loads(self.rfile.read(length))
                files = payload.get("files")
                if not isinstance(files, list) or not files or len(files) > 1000:
                    raise HTTPError(400, "Nieprawidłowa lista plików.")
                buffer = io.BytesIO()
                used = set()
                with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                    for item in files:
                        if not isinstance(item, dict):
                            raise HTTPError(400, "Nieprawidłowa lista plików.")
                        token = item.get("id", "")
                        filename = item.get("name", "")
                        if (
                            not isinstance(token, str)
                            or len(token) != 32
                            or any(character not in "0123456789abcdef" for character in token)
                            or not isinstance(filename, str)
                            or Path(filename).name != filename
                        ):
                            raise HTTPError(404, "Nie znaleziono pliku.")
                        path = DOWNLOAD_ROOT / token / filename
                        if not path.is_file():
                            raise HTTPError(404, "Nie znaleziono pliku.")
                        name = filename
                        serial = 2
                        while name in used:
                            name = f"{Path(filename).stem}-{serial}{Path(filename).suffix}"
                            serial += 1
                        used.add(name)
                        archive.writestr(name, path.read_bytes())
            except (json.JSONDecodeError, AttributeError, ValueError) as error:
                raise HTTPError(400, "Nieprawidłowe dane żądania.") from error
            body = buffer.getvalue()
            self._headers(200, "application/zip", len(body), 'attachment; filename="skanllm-batch.zip"')
            self.wfile.write(body)

        def _file(self, filename: str, content_type: str) -> None:
            body = (UI_DIR / filename).read_bytes()
            self._headers(200, content_type, len(body))
            self.wfile.write(body)

        def do_GET(self) -> None:
            if not self._local_request():
                self._json(403, {"error": "Dostęp tylko z localhost."})
                return
            path = urlsplit(self.path).path
            routes = {
                "/": ("index.html", "text/html; charset=utf-8"),
                "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                "/style.css": ("style.css", "text/css; charset=utf-8"),
            }
            if path in routes:
                self._file(*routes[path])
            elif path == "/api/languages":
                self._json(
                    200,
                    {
                        "system": system_language(),
                        "languages": [
                            {"code": language.code, "name": language.name}
                            for language in available_languages()
                        ],
                    },
                )
            elif path.startswith("/api/locales/"):
                code = path.removeprefix("/api/locales/").strip("/")
                if not code or any(character not in "abcdefghijklmnopqrstuvwxyz-" for character in code):
                    self._json(404, {"error": "Nie znaleziono języka."})
                    return
                catalog = load_catalog(code)
                if not catalog:
                    self._json(404, {"error": "Nie znaleziono języka."})
                    return
                self._json(200, {"code": code, "catalog": catalog})
            elif path == "/api/health":
                query = parse_qs(urlsplit(self.path).query)
                engine = query.get("engine", ["surya"])[0]
                model = query.get("model", [SURYA_MODEL])[0]
                url = query.get("url", [ocr_url])[0]
                self._json(200, _engine_status(engine, model, url))
            elif path.startswith("/api/download/"):
                parts = path.split("/")
                if len(parts) != 5:
                    self._json(404, {"error": "Nie znaleziono pliku."})
                    return
                token, filename = parts[3], parts[4]
                if len(token) != 32 or any(character not in "0123456789abcdef" for character in token) or Path(filename).name != filename:
                    self._json(404, {"error": "Nie znaleziono pliku."})
                    return
                path = DOWNLOAD_ROOT / token / filename
                if not path.is_file():
                    self._json(404, {"error": "Nie znaleziono pliku."})
                    return
                body = path.read_bytes()
                content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
                safe_filename = filename.replace('"', "")
                self._headers(200, content_type, len(body), f'attachment; filename="{safe_filename}"')
                self.wfile.write(body)
            else:
                self._json(404, {"error": "Nie znaleziono zasobu."})

        def do_POST(self) -> None:
            if not self._local_request():
                self._json(403, {"error": "Dostęp tylko z localhost."})
                return
            if self.path in {"/api/server/check", "/api/server/start", "/api/server/stop"}:
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length < 0 or length > 16 * 1024:
                        raise HTTPError(400, "Nieprawidłowe dane żądania.")
                    payload = json.loads(self.rfile.read(length) or b"{}")
                    if not isinstance(payload, dict):
                        raise HTTPError(400, "Nieprawidłowe dane żądania.")
                    if self.path == "/api/server/check":
                        self._json(200, _engine_status(payload.get("engine", "surya"), payload.get("model", SURYA_MODEL), payload.get("url", ocr_url)))
                        return
                    if OCR_LOCK.locked():
                        raise HTTPError(409, "Zatrzymaj lub zakończ OCR przed zmianą serwera.")
                    if self.path == "/api/server/start":
                        _start_local_server(payload.get("model", SURYA_MODEL), payload.get("url", ocr_url))
                        self._json(200, {"ok": True})
                    else:
                        _stop_local_server()
                        self._json(200, {"ok": True})
                except HTTPError as error:
                    self._json(error.status, {"error": error.message})
                except (json.JSONDecodeError, ValueError, TypeError) as error:
                    self._json(400, {"error": "Nieprawidłowe dane żądania."})
                except subprocess.TimeoutExpired:
                    self._json(504, {"error": "Serwer OCR nie odpowiedział w wyznaczonym czasie."})
                except Exception as error:
                    print(f"Błąd serwera OCR: {error}", flush=True)
                    self._json(500, {"error": "Nie udało się zmienić stanu serwera OCR."})
                return
            if self.path == "/api/download-batch":
                try:
                    self._download_batch()
                except HTTPError as error:
                    self._json(error.status, {"error": error.message})
                except Exception as error:
                    print(f"Błąd ZIP: {error}", flush=True)
                    self._json(500, {"error": "Nie udało się przygotować ZIP."})
                return
            if self.path == "/api/import-html":
                if OCR_LOCK.locked():
                    self._json(409, {"error": "OCR jest już w toku. Poczekaj na zakończenie."})
                    return
                self.connection.settimeout(60)
                acquired = False
                try:
                    content_type = self.headers.get("Content-Type", "")
                    if not content_type.lower().startswith("multipart/form-data"):
                        raise HTTPError(400, "Oczekiwano danych multipart.")
                    length = int(self.headers.get("Content-Length", "0"))
                    if length < 1:
                        raise HTTPError(411, "Brak danych plików.")
                    if length > MAX_UPLOAD_BYTES:
                        raise HTTPError(413, "Pliki przekraczają limit 200 MB.")
                    uploads, fields = _parse_form(content_type, self.rfile.read(length))
                    if not uploads:
                        raise HTTPError(400, "Nie wybrano pliku HTML.")
                    if not OCR_LOCK.acquire(blocking=False):
                        raise HTTPError(409, "OCR jest już w toku. Poczekaj na zakończenie.")
                    acquired = True
                    self.connection.settimeout(None)
                    upload_name, content = next(
                        ((name, data) for name, data in uploads if name.lower().endswith((".html", ".htm", ".dclg"))),
                        uploads[0],
                    )
                    output_format = fields.get("format", "epub").lower()
                    if output_format not in EXPORT_FORMATS:
                        raise HTTPError(400, "Nieprawidłowy format eksportu.")
                    output_dir = _output_directory(fields.get("output_dir", ""))
                    filename = fields.get("filename", "") or Path(upload_name).stem
                    request_url = fields.get("ocr_url", "").strip() or ocr_url
                    try:
                        pandoc_chunk_pages = int(fields.get("pandoc_chunk_pages", "50"))
                    except ValueError as error:
                        raise HTTPError(400, "Nieprawidłowe wartości ustawień.") from error
                    if not 1 <= pandoc_chunk_pages <= 1000:
                        raise HTTPError(400, "Wartości ustawień są poza dozwolonym zakresem.")
                    is_doclang = upload_name.lower().endswith(".dclg") or content.lstrip().startswith(b"<doclang")
                    if is_doclang:
                        result = _import_doclang(
                            content,
                            upload_name,
                            output_format,
                            output_dir,
                            filename,
                            pandoc_chunk_pages=pandoc_chunk_pages,
                            webp_images=fields.get("webp_images") == "1",
                            include_images=fields.get("grounding", "1") != "0",
                        )
                    else:
                        result = _import_html(
                            content,
                            upload_name,
                            request_url,
                            output_format,
                            output_dir,
                            filename,
                            pandoc_chunk_pages=pandoc_chunk_pages,
                            webp_images=fields.get("webp_images") == "1",
                            include_images=fields.get("grounding", "1") != "0",
                            fix_flow=fields.get("fix_flow", "1") == "1",
                            flow_qwen=fields.get("flow_qwen", "1") == "1",
                            flow_model=fields.get("flow_model", DEFAULT_EDITOR_MODEL),
                        )
                    self._json(200, result)
                except HTTPError as error:
                    self._json(error.status, {"error": error.message})
                except TimeoutError:
                    self._json(408, {"error": "Przesyłanie plików przekroczyło limit czasu."})
                except (ValueError, MessageError):
                    self._json(400, {"error": "Nieprawidłowe dane żądania."})
                except Exception as error:
                    print(f"Błąd importu HTML: {error}", flush=True)
                    self._json(500, {"error": "Nie udało się przetworzyć HTML."})
                finally:
                    if acquired:
                        OCR_LOCK.release()
                return
            if self.path not in {"/api/ocr", "/api/ocr/stream"}:
                self._json(404, {"error": "Nie znaleziono zasobu."})
                return
            if OCR_LOCK.locked():
                self._json(409, {"error": "OCR jest już w toku. Poczekaj na zakończenie."})
                return
            self.connection.settimeout(60)
            result = None
            acquired = False
            stream = self.path == "/api/ocr/stream"
            try:
                content_type = self.headers.get("Content-Type", "")
                if not content_type.lower().startswith("multipart/form-data"):
                    raise HTTPError(400, "Oczekiwano danych multipart.")
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1:
                    raise HTTPError(411, "Brak danych plików.")
                if length > MAX_UPLOAD_BYTES:
                    raise HTTPError(413, "Pliki przekraczają limit 200 MB.")
                uploads, fields = _parse_form(content_type, self.rfile.read(length))
                if not uploads:
                    raise HTTPError(400, "Nie wybrano plików.")
                if not OCR_LOCK.acquire(blocking=False):
                    raise HTTPError(409, "OCR jest już w toku. Poczekaj na zakończenie.")
                acquired = True
                self.connection.settimeout(None)
                output_format = fields.get("format", "markdown").lower()
                output_dir = _output_directory(fields.get("output_dir", ""))
                filename = fields.get("filename", "scany") or "scany"
                batch = fields.get("batch") == "1"
                engine = fields.get("engine", "surya").lower()
                model = fields.get("model", "").strip()
                if not model:
                    model = LIGHTON_MODEL if engine == "lighton" else SURYA_MODEL
                request_url = fields.get("ocr_url", "").strip() or ocr_url
                parsed_url = urlsplit(request_url)
                if parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname:
                    raise HTTPError(400, "Nieprawidłowy adres serwera OCR.")
                try:
                    request_parallel = int(fields.get("parallel", str(parallel)))
                    request_dpi = int(fields.get("dpi", str(dpi)))
                    pandoc_chunk_pages = int(fields.get("pandoc_chunk_pages", "50"))
                    webp_images = fields.get("webp_images") == "1"
                    grounding = fields.get("grounding", "1") != "0"
                    fix_flow = fields.get("fix_flow") == "1"
                    flow_qwen = fields.get("flow_qwen") == "1"
                    flow_model = fields.get("flow_model", DEFAULT_EDITOR_MODEL)
                except ValueError as error:
                    raise HTTPError(400, "Nieprawidłowe wartości ustawień.") from error
                if not 1 <= request_parallel <= 32 or not 72 <= request_dpi <= 600 or not 1 <= pandoc_chunk_pages <= 1000:
                    raise HTTPError(400, "Wartości ustawień są poza dozwolonym zakresem.")
                if stream:
                    self._stream_headers()
                    try:
                        with managed_local_server(
                            engine,
                            model,
                            request_url,
                            request_parallel,
                            progress=self._stream_event,
                        ):
                            result = _ocr_uploads(
                                uploads,
                                request_url,
                                request_parallel,
                                request_dpi,
                                output_format,
                                output_dir,
                                filename,
                                batch=batch,
                                engine=engine,
                                model=model,
                                pandoc_chunk_pages=pandoc_chunk_pages,
                                webp_images=webp_images,
                                grounding=grounding,
                                fix_flow=fix_flow,
                                flow_qwen=flow_qwen,
                                flow_model=flow_model,
                                auto_unload=True,
                                metadata=None,
                                progress=self._stream_event,
                            )
                    except HTTPError as error:
                        self._stream_event({"type": "error", "error": error.message})
                        return
                    except TimeoutError:
                        self._stream_event({"type": "error", "error": "Przesyłanie plików przekroczyło limit czasu."})
                        return
                    except (ValueError, MessageError):
                        self._stream_event({"type": "error", "error": "Nieprawidłowe dane żądania."})
                        return
                    except Exception as error:
                        print(f"Błąd OCR: {error}", flush=True)
                        self._stream_event({"type": "error", "error": "Nie udało się przetworzyć plików."})
                        return
                    self._stream_event({"type": "done", "result": result})
                else:
                    with managed_local_server(engine, model, request_url, request_parallel):
                        result = _ocr_uploads(
                            uploads,
                            request_url,
                            request_parallel,
                            request_dpi,
                            output_format,
                            output_dir,
                            filename,
                            batch=batch,
                            engine=engine,
                            model=model,
                            pandoc_chunk_pages=pandoc_chunk_pages,
                            webp_images=webp_images,
                            grounding=grounding,
                            fix_flow=fix_flow,
                            flow_qwen=flow_qwen,
                            flow_model=flow_model,
                            auto_unload=True,
                            metadata=None,
                        )
            except HTTPError as error:
                self._json(error.status, {"error": error.message})
            except TimeoutError:
                self._json(408, {"error": "Przesyłanie plików przekroczyło limit czasu."})
            except (ValueError, MessageError):
                self._json(400, {"error": "Nieprawidłowe dane żądania."})
            except Exception as error:
                print(f"Błąd OCR: {error}", flush=True)
                self._json(500, {"error": "Nie udało się przetworzyć plików."})
            finally:
                if acquired:
                    OCR_LOCK.release()
            if result is not None and not stream:
                self._json(200, result)

        def log_message(self, format: str, *args) -> None:
            print(f"{self.address_string()} {format % args}", flush=True)

    return Handler


def make_server(port: int, ocr_url: str, parallel: int = 4, dpi: int = 192) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(
        ("127.0.0.1", port),
        _make_handler(ocr_url, parallel, dpi),
    )


def run_web(port: int, ocr_url: str, parallel: int = 4, dpi: int = 192) -> None:
    from .cli import _port_in_use, _server_info

    if sys.platform.startswith("linux"):
        ctypes.CDLL(None).prctl(1, signal.SIGTERM)
        if os.getppid() == 1:
            return

    if port and _port_in_use(port):
        raise RuntimeError(f"Port {port} jest już zajęty.")
    healthy, _ = _server_info(ocr_url)
    if not healthy:
        print(f"Serwer OCR pod {ocr_url} nie działa. Model zostanie uruchomiony automatycznie przy OCR.", flush=True)
    server = make_server(port, ocr_url, parallel, dpi)
    actual_port = server.server_address[1]
    print(f"SKANLLM_PORT={actual_port}", flush=True)
    print(f"Interfejs: http://127.0.0.1:{actual_port}", flush=True)
    print("Ctrl+C zatrzymuje interfejs.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nZatrzymano interfejs.", flush=True)
    finally:
        server.server_close()

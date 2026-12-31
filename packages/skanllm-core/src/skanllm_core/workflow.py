"""Crash-safe checkpoints for the one-click OCR → edit → export workflow."""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import asdict
from pathlib import Path

from .doclang import doclang_to_export, validate_doclang
from .export import DocumentMetadata, ExportDocument, export_document, safe_stem
from .paths import WORKFLOW_DIR

MANIFEST = "manifest.json"
DOCUMENTS = "documents"


def root(output_dir: Path) -> Path:
    return Path(output_dir) / WORKFLOW_DIR


def manifest_path(output_dir: Path) -> Path:
    return root(output_dir) / MANIFEST


def exists(output_dir: Path) -> bool:
    return manifest_path(output_dir).is_file()


def read_manifest(output_dir: Path) -> dict | None:
    try:
        data = json.loads(manifest_path(output_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def save(
    output_dir: Path,
    documents: list[ExportDocument],
    *,
    stage: str,
    output_format: str,
    filename: str,
    batch: bool,
    metadata: DocumentMetadata | None = None,
) -> None:
    """Write the current documents as DocLang checkpoints and an atomic manifest."""

    output_dir = Path(output_dir)
    checkpoint = root(output_dir)
    docs_dir = checkpoint / DOCUMENTS
    docs_dir.mkdir(parents=True, exist_ok=True)
    for old in docs_dir.glob("*.dclg"):
        old.unlink(missing_ok=True)
    entries = []
    for index, document in enumerate(documents):
        path = export_document(
            document,
            docs_dir,
            "doclang",
            stem=f"{index:04d}-{safe_stem(Path(document.name).stem)}",
            webp_images=False,
            include_images=True,
            keep_ocr_formats=False,
        )
        entries.append(
            {
                "name": document.name,
                "path": path.name,
                "source": str(document.source) if document.source is not None else None,
                "source_dpi": document.source_dpi,
                "cover_path": str(document.cover_path) if document.cover_path is not None else None,
                "raw_text_pages": document.raw_text_pages,
            }
        )
        release = getattr(document, "release", None)
        if callable(release):
            release()
    payload = {
        "stage": stage,
        "format": output_format,
        "filename": filename,
        "batch": bool(batch),
        "metadata": asdict(metadata) if metadata is not None else None,
        "documents": entries,
        "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    temporary = manifest_path(output_dir).with_name(MANIFEST + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(manifest_path(output_dir))


def load(output_dir: Path) -> tuple[dict, list[ExportDocument]] | None:
    output_dir = Path(output_dir)
    data = read_manifest(output_dir)
    if data is None:
        return None
    docs_dir = root(output_dir) / DOCUMENTS
    documents: list[ExportDocument] = []
    for entry in data.get("documents", []):
        if not isinstance(entry, dict):
            return None
        path = docs_dir / str(entry.get("path", ""))
        if not path.is_file():
            return None
        try:
            xml = path.read_text(encoding="utf-8")
            validate_doclang(xml)
            document = doclang_to_export(xml, str(entry.get("name") or path.name))
        except Exception:
            return None
        document.name = str(entry.get("name") or document.name)
        source = entry.get("source")
        if source:
            document.source = Path(str(source))
        cover_path = entry.get("cover_path")
        if cover_path and Path(str(cover_path)).is_file():
            document.cover_path = Path(str(cover_path))
        try:
            document.source_dpi = int(entry.get("source_dpi") or document.source_dpi)
        except (TypeError, ValueError):
            pass
        raw_text_pages = entry.get("raw_text_pages")
        if isinstance(raw_text_pages, list):
            document.raw_text_pages = [str(page or "") for page in raw_text_pages]
        documents.append(document)
    if not documents:
        return None
    return data, documents


def clear(output_dir: Path) -> None:
    shutil.rmtree(root(output_dir), ignore_errors=True)

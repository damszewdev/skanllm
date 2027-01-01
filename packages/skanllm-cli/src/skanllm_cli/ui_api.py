"""JSON/agent-friendly backend operations used by the NativeShell frontend.

The Qt frontend imports ``skanllm_core`` directly. The NSH frontend is a
separate repository/process and talks to this module through the ``skanllm``
CLI instead: ``info``, ``files collect``, ``metadata inspect``, ``session``,
``workflow`` and the multi-input ``run`` command. Keeping these operations in
the backend lets both frontends share one implementation.
"""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import asdict
from pathlib import Path

from skanllm_core import __version__, catalog, engines, runner, workflow
from skanllm_core.doclang import doclang_to_export, validate_doclang
from skanllm_core.editors import DEFAULT_EDITOR_MODEL, EDITOR_MODELS
from skanllm_core.export import (
    DocumentMetadata,
    ExportDocument,
    document_raw_text_pages,
    export_document,
    import_html_document,
    safe_stem,
)
from skanllm_core.flow import document_markdown
from skanllm_core.hardware import detect_hardware, recommend_models
from skanllm_core.i18n import available_languages
from skanllm_core.markdown import combine_markdown
from skanllm_core.paths import ARCHIVE_DIR, SESSION_DIR
from skanllm_core.session import MANIFEST as SESSION_MANIFEST
from skanllm_core.session import OcrSession

SUPPORTED_SUFFIXES = {
    ".pdf",
    ".djvu",
    ".djv",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".tif",
    ".tiff",
    ".bmp",
}
READY_SUFFIXES = {".html", ".htm", ".dclg"}
RETAINED_DIR = ".skanllm-result"
RETAINED_MANIFEST = "manifest.json"


def _natural_key(path: Path):
    import re

    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", path.name)]


def _metadata_dict(metadata: DocumentMetadata | None) -> dict | None:
    if metadata is None:
        return None
    return {
        "kind": metadata.kind,
        "title": metadata.title,
        "author": metadata.author,
        "publisher": metadata.publisher,
        "year": metadata.year,
        "identifier": metadata.identifier,
        "language": metadata.language,
        "cover": metadata.cover,
    }


def info_payload() -> dict:
    hardware = detect_hardware()
    recommendation = recommend_models(hardware)
    return {
        "version": __version__,
        "engines": [
            {
                "key": engine.key,
                "label": engine.label,
                "settings_label": engine.settings_label or engine.label,
                "catalog_label": engine.catalog_label or engine.label,
                "default_model": engine.default_model,
                "reference": engine.reference,
                "aliases": list(engine.aliases),
                "mode": engine.mode,
                "needs_server": engine.needs_server,
                "cloud": engine.cloud,
                "supports_grounding": engine.supports_grounding,
                "supports_mtp": engine.supports_mtp,
                "uses_parallel": engine.uses_parallel,
                "uses_dpi": engine.uses_dpi,
                "repairs_empty": engine.repairs_empty,
                "repairs_missed": getattr(engine, "repairs_missed", False),
                "catalog": engine.catalog,
                "manageable": engine.manageable,
                "license_required": engine.license_required,
                "license_title": engine.license_title,
                "license_text": engine.license_text,
            }
            for engine in engines.all()
        ],
        "editors": [
            {
                "key": key,
                "reference": model.reference,
                "label": model.label,
                "default": key == DEFAULT_EDITOR_MODEL,
            }
            for key, model in EDITOR_MODELS.items()
        ],
        "default_editor": DEFAULT_EDITOR_MODEL,
        "languages": [{"code": language.code, "name": language.name} for language in available_languages()],
        "hardware": {
            "cpu": hardware.cpu,
            "cores": hardware.cores,
            "ram_gb": hardware.ram_gb,
            "gpus": [{"name": gpu.name, "vram_gb": gpu.vram_gb} for gpu in hardware.gpus],
            "vram_gb": hardware.vram_gb,
        },
        "recommendation": {
            "engine": recommendation.engine,
            "editor_model": recommendation.editor_model,
            "editor_enabled": recommendation.editor_enabled,
            "ocr_reason": recommendation.ocr_reason,
            "editor_reason": recommendation.editor_reason,
        },
    }


def models_rows() -> list[dict]:
    rows = []
    for entry in catalog.catalog_entries():
        rows.append(
            {
                "model": entry["label"],
                "role": "OCR" if entry.get("role") == "ocr" else "AI editing",
                "size": entry.get("size", "—"),
                "status": "installed" if entry.get("installed") else "missing",
                "key": entry.get("key", ""),
                "kind": entry.get("kind", ""),
                "role_key": entry.get("role", ""),
                "label": entry.get("label", ""),
                "reference": entry.get("reference", ""),
                "installed": bool(entry.get("installed")),
                "license_required": bool(entry.get("license_required")),
                "license_title": entry.get("license_title", ""),
                "license_text": entry.get("license_text", ""),
            }
        )
    return rows


def collect_files(paths: list[Path]) -> tuple[list[Path], Path | None]:
    paths = [Path(path).expanduser() for path in paths]
    files: list[Path] = []
    base = paths[0] if len(paths) == 1 and paths[0].is_dir() else None
    for path in paths:
        if path.is_dir():
            files.extend(
                item
                for item in path.rglob("*")
                if item.is_file() and item.suffix.lower() in SUPPORTED_SUFFIXES
            )
        elif path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES:
            files.append(path)
    unique = list(dict.fromkeys(files))
    return sorted(unique, key=_natural_key), base


def collect_files_payload(raw_paths: list[str]) -> dict:
    paths = [Path(path).expanduser() for path in raw_paths]
    files, base = collect_files(paths)
    entries = []
    for path in files:
        name = path.relative_to(base).as_posix() if base else path.name
        entries.append({"path": str(path), "name": name, "stem": path.stem})
    first_input = next(
        (path for path in paths if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES),
        None,
    )
    folder = next((path for path in paths if path.is_dir()), None)
    auto_source = first_input or (files[0] if files else None)
    if folder is not None:
        auto_filename = safe_stem(folder.name)
    else:
        auto_filename = safe_stem(auto_source.stem) if auto_source is not None else ""
    return {
        "files": entries,
        "base": str(base) if base is not None else None,
        "auto_filename": auto_filename,
    }


def file_stat_payload(raw_path: str) -> dict:
    path = Path(raw_path).expanduser()
    return {
        "exists": path.exists(),
        "is_dir": path.is_dir(),
        "is_file": path.is_file(),
    }


def metadata_payload(raw_path: str) -> dict:
    path = Path(raw_path).expanduser()
    if not path.is_file():
        return {"found": False, "metadata": None}
    try:
        if path.suffix.lower() == ".dclg":
            metadata = doclang_to_export(path.read_text(encoding="utf-8"), path.name).metadata
        elif path.suffix.lower() in {".html", ".htm"}:
            metadata = import_html_document(path.name, path.read_bytes()).metadata
        else:
            return {"found": False, "metadata": None}
    except Exception:
        return {"found": False, "metadata": None}
    if metadata is None:
        return {"found": False, "metadata": None}
    return {"found": True, "metadata": _metadata_dict(metadata)}


def _find_session(raw_path: str) -> tuple[OcrSession | None, bool]:
    target = Path(raw_path).expanduser()
    session = OcrSession.open(target)
    if session is None:
        base = target if target.is_dir() else target.parent
        if base.name == ARCHIVE_DIR:
            candidates = sorted(
                (path for path in base.glob("*") if (path / SESSION_MANIFEST).is_file()),
                reverse=True,
            )
        else:
            candidates = OcrSession.archives(base)
        for candidate in candidates:
            session = OcrSession.open_archive(candidate)
            if session is not None:
                break
    if session is None:
        return None, False
    archive = session.root.parent.name == ARCHIVE_DIR or session.root.name.startswith(SESSION_DIR + "-")
    return session, archive


def session_inspect_payload(raw_path: str) -> dict:
    session, archive = _find_session(raw_path)
    if session is None:
        return {"found": False}
    output_root = session.root.parent.parent if session.root.parent.name == ARCHIVE_DIR else session.root.parent
    html_paths = [str(path) for path in session.html_paths()]
    return {
        "found": True,
        "root": str(session.root),
        "output_root": str(output_root),
        "archive": archive,
        "source": session.source,
        "full_workflow": bool(session.full_workflow),
        "summary": session.summary(),
        "progress": session.progress(),
        "log_path": str(session.log_path()),
        "html_paths": html_paths,
        "can_resume": not archive,
        "can_ready": bool(html_paths),
    }


def session_archive_payload(raw_path: str) -> dict:
    session, archive = _find_session(raw_path)
    if session is None:
        return {"found": False, "archived": None}
    archived = None if archive else session.archive()
    output_root = session.root.parent.parent if session.root.parent.name == ARCHIVE_DIR else session.root.parent
    return {
        "found": True,
        "archive": archive,
        "archived": str(archived) if archived is not None else None,
        "root": str(session.root),
        "output_root": str(output_root),
    }


def session_discard_payload(raw_output_dir: str) -> dict:
    output = Path(raw_output_dir).expanduser()
    session = OcrSession.find(output)
    if session is None:
        return {"discarded": False}
    session.stop()
    return {"discarded": True}


def workflow_inspect_payload(raw_output: str) -> dict:
    output = Path(raw_output).expanduser()
    exists = workflow.exists(output)
    manifest = workflow.read_manifest(output) if exists else None
    return {
        "exists": exists,
        "manifest": manifest,
        "stage": manifest.get("stage") if isinstance(manifest, dict) else None,
        "files": len(manifest.get("documents", [])) if isinstance(manifest, dict) else 0,
    }


def workflow_clear_payload(raw_output: str) -> dict:
    workflow.clear(Path(raw_output).expanduser())
    return {"cleared": True}


def _retained_root(output_dir: Path) -> Path:
    return Path(output_dir) / RETAINED_DIR


def _save_retained(
    output_dir: Path,
    documents: list[ExportDocument],
    *,
    stage: str,
    output_format: str,
    filename: str,
    batch: bool,
    metadata: DocumentMetadata | None,
) -> None:
    checkpoint = _retained_root(output_dir)
    docs_dir = checkpoint / "documents"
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
                "raw_text_pages": document.raw_text_pages,
            }
        )
    payload = {
        "stage": stage,
        "format": output_format,
        "filename": filename,
        "batch": bool(batch),
        "metadata": asdict(metadata) if metadata is not None else None,
        "documents": entries,
        "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    temporary = checkpoint / (RETAINED_MANIFEST + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(checkpoint / RETAINED_MANIFEST)


def _load_retained(output_dir: Path) -> tuple[dict, list[ExportDocument]] | None:
    checkpoint = _retained_root(output_dir)
    try:
        data = json.loads((checkpoint / RETAINED_MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    docs_dir = checkpoint / "documents"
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
        try:
            document.source_dpi = int(entry.get("source_dpi") or document.source_dpi)
        except (TypeError, ValueError):
            pass
        raw_text_pages = entry.get("raw_text_pages")
        if isinstance(raw_text_pages, list):
            document.raw_text_pages = [str(page or "") for page in raw_text_pages]
        elif document.source is not None:
            document.raw_text_pages = document_raw_text_pages(document)
        documents.append(document)
    if not documents:
        return None
    return data, documents


def _clear_retained(output_dir: Path) -> None:
    shutil.rmtree(_retained_root(output_dir), ignore_errors=True)


def _emit_result(args, payload: dict) -> None:
    if getattr(args, "events", False):
        print(json.dumps({"type": "result", **payload}, ensure_ascii=False), flush=True)
    else:
        if payload.get("paused"):
            print(f"Wstrzymano na etapie: {payload.get('stage', '')}", flush=True)
        elif payload.get("ok"):
            paths = payload.get("paths") or []
            for path in paths:
                print(f"Zapisano: {path}", flush=True)
            if not paths:
                print("Gotowe.", flush=True)
        else:
            error = payload.get("error") or "; ".join(payload.get("errors") or []) or "Nieznany błąd"
            print(f"Błąd: {error}", flush=True)


def _uploads_from_inputs(inputs: list[Path]) -> tuple[list[tuple[str, Path]], str]:
    files, base = collect_files(inputs)
    if not files:
        raise RuntimeError("Nie znaleziono plików do OCR.")
    uploads = [
        (path.relative_to(base).as_posix() if base is not None else path.name, path)
        for path in files
    ]
    if inputs and inputs[0].is_dir() and len(inputs) == 1:
        default_name = inputs[0].name
    else:
        default_name = files[0].stem
    return uploads, default_name


def run_command(args) -> int:
    from skanllm_cli.cli import _progress_printer, _run_config

    inputs = [Path(value).expanduser().resolve() for value in args.inputs]
    output_root = args.output.expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    stage = getattr(args, "stage", "full")
    ready = bool(getattr(args, "ready", False))
    resume = bool(getattr(args, "resume", False))
    report = _progress_printer(args)
    pause_file = Path(args.pause_file).expanduser() if getattr(args, "pause_file", None) else None

    def should_pause() -> bool:
        return pause_file is not None and pause_file.exists()

    try:
        if ready:
            if not inputs:
                raise RuntimeError("Nie podano plików gotowego OCR.")
            for path in inputs:
                if not path.is_file():
                    raise RuntimeError(f"Plik nie istnieje: {path}")
                if path.suffix.lower() not in READY_SUFFIXES:
                    raise RuntimeError(f"Nieobsługiwany plik gotowego OCR: {path.name}")
            uploads: list[tuple[str, Path]] = []
            ready_paths: list[Path] = inputs
            default_name = inputs[0].stem if inputs else "dokument"
            files: list[Path] = []
        elif not inputs and stage in {"ocr", "full"} and resume:
            uploads = []
            ready_paths = []
            files = []
            default_name = "dokument"
        elif not inputs and stage in {"edit", "export"}:
            uploads = []
            ready_paths = []
            files = []
            default_name = "dokument"
        else:
            uploads, default_name = _uploads_from_inputs(inputs)
            ready_paths = []
            files = [path for _, path in uploads]

        filename = getattr(args, "name", None) or default_name
        batch_arg = getattr(args, "batch", None)
        batch = bool(batch_arg) if batch_arg is not None else False
        if stage == "full" and not ready and not batch and len(files) > 50:
            batch = True

        def make_config(*, fix_flow: bool, auto_edit: bool, auto_export: bool):
            return _run_config(
                args,
                output_dir=output_root,
                filename=filename,
                batch=batch,
                fix_flow=fix_flow,
                auto_edit=auto_edit,
                auto_export=auto_export,
            )

        if stage == "full":
            _clear_retained(output_root)
            config = make_config(
                fix_flow=bool(getattr(args, "fix_flow", True)),
                auto_edit=True,
                auto_export=True,
            )
            try:
                state = runner.run(
                    config,
                    uploads=uploads or None,
                    ready_paths=ready_paths or None,
                    resume=resume,
                    progress=report,
                    should_pause=should_pause,
                    manage_server=bool(getattr(args, "manage_server", False)),
                )
            except runner.RunPaused as paused:
                _emit_result(
                    args,
                    {
                        "ok": True,
                        "paused": True,
                        "stage": paused.stage,
                        "documents": len(paused.state.documents),
                        "errors": paused.state.errors,
                    },
                )
                return 0
            _save_retained(
                output_root,
                state.documents,
                stage="export",
                output_format=config.output_format,
                filename=config.filename,
                batch=config.batch,
                metadata=config.metadata,
            )
            markdown = combine_markdown(document_markdown(document) for document in state.documents)
            payload = state.result()
            payload["markdown"] = markdown[:200000]
            payload["names"] = [safe_stem(document.name) for document in state.documents]
            _emit_result(args, payload)
            return 0 if payload.get("ok") else 1

        if stage == "ocr":
            _clear_retained(output_root)
            config = make_config(
                fix_flow=bool(getattr(args, "fix_flow", True)),
                auto_edit=False,
                auto_export=False,
            )
            state = runner.RunState(config=config)
            try:
                if ready_paths:
                    runner.import_stage(state, ready_paths, progress=report)
                    result_stage = "import"
                else:
                    runner.ocr_stage(
                        state,
                        uploads,
                        progress=report,
                        should_pause=should_pause,
                        manage_server=bool(getattr(args, "manage_server", False)),
                    )
                    result_stage = "ocr"
            except runner.RunPaused as paused:
                _emit_result(
                    args,
                    {
                        "ok": True,
                        "paused": True,
                        "stage": "ocr",
                        "documents": len(paused.state.documents),
                        "errors": paused.state.errors,
                    },
                )
                return 0
            _save_retained(
                output_root,
                state.documents,
                stage=result_stage,
                output_format=config.output_format,
                filename=config.filename,
                batch=config.batch,
                metadata=config.metadata,
            )
            _emit_result(
                args,
                {
                    "ok": not state.errors,
                    "stage": result_stage,
                    "documents": len(state.documents),
                    "names": [safe_stem(document.name) for document in state.documents],
                    "errors": state.errors,
                    "missed_pages": state.missed_pages,
                },
            )
            return 0 if not state.errors else 1

        if stage == "edit":
            loaded = _load_retained(output_root)
            if loaded is None:
                raise RuntimeError("Brak wczytanego OCR do redakcji.")
            manifest, documents = loaded
            config = make_config(
                fix_flow=bool(getattr(args, "fix_flow", True)),
                auto_edit=True,
                auto_export=False,
            )
            state = runner.RunState(config=config, documents=documents, stage=runner.EDIT)
            runner.edit_stage(state, progress=report)
            _save_retained(
                output_root,
                state.documents,
                stage="export",
                output_format=config.output_format,
                filename=config.filename,
                batch=config.batch,
                metadata=config.metadata,
            )
            _emit_result(
                args,
                {
                    "ok": True,
                    "stage": "edit",
                    "documents": len(state.documents),
                    "names": [safe_stem(document.name) for document in state.documents],
                    "errors": state.errors,
                },
            )
            return 0

        if stage == "export":
            loaded = _load_retained(output_root)
            if loaded is None:
                raise RuntimeError("Brak wyniku do ponownego eksportu.")
            _manifest, documents = loaded
            config = make_config(
                fix_flow=bool(getattr(args, "fix_flow", True)),
                auto_edit=False,
                auto_export=True,
            )
            state = runner.RunState(config=config, documents=documents, stage=runner.EXPORT)
            runner.export_stage(state, progress=report)
            _save_retained(
                output_root,
                state.documents,
                stage="export",
                output_format=config.output_format,
                filename=config.filename,
                batch=config.batch,
                metadata=config.metadata,
            )
            payload = state.result()
            payload["names"] = [safe_stem(document.name) for document in state.documents]
            _emit_result(args, payload)
            return 0 if payload.get("ok") else 1

        raise RuntimeError(f"Nieznany etap: {stage}")
    except Exception as error:  # noqa: BLE001 - reported to the frontend/CLI
        _emit_result(args, {"ok": False, "error": str(error)})
        return 1

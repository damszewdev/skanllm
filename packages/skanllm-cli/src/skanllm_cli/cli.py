from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from skanllm_core import __version__, catalog, engines, runner
from skanllm_cli import ui_api
from skanllm_core.config import RunConfig
from skanllm_core.export import EXPORT_FORMATS, PANDOC_FORMATS, DocumentMetadata, ExportDocument, convert_html, safe_stem
from skanllm_core.djvu import DJVU_SUFFIXES, load_pages
from skanllm_core.editors import DEFAULT_EDITOR_MODEL, EDITOR_MODELS
from skanllm_core.i18n import system_language
from skanllm_core.markdown import index_to_markdown
from skanllm_core.llm import model_alias
from skanllm_core.ocr import SURYA_MODEL
from skanllm_core.paths import export_root, export_target, redaction_file
from skanllm_core.pipeline import _load_ready_document, export_bundle
from skanllm_core.server import (
    CONTAINER_NAME,
    DEFAULT_URL,
    MODEL,
    MODEL_ID,
    _natural_key,
    _normalize_url,
    _port_in_use,
    _ramalama,
    _runtime,
    _server_info,
)

MODEL = SURYA_MODEL
MODEL_ID = model_alias(MODEL)

FIX_DEFAULTS = {
    "strip_tokens": True,
    "page_furniture": True,
    "generate_metadata": True,
    "numbered_runs": True,
    "dialogue_lists": True,
    "merge_lines": True,
    "reorder_blocks": True,
    "toc": True,
    "llm_order": True,
    "llm_image_breaks": True,
    "llm_list_levels": True,
    "llm_merge": True,
    "llm_headings": True,
    "llm_metadata": True,
}
def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("wartość musi być dodatnia")
    return number


def _port_number(value: str) -> int:
    number = int(value)
    if not 0 <= number <= 65535:
        raise argparse.ArgumentTypeError("port musi być z zakresu 0-65535")
    return number


def _collect_inputs(input_path: Path, output_root: Path, recursive: bool) -> list[Path]:
    from surya.input.load import SUPPORTED_FILE_EXTENSIONS, discover_input_files

    supported = set(SUPPORTED_FILE_EXTENSIONS) | DJVU_SUFFIXES

    if input_path.is_file():
        if input_path.suffix.lower() not in supported:
            raise RuntimeError(f"Nieobsługiwany typ pliku: {input_path.suffix or '(brak rozszerzenia)'}")
        return [input_path]

    files = [Path(path) for path in discover_input_files(str(input_path), recursive=recursive)]
    pattern = "**/*" if recursive else "*"
    known = {path.resolve() for path in files}
    for candidate in input_path.glob(pattern):
        if candidate.is_file() and candidate.suffix.lower() in DJVU_SUFFIXES and candidate.resolve() not in known:
            files.append(candidate)
            known.add(candidate.resolve())
    if output_root != input_path and output_root.is_relative_to(input_path):
        files = [path for path in files if not path.is_relative_to(output_root)]
    files.sort(key=_natural_key)
    if not files:
        raise RuntimeError(f"Nie znaleziono PDF-ów ani obrazów w: {input_path}")
    return files


def _combined_target(input_path: Path, output_root: Path) -> Path | None:
    """Name the merged document after its input folder instead of a fixed word."""

    if not input_path.is_dir():
        return None
    stem = safe_stem(input_path.name)
    if stem.casefold() == "index":
        stem = f"{stem}-dokument"
    return output_root / f"{stem}.md"


def _allocate_outputs(files: list[Path], input_path: Path, output_root: Path) -> list[Path]:
    used = {output_root / "index.md"}
    combined = _combined_target(input_path, output_root)
    if combined is not None:
        used.add(combined)
    outputs = []
    for source in files:
        relative = Path(source.name) if input_path.is_file() else source.relative_to(input_path)
        target = output_root / relative.with_suffix(".md")
        if target in used:
            extension = source.suffix.lstrip(".").lower()
            target = output_root / relative.with_name(f"{relative.stem}-{extension}.md")
        serial = 2
        while target in used:
            target = output_root / relative.with_name(f"{relative.stem}-{source.suffix.lstrip('.').lower()}-{serial}.md")
            serial += 1
        used.add(target)
        outputs.append(target)
    return outputs


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _source_name(source: Path, input_path: Path) -> str:
    return source.name if input_path.is_file() else source.relative_to(input_path).as_posix()


def _model_for(args: argparse.Namespace) -> str:
    engine = getattr(args, "engine", "surya")
    return getattr(args, "model", None) or engines.default_model(engine)


def _fixes_from_args(args: argparse.Namespace) -> dict:
    fixes = dict(FIX_DEFAULTS)
    for key in fixes:
        value = getattr(args, f"fix_{key}", None)
        if value is not None:
            fixes[key] = value
    return fixes


def _metadata_from_args(args: argparse.Namespace) -> DocumentMetadata | None:
    values = {
        "kind": getattr(args, "kind", "") or "",
        "title": getattr(args, "title", "") or "",
        "author": getattr(args, "author", "") or "",
        "publisher": getattr(args, "publisher", "") or "",
        "year": getattr(args, "year", "") or "",
        "identifier": getattr(args, "identifier", "") or "",
        "cover": getattr(args, "cover", "") or "",
    }
    language = getattr(args, "language", None)
    if language == "system":
        language = system_language()
    if not any(values.values()) and not language:
        return None
    cover = values["cover"]
    if cover and not cover.startswith(("file:", "url:")):
        values["cover"] = f"file:{Path(cover).expanduser().resolve()}"
    return DocumentMetadata(**values, language=language or "pl")


def _progress_printer(args: argparse.Namespace):
    verbose = bool(getattr(args, "verbose", False))
    quiet = bool(getattr(args, "quiet", False))
    events_only = bool(getattr(args, "events", False))
    page_line = [False]

    if events_only:
        def report_events(event: dict) -> None:
            print(json.dumps(event, ensure_ascii=False), flush=True)

        return report_events

    def report(event: dict) -> None:
        if quiet:
            return
        kind = event.get("type")
        if kind == "pdf-progress":
            if verbose:
                print(
                    f"\r  PDF: {event.get('name', '')} {event.get('current', 0)}/{event.get('total', 0)}",
                    end="",
                    flush=True,
                )
            return
        if kind == "page-progress":
            if verbose:
                page_line[0] = True
                print(
                    f"\r  {event.get('processed_pages', 0)}/{event.get('total_pages', 0)} stron",
                    end="",
                    flush=True,
                )
            return
        if page_line[0]:
            print()
            page_line[0] = False
        if kind == "edit-start":
            print(
                f"Redakcja: {event.get('documents', 0)} dok., {event.get('pages', 0)} stron",
                flush=True,
            )
            return
        if kind == "edit-document":
            print(
                f"  dokument {int(event.get('index', 0)) + 1}/{event.get('total', 0)}: "
                f"{event.get('name', '')} ({event.get('pages', 0)} str.)",
                flush=True,
            )
            return
        if kind in {"file-start", "file-done", "file-error", "flow-stage", "flow-warning", "model-stage", "output-stage", "ocr-done", "paused", "missed-pages"}:
            name = event.get("name") or event.get("stage") or event.get("message") or ""
            if kind == "file-start":
                print(f"OCR: {name}", flush=True)
            elif kind == "file-done":
                print(f"  gotowe: {name}", flush=True)
            elif kind == "file-error":
                print(f"  błąd: {name}: {event.get('error', '')}", file=sys.stderr, flush=True)
            elif kind == "flow-warning":
                print(f"  uwaga: {event.get('message', '')}", file=sys.stderr, flush=True)
            elif kind == "paused":
                print(f"  {event.get('message', 'wstrzymano')}", flush=True)
            elif kind == "missed-pages":
                print(f"  {event.get('stage', 'Ponawiam OCR pominiętych stron')}: {event.get('name', '')}", flush=True)
            elif name:
                print(f"  {name}", flush=True)

    return report


def _run_config(
    args: argparse.Namespace,
    *,
    output_dir: Path,
    filename: str,
    batch: bool = False,
    fix_flow: bool = False,
    auto_edit: bool = True,
    auto_export: bool = True,
) -> RunConfig:
    """Translate parsed CLI arguments into the one pipeline configuration."""

    return RunConfig(
        output_format=getattr(args, "format", "markdown"),
        output_dir=output_dir,
        filename=filename,
        engine=getattr(args, "engine", "surya"),
        model=_model_for(args),
        ocr_url=getattr(args, "url", DEFAULT_URL),
        parallel=getattr(args, "parallel", 4),
        dpi=getattr(args, "dpi", 192),
        batch=batch,
        pandoc_chunk_pages=getattr(args, "pandoc_chunk_pages", 50),
        webp_images=bool(getattr(args, "webp_images", True)),
        two_bit_input=bool(getattr(args, "two_bit_input", False)),
        two_bit_images=bool(getattr(args, "two_bit_images", False)),
        two_bit_cover=bool(getattr(args, "two_bit_cover", False)),
        grounding=bool(getattr(args, "grounding", True)),
        fix_flow=fix_flow,
        flow_qwen=bool(getattr(args, "ai_edit", True)),
        flow_model=getattr(args, "editor", DEFAULT_EDITOR_MODEL),
        flow_thinking=bool(getattr(args, "thinking", False)),
        auto_unload=True,
        keep_ocr_formats=bool(getattr(args, "keep_ocr_formats", True)),
        fixes=_fixes_from_args(args),
        metadata=_metadata_from_args(args),
        resume=bool(getattr(args, "resume", False)),
        repair_empty=bool(getattr(args, "repair_empty", True)),
        force_missed_ocr=bool(getattr(args, "force_missed_ocr", False)),
        fallback_ocr=bool(getattr(args, "fallback_ocr", False)),
        fallback_engine_2=str(getattr(args, "fallback_model_2", "chandra") or ""),
        fallback_engine_3=str(getattr(args, "fallback_model_3", "pleias") or ""),
        auto_edit=auto_edit,
        auto_export=auto_export,
    )


def _write_documents(documents: list[ExportDocument], config: RunConfig, name: str, progress=None) -> Path | None:
    if not documents or config.output_dir is None:
        return None
    return export_bundle(
        documents,
        config.output_dir,
        config.output_format,
        name,
        chunk_pages=config.pandoc_chunk_pages,
        webp_images=config.webp_images,
        two_bit_images=config.two_bit_images,
        two_bit_cover=config.two_bit_cover,
        include_images=config.grounding,
        keep_ocr_formats=config.keep_ocr_formats,
        progress=progress,
    )


def _export_target(output_root: Path, target_md: Path, output_format: str) -> Path:
    relative = target_md.relative_to(output_root) if target_md.is_relative_to(output_root) else Path(target_md.name)
    return export_target(output_root, relative, output_format)


def _load_skipped_document(output_root: Path, target_md: Path, source: Path | None = None) -> ExportDocument | None:
    stem = safe_stem(target_md.stem)
    candidates = [
        redaction_file(output_root, stem, ".dclg"),
        redaction_file(output_root, stem, ".html"),
        target_md.with_suffix(".dclg"),
        target_md.with_suffix(".html"),
    ]
    document = None
    for candidate in candidates:
        if candidate.is_file():
            try:
                document = _load_ready_document(candidate)
                break
            except Exception:
                continue
    if document is None:
        for candidate in (
            export_root(output_root) / f"{stem}.md",
            target_md.with_suffix(".md"),
        ):
            if candidate.is_file():
                document = ExportDocument(target_md.name, [], markdown_pages=[candidate.read_text(encoding="utf-8")])
                break
    if document is not None and source is not None:
        from skanllm_core.export import document_raw_text_pages

        document.source = Path(source)
        if document.raw_text_pages is None:
            document.raw_text_pages = document_raw_text_pages(document)
    return document


def _document_stem(target_md: Path) -> str:
    return safe_stem(target_md.stem)


def _ocr(args: argparse.Namespace) -> int:
    input_path = args.input.expanduser().resolve()
    output_root = args.output.expanduser().resolve()
    if not input_path.exists():
        raise RuntimeError(f"Ścieżka wejściowa nie istnieje: {input_path}")

    output_format = getattr(args, "format", "markdown")
    engine = getattr(args, "engine", "surya")
    overwrite = bool(getattr(args, "overwrite", False))
    recursive = bool(getattr(args, "recursive", True))
    batch = getattr(args, "batch", None)
    if batch is None:
        batch = input_path.is_dir()

    files = _collect_inputs(input_path, output_root, recursive)
    outputs = _allocate_outputs(files, input_path, output_root)
    output_root.mkdir(parents=True, exist_ok=True)

    pending: list[tuple[Path, Path, str]] = []
    skipped: list[tuple[Path, Path, str]] = []
    for source, target_md in zip(files, outputs):
        target = _export_target(output_root, target_md, output_format)
        item = (source, target_md, _source_name(source, input_path))
        if overwrite or not target.exists():
            pending.append(item)
        else:
            skipped.append(item)

    errors: list[str] = []
    report = _progress_printer(args)
    config = _run_config(
        args,
        output_dir=output_root,
        filename=getattr(args, "name", None) or (input_path.name if input_path.is_dir() else files[0].stem),
        batch=batch and len(pending) > 1,
        fix_flow=bool(getattr(args, "fix_flow", True)),
        auto_edit=False,
        auto_export=False,
    ).replace(resume=bool(getattr(args, "resume", False)) and not overwrite)
    state = runner.RunState(config=config)

    if pending:
        runner.ocr_stage(
            state,
            [(name, source) for source, _target, name in pending],
            progress=report,
            manage_server=bool(getattr(args, "manage_server", False)),
        )
        errors.extend(state.errors)
    captured = state.documents

    by_name = {name: (source, target_md) for source, target_md, name in pending}
    for document in captured:
        source_target = by_name.get(document.name)
        if source_target is None:
            continue
        source, _target_md = source_target
        if (
            getattr(document, "pages", None)
            and document.pages[0][0] is None
            and len(document.pages) <= 40
        ):
            render_dpi = 400 if engine == "lighton" else getattr(args, "dpi", 192)
            images = load_pages(source, render_dpi)
            if len(images) == len(document.pages):
                document.pages = list(zip(images, [blocks for _, blocks in document.pages]))

    if getattr(args, "fix_flow", True) and captured:
        try:
            runner.edit_stage(state, progress=report)
        except Exception as error:
            errors.append(f"poprawki: {error}")

    if not captured and not skipped:
        print(f"Nie znaleziono plików do OCR w: {input_path}", file=sys.stderr)
        return 1

    if getattr(args, "no_export", False):
        for document in captured:
            _source, target_md = by_name.get(document.name, (None, None))
            if target_md is None:
                continue
            target = _write_documents([document], config.replace(output_format="doclang"), _document_stem(target_md), progress=report)
            if target:
                print(f"DocLang: {target}", flush=True)
        if not captured and skipped:
            print("Wszystkie pliki były już rozpoznane; użyj --overwrite, aby je odświeżyć.", flush=True)
        return 1 if errors else 0

    completed: list[tuple[str, Path]] = []
    written = 0
    if batch:
        documents_by_name = {document.name: document for document in captured}
        used_stems: set[str] = set()
        for source, target_md, name in [*pending, *skipped]:
            document = documents_by_name.get(name)
            if document is None:
                if (target := _export_target(output_root, target_md, output_format)).exists():
                    completed.append((name, target))
                continue
            stem = _document_stem(target_md)
            base = stem
            serial = 2
            while stem.casefold() in used_stems:
                stem = f"{base}-{serial}"
                serial += 1
            used_stems.add(stem.casefold())
            target = _write_documents([document], config, stem, progress=report)
            if target is not None:
                completed.append((name, target))
                written += 1
                print(f"Zapisano: {target}", flush=True)
        if input_path.is_dir() and completed:
            results_root = export_root(output_root)
            index = index_to_markdown(input_path.name, completed, results_root)
            _write(results_root / "index.md", index)
            print(f"Indeks: {results_root / 'index.md'}", flush=True)
    else:
        documents: list[ExportDocument] = []
        for source, target_md, name in [*pending, *skipped]:
            document = next((item for item in captured if item.name == name), None)
            if document is None:
                document = _load_skipped_document(output_root, target_md, source)
            if document is not None:
                documents.append(document)
        combined_name = getattr(args, "name", None) or (input_path.name if input_path.is_dir() else Path(files[0].name).stem)
        target = _write_documents(documents, config, combined_name, progress=report)
        if target is not None:
            written = 1
            print(f"Zapisano: {target}", flush=True)

    if input_path.is_dir() and batch and (captured or skipped) and output_format != "pdf":
        documents: list[ExportDocument] = []
        for source, target_md, name in [*pending, *skipped]:
            document = next((item for item in captured if item.name == name), None)
            if document is None:
                document = _load_skipped_document(output_root, target_md, source)
            if document is not None:
                documents.append(document)
        combined_name = getattr(args, "name", None) or input_path.name
        combined = _write_documents(documents, config, combined_name, progress=report)
        if combined is not None:
            print(f"Scalono: {combined}", flush=True)

    if errors:
        from skanllm_core.session import OcrSession

        pending_session = OcrSession.find(output_root)
        if pending_session is not None:
            print(f"Przerwana sesja zachowana do wznowienia: {pending_session.root}", file=sys.stderr)
    print(
        f"Gotowe: {written} zapisanych, {len(skipped)} pominiętych, {len(errors)} błędów.",
        flush=True,
    )
    return 1 if errors else 0


def _run_ready(args: argparse.Namespace, *, do_edit: bool) -> int:
    paths = [path.expanduser().resolve() for path in args.inputs]
    if not paths:
        raise RuntimeError("Nie podano plików gotowego OCR.")
    for path in paths:
        if not path.is_file():
            raise RuntimeError(f"Plik nie istnieje: {path}")
        if path.suffix.lower() not in {".html", ".htm", ".dclg"}:
            raise RuntimeError(f"Nieobsługiwany plik gotowego OCR: {path.name}")

    output_root = args.output.expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    filename = getattr(args, "name", None) or paths[0].stem
    report = _progress_printer(args)
    config = _run_config(
        args,
        output_dir=output_root,
        filename=filename,
        fix_flow=bool(getattr(args, "fix_flow", True)),
        auto_edit=False,
        auto_export=False,
    )
    state = runner.RunState(config=config)
    runner.import_stage(state, paths, progress=report)
    errors = list(state.errors)
    if do_edit and getattr(args, "fix_flow", True) and state.documents:
        try:
            runner.edit_stage(state, progress=report)
        except Exception as error:
            errors.append(f"poprawki: {error}")

    if not state.documents:
        for error in errors:
            print(f"Błąd: {error}", file=sys.stderr)
        return 1
    if getattr(args, "no_export", False):
        target = _write_documents(state.documents, config.replace(output_format="doclang"), filename, progress=report)
    else:
        target = _write_documents(state.documents, config, filename, progress=report)
    if target is not None:
        print(f"Zapisano: {target}", flush=True)
    for error in errors:
        print(f"Błąd: {error}", file=sys.stderr)
    return 1 if errors else 0


def _edit(args: argparse.Namespace) -> int:
    return _run_ready(args, do_edit=True)


def _export(args: argparse.Namespace) -> int:
    return _run_ready(args, do_edit=False)


def _models(args: argparse.Namespace) -> int:
    action = getattr(args, "action", "list")
    if action == "install":
        catalog.install_model(
            args.name,
            lambda text: print(text, flush=True),
            accept_license=bool(getattr(args, "accept_license", False)),
        )
        print(f"Model gotowy: {args.name}", flush=True)
        return 0
    if action == "remove":
        catalog.remove_model(args.name)
        print(f"Usunięto model: {args.name}", flush=True)
        return 0

    rows = ui_api.models_rows()
    if getattr(args, "json", False):
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    for row in rows:
        print(f"{row['status']:10} {row['size']:>10}  {row['role']:12} {row['model']}")
    return 0


def _serve(args: argparse.Namespace) -> int:
    ramalama = _ramalama()
    _runtime()
    model = args.model
    alias = model_alias(model)
    lighton = "lightonocr" in model.casefold()
    chandra = "chandra-ocr" in model.casefold()
    qwen_vision = lighton or chandra
    ctx_size = args.ctx_size or (65536 if chandra else 18000 if lighton else 98304)
    url = _normalize_url(f"http://127.0.0.1:{args.port}/v1")
    healthy, models = _server_info(url)
    if healthy:
        if alias not in models:
            raise RuntimeError(f"Port {args.port} jest zajęty przez inny serwer. Modele: {models}")
        print(f"Serwer {alias} już działa pod {url}")
        return 0

    if _port_in_use(args.port):
        raise RuntimeError(f"Port {args.port} jest już zajęty.")

    subprocess.run([ramalama, "pull", model], check=True)
    runtime_args = f"--jinja --parallel {args.parallel}"
    if not qwen_vision:
        runtime_args += " --special --image-min-tokens 1024"
    elif chandra:
        runtime_args += " --image-min-tokens 1024"
    command = [
        ramalama,
        "serve",
        "--name",
        CONTAINER_NAME,
        "--host",
        "127.0.0.1",
        "--port",
        str(args.port),
        "--ctx-size",
        str(ctx_size),
        "--temp",
        "0.2" if lighton else "0",
        "--backend",
        args.backend,
        "--ngl",
        args.ngl,
        "--pull",
        args.pull,
        "--webui",
        "off",
        f"--runtime-args={runtime_args}",
    ]
    if qwen_vision:
        command.extend(["--thinking", "off"])
    if qwen_vision and args.mtp is not False:
        command.extend(["--spec-type", "draft-mtp", "--spec-draft-n-max", "3"])
    if getattr(args, "image", None):
        command.extend(["--image", str(args.image)])
    elif chandra:
        image = "ghcr.io/ggml-org/llama.cpp:full-rocm" if args.backend == "rocm" else "ghcr.io/ggml-org/llama.cpp:full-vulkan"
        command.extend(["--image", image])
    if getattr(args, "model_draft", None):
        command.extend(["--model-draft", str(args.model_draft)])
    if getattr(args, "spec_type", None):
        command.extend(["--spec-type", str(args.spec_type)])
    if args.detach:
        command.append("--detach")
    command.append(model)
    subprocess.run(command, check=True)

    if args.detach:
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            healthy, models = _server_info(url)
            if healthy and alias in models:
                print(f"Serwer {alias} działa pod {url}")
                return 0
            time.sleep(2)
        logs = subprocess.run(
            [shutil.which("podman") or shutil.which("docker"), "logs", "--tail", "80", CONTAINER_NAME],
            capture_output=True,
            text=True,
        )
        raise RuntimeError(f"Serwer nie wystartował w ciągu 300 sekund.\n{logs.stdout}{logs.stderr}")
    return 0


def _info(args: argparse.Namespace) -> int:
    payload = ui_api.info_payload()
    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    print(f"skanLLM {payload['version']}")
    for engine in payload["engines"]:
        print(f"{engine['key']:18} {engine['settings_label']}")
    for editor in payload["editors"]:
        print(f"{editor['key']:18} {editor['label']}")
    return 0


def _files_collect(args: argparse.Namespace) -> int:
    payload = ui_api.collect_files_payload([str(path) for path in args.paths])
    print(json.dumps(payload, ensure_ascii=False, indent=2 if getattr(args, "json", False) else None))
    return 0


def _files_stat(args: argparse.Namespace) -> int:
    payload = ui_api.file_stat_payload(str(args.path))
    print(json.dumps(payload, ensure_ascii=False, indent=2 if getattr(args, "json", False) else None))
    return 0


def _metadata_inspect(args: argparse.Namespace) -> int:
    payload = ui_api.metadata_payload(str(args.path))
    print(json.dumps(payload, ensure_ascii=False, indent=2 if getattr(args, "json", False) else None))
    return 0


def _session_inspect(args: argparse.Namespace) -> int:
    payload = ui_api.session_inspect_payload(str(args.path))
    print(json.dumps(payload, ensure_ascii=False, indent=2 if getattr(args, "json", False) else None))
    return 0


def _session_archive(args: argparse.Namespace) -> int:
    payload = ui_api.session_archive_payload(str(args.path))
    print(json.dumps(payload, ensure_ascii=False, indent=2 if getattr(args, "json", False) else None))
    return 0


def _session_discard(args: argparse.Namespace) -> int:
    payload = ui_api.session_discard_payload(str(args.path))
    print(json.dumps(payload, ensure_ascii=False, indent=2 if getattr(args, "json", False) else None))
    return 0


def _workflow_inspect(args: argparse.Namespace) -> int:
    payload = ui_api.workflow_inspect_payload(str(args.output))
    print(json.dumps(payload, ensure_ascii=False, indent=2 if getattr(args, "json", False) else None))
    return 0


def _workflow_clear(args: argparse.Namespace) -> int:
    payload = ui_api.workflow_clear_payload(str(args.output))
    print(json.dumps(payload, ensure_ascii=False, indent=2 if getattr(args, "json", False) else None))
    return 0


def _run(args: argparse.Namespace) -> int:
    return ui_api.run_command(args)


def _stop(_args: argparse.Namespace) -> int:
    subprocess.run([_ramalama(), "stop", CONTAINER_NAME, "--ignore"], check=True)
    return 0


def _doctor(_args: argparse.Namespace) -> int:
    print("Doctor: szukam narzędzi", flush=True)
    ramalama = shutil.which("ramalama")
    print(f"Ramalama: {ramalama or 'brak'}", flush=True)
    runtime = shutil.which("podman") or shutil.which("docker")
    print(f"Podman/Docker: {runtime or 'brak'}", flush=True)
    healthy, models = _server_info(DEFAULT_URL)
    print(f"Serwer {DEFAULT_URL}: {'OK' if healthy else 'niedostępny'}")
    if models:
        print(f"Modele: {', '.join(models)}")
    for engine in engines.all():
        try:
            print(engine.doctor_line(), flush=True)
        except Exception as error:
            print(f"{engine.label}: nie sprawdzono ({error})")
    return 0 if ramalama and runtime else 1


def _recover(args: argparse.Namespace) -> int:
    from skanllm_core.recovery import restore, scan, summary

    folder = args.folder.expanduser().resolve()
    if not folder.is_dir():
        raise RuntimeError(f"Katalog nie istnieje: {folder}")
    artifacts = scan(folder)
    if not artifacts:
        print(f"Nie znaleziono checkpointów OCR w: {folder}")
        return 1
    stats = summary(artifacts)
    print(f"Znaleziono {stats['files']} plików w {stats['checkpoints']} checkpointach, {stats['pages']} stron.")
    for item in artifacts:
        state = "gotowe" if item.complete else "częściowe"
        print(f"  [{item.age}] {item.name} — {item.pages} str., {state}")
    if args.list:
        return 0
    output = (args.output or folder / "recovered").expanduser().resolve()
    restored = restore(artifacts, output, args.format)
    for path in restored:
        print(f"Zapisano: {path}")
    print(f"Odzyskano {len(restored)} plików do {output}")
    return 0


def _doclang(args) -> int:
    from skanllm_core.doclang import doclang_to_html, validate_doclang
    from skanllm_core.doclang_rules import derive_toc, normalize_doclang

    source = args.input
    xml = normalize_doclang(source.read_text(encoding="utf-8"))
    validate_doclang(xml)
    entries = derive_toc(xml)
    toc_depth = max((entry["level"] for entry in entries), default=6)
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    stem = safe_stem(source.stem)
    html_path = output / f"{stem}.html"
    html_path.write_text(doclang_to_html(xml), encoding="utf-8")
    print(f"Zapisano: {html_path}")
    if args.format == "html":
        return 0
    target = output / f"{stem}.{args.format}"
    convert_html(
        [html_path],
        target,
        args.format,
        chunk_pages=args.chunk_pages,
        toc=bool(entries),
        toc_depth=toc_depth,
    )
    print(f"Zapisano: {target}")
    return 0


def _shrink(args: argparse.Namespace) -> int:
    from skanllm_core.doclang import shrink_doclang_images, validate_doclang

    source = args.input.expanduser().resolve()
    if not source.is_file():
        raise RuntimeError(f"Plik nie istnieje: {source}")
    target = (args.output or source.with_name(f"{source.stem}-small{source.suffix}")).expanduser().resolve()
    if target == source:
        raise RuntimeError("Plik wyjściowy nie może być tym samym plikiem.")
    result = shrink_doclang_images(source, target, webp=args.webp, drop_page_images=args.drop_page_images)
    if result["after"] <= 200_000_000:
        from skanllm_core.doclang_rules import normalize_doclang

        xml = normalize_doclang(target.read_text(encoding="utf-8"))
        validate_doclang(xml)
        target.write_text(xml, encoding="utf-8")
    else:
        print("Pominięto normalizację i walidację dużego pliku.")
    print(
        f"Przekonwertowano {result['converted']} obrazów strony, pominięto {result['kept']}, "
        f"usunięto skanów strony: {result['dropped']}."
    )
    print(f"Rozmiar: {result['before'] / 1e9:.2f} GB → {result['after'] / 1e9:.2f} GB")
    print(f"Zapisano: {target}")
    return 0


def _prepare_streams() -> None:
    """Keep Polish output from crashing on a legacy Windows console code page."""

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def _add_output_options(parser: argparse.ArgumentParser, *, stageable: bool = True) -> None:
    parser.add_argument("-o", "--output", type=Path, default=Path("output"), help="katalog wyników")
    parser.add_argument("--format", choices=sorted(EXPORT_FORMATS), default="markdown", help="format dokumentu wyjściowego")
    parser.add_argument("--name", default=None, help="nazwa dokumentu wyjściowego")
    parser.add_argument("--webp-images", action=argparse.BooleanOptionalAction, default=True, help="konwertuj obrazy do WebP")
    parser.add_argument(
        "--doclang",
        "--keep-ocr-formats",
        dest="keep_ocr_formats",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="zapisz dodatkowy .dclg w redaction/ (HTML po redakcji powstaje zawsze)",
    )
    parser.add_argument("--pandoc-chunk-pages", type=_positive_int, default=50)
    if stageable:
        parser.add_argument("--no-export", action="store_true", help="zatrzymaj na OCR/edycji i zapisz tylko DocLang")


def _add_ocr_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--engine", choices=engines.NAMES, default="surya", help="silnik OCR")
    parser.add_argument("--model", default=None, help="model (domyślnie zależny od silnika)")
    parser.add_argument("--url", default=os.environ.get("SURYA_INFERENCE_URL", DEFAULT_URL))
    parser.add_argument("--dpi", type=_positive_int, default=192, help="DPI podczas renderowania PDF")
    parser.add_argument("--parallel", type=_positive_int, default=4, help="liczba równoległych zapytań / chunków")
    parser.add_argument("--grounding", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--two-bit-input", action=argparse.BooleanOptionalAction, default=False, help="podawaj stronom OCR obrazy zredukowane do 2 bitów (4 poziomów szarości)")
    parser.add_argument("--two-bit-images", action=argparse.BooleanOptionalAction, default=False, help="zapisuj obrazy w wynikach jako 2-bitowe PNG")
    parser.add_argument("--two-bit-cover", action=argparse.BooleanOptionalAction, default=False, help="zapisuj okładkę EPUB jako 2-bitowy PNG")
    parser.add_argument("--repair-empty", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument(
        "--force-missed-ocr",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="po zakończeniu OCR ponów strony bez treści (do 3 pętli)",
    )
    parser.add_argument(
        "--fallback-ocr",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="gdy bieżący model nie odzyska pominiętych stron, użyj modeli zapasowych",
    )
    parser.add_argument(
        "--fallback-model-2",
        choices=engines.NAMES,
        default="chandra",
        help="model drugiego rzutu dla pominiętych stron (domyślnie chandra, 1 strona naraz)",
    )
    parser.add_argument(
        "--fallback-model-3",
        choices=engines.NAMES,
        default="pleias",
        help="model trzeciego rzutu dla pominiętych stron (domyślnie pleias)",
    )
    parser.add_argument("--recursive", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--overwrite", action="store_true", help="nadpisz istniejące pliki")
    parser.add_argument("--resume", action="store_true", help="wznów przerwaną sesję OCR z katalogu wyników")
    parser.add_argument("--batch", action=argparse.BooleanOptionalAction, default=None, help="osobny plik na każdy dokument (domyślnie dla folderu)")
    parser.add_argument("--manage-server", action=argparse.BooleanOptionalAction, default=False, help="automatycznie uruchom i zwolnij lokalny serwer OCR")


def _add_metadata_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--kind", default="", help="typ dokumentu, np. book")
    parser.add_argument("--title", default="", help="tytuł")
    parser.add_argument("--author", default="", help="autor")
    parser.add_argument("--publisher", default="", help="wydawca")
    parser.add_argument("--year", default="", help="rok")
    parser.add_argument("--identifier", default="", help="ISBN/DOI/inny identyfikator")
    parser.add_argument("--language", default=None, help="język dokumentu (np. pl, en, system)")
    parser.add_argument("--cover", default="", help="okładka: ścieżka, file:/... albo url:...")


def _add_fix_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--fix", dest="fix_flow", action=argparse.BooleanOptionalAction, default=True, help="uruchom poprawki po OCR")
    for key, _default in FIX_DEFAULTS.items():
        parser.add_argument(
            f"--{key.replace('_', '-')}",
            dest=f"fix_{key}",
            action=argparse.BooleanOptionalAction,
            default=None,
            help=f"poprawka {key}",
        )


def _add_edit_options(parser: argparse.ArgumentParser, *, include_server: bool = True) -> None:
    parser.add_argument("--edit", dest="ai_edit", action=argparse.BooleanOptionalAction, default=True, help="użyj redaktora AI")
    parser.add_argument("--editor", choices=sorted(EDITOR_MODELS), default=DEFAULT_EDITOR_MODEL, help="model redaktora AI")
    parser.add_argument("--thinking", action=argparse.BooleanOptionalAction, default=False, help="tryb myślenia redaktora")
    if include_server:
        parser.add_argument("--url", default=os.environ.get("SURYA_INFERENCE_URL", DEFAULT_URL))
        parser.add_argument("--parallel", type=_positive_int, default=4)


def _add_output_verbosity(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--verbose", action="store_true", help="pokazuj postęp stron")
    parser.add_argument("--quiet", action="store_true", help="bez komunikatów postępu")
    parser.add_argument("--events", action="store_true", help="wypisuj postęp jako linie JSON (NDJSON) dla agentów")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="skanllm",
        description="Minimalny backend skanLLM: lokalny OCR, redakcja AI, eksport i CLI dla agentów.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="uruchom serwer Surya/LightOnOCR/Chandra w Ramalama")
    serve.add_argument("-d", "--detach", action="store_true", help="działaj w tle")
    serve.add_argument("--port", type=_positive_int, default=8080)
    serve.add_argument("--model", default=MODEL, help="model HF/GGUF, np. LightOnOCR Q4_K_M")
    serve.add_argument("--mtp", action=argparse.BooleanOptionalAction, default=None, help="MTP dla LightOnOCR/Chandra, domyślnie włączone")
    serve.add_argument("--ctx-size", type=_positive_int, default=None)
    serve.add_argument("--parallel", type=_positive_int, default=4)
    serve.add_argument("--backend", choices=["auto", "vulkan", "rocm"], default="auto")
    serve.add_argument("--ngl", default="auto")
    serve.add_argument("--pull", choices=["always", "missing", "never", "newer"], default="missing")
    serve.add_argument("--image", default=None, help="obraz OCI llama.cpp (Chandra domyślnie używa ghcr.io/ggml-org/llama.cpp)")
    serve.add_argument("--model-draft", default=None, help="model draft dla speculative decoding")
    serve.add_argument("--spec-type", default=None, help="typ speculative decoding, np. draft-dflash")
    serve.set_defaults(func=_serve)

    ocr = commands.add_parser("ocr", help="rozpoznaj PDF/obrazy i opcjonalnie popraw, wyeksportuj")
    ocr.add_argument("input", type=Path, help="plik PDF/obraz lub folder")
    _add_output_options(ocr)
    _add_ocr_options(ocr)
    _add_metadata_options(ocr)
    _add_fix_options(ocr)
    _add_edit_options(ocr, include_server=False)
    _add_output_verbosity(ocr)
    ocr.set_defaults(func=_ocr)

    ready = commands.add_parser("ready", help="wczytaj gotowy HTML/DocLang, popraw i wyeksportuj")
    ready.add_argument("inputs", nargs="+", type=Path, help="pliki .html/.htm/.dclg")
    _add_output_options(ready)
    _add_metadata_options(ready)
    _add_fix_options(ready)
    _add_edit_options(ready)
    _add_output_verbosity(ready)
    ready.set_defaults(func=_edit)

    edit = commands.add_parser("edit", help="popraw gotowy HTML/DocLang i wyeksportuj")
    edit.add_argument("inputs", nargs="+", type=Path, help="pliki .html/.htm/.dclg")
    _add_output_options(edit)
    _add_metadata_options(edit)
    _add_fix_options(edit)
    _add_edit_options(edit)
    _add_output_verbosity(edit)
    edit.set_defaults(func=_edit)

    export = commands.add_parser("export", help="wyeksportuj gotowy HTML/DocLang bez poprawek")
    export.add_argument("inputs", nargs="+", type=Path, help="pliki .html/.htm/.dclg")
    _add_output_options(export, stageable=False)
    _add_metadata_options(export)
    _add_output_verbosity(export)
    export.set_defaults(func=_export)

    models = commands.add_parser("models", help="lista, pobieranie i usuwanie modeli")
    model_commands = models.add_subparsers(dest="action", required=True)
    model_list = model_commands.add_parser("list", help="pokaż modele i ich stan")
    model_list.add_argument("--json", action="store_true", help="wyjście JSON")
    model_install = model_commands.add_parser("install", help="pobierz model")
    model_install.add_argument("name", help="surya, lighton, chandra, ocria, paddle, pleias, pleias-extended, myna, lfm3-1.7b, nanbeige-4.3-3b lub pełny reference")
    model_install.add_argument("--accept-license", action="store_true", help="akceptuj licencję OCRia-nano")
    model_remove = model_commands.add_parser("remove", help="usuń model")
    model_remove.add_argument("name", help="nazwa modelu")
    models.set_defaults(func=_models, action="list")

    run = commands.add_parser("run", help="pełny przebieg OCR/import → redakcja → eksport dla wielu wejść (API frontendów)")
    run.add_argument("inputs", nargs="*", type=Path, help="pliki/foldery albo gotowe pliki HTML/DocLang")
    run.add_argument("--ready", action="store_true", help="wejścia to gotowe pliki HTML/DocLang")
    run.add_argument("--stage", choices=["full", "ocr", "edit", "export"], default="full", help="etap przebiegu")
    run.add_argument("--pause-file", default=None, help="plik-flag: gdy istnieje, zatrzymaj po bieżącej partii")
    _add_output_options(run, stageable=False)
    _add_ocr_options(run)
    _add_metadata_options(run)
    _add_fix_options(run)
    _add_edit_options(run, include_server=False)
    _add_output_verbosity(run)
    run.set_defaults(func=_run)

    info = commands.add_parser("info", help="wersja, silniki, redaktor, języki i rekomendacja sprzętowa")
    info.add_argument("--json", action="store_true", help="wyjście JSON")
    info.set_defaults(func=_info)

    files = commands.add_parser("files", help="operacje na plikach wejściowych")
    file_commands = files.add_subparsers(dest="action", required=True)
    files_collect = file_commands.add_parser("collect", help="zbierz obsługiwane pliki rekurencyjnie")
    files_collect.add_argument("paths", nargs="+", type=Path)
    files_collect.add_argument("--json", action="store_true")
    files_collect.set_defaults(func=_files_collect)
    files_stat = file_commands.add_parser("stat", help="sprawdź, czy ścieżka istnieje i czy jest plikiem/katalogiem")
    files_stat.add_argument("path", type=Path)
    files_stat.add_argument("--json", action="store_true")
    files_stat.set_defaults(func=_files_stat)

    metadata = commands.add_parser("metadata", help="odczyt metadanych gotowego OCR")
    metadata_commands = metadata.add_subparsers(dest="action", required=True)
    metadata_inspect = metadata_commands.add_parser("inspect", help="odczytaj metadane z HTML/DocLang")
    metadata_inspect.add_argument("path", type=Path)
    metadata_inspect.add_argument("--json", action="store_true")
    metadata_inspect.set_defaults(func=_metadata_inspect)

    session = commands.add_parser("session", help="sprawdź, zarchiwizuj lub odrzuć sesję OCR")
    session_commands = session.add_subparsers(dest="action", required=True)
    for name, func, help_text in (
        ("inspect", _session_inspect, "sprawdź sesję/archiwum i jego postęp"),
        ("archive", _session_archive, "przenieś sesję do archiwum"),
        ("discard", _session_discard, "usuń aktywną sesję OCR"),
    ):
        command = session_commands.add_parser(name, help=help_text)
        command.add_argument("path", type=Path)
        command.add_argument("--json", action="store_true")
        command.set_defaults(func=func)

    workflow_command = commands.add_parser("workflow", help="sprawdź lub wyczyść checkpoint pełnego przebiegu")
    workflow_commands = workflow_command.add_subparsers(dest="action", required=True)
    workflow_inspect = workflow_commands.add_parser("inspect", help="odczytaj manifest pełnego przebiegu")
    workflow_inspect.add_argument("output", type=Path)
    workflow_inspect.add_argument("--json", action="store_true")
    workflow_inspect.set_defaults(func=_workflow_inspect)
    workflow_clear = workflow_commands.add_parser("clear", help="usuń checkpoint pełnego przebiegu")
    workflow_clear.add_argument("output", type=Path)
    workflow_clear.add_argument("--json", action="store_true")
    workflow_clear.set_defaults(func=_workflow_clear)

    recover = commands.add_parser("recover", help="odzyskaj OCR z sesji i archiwów")
    recover.add_argument("folder", type=Path, nargs="?", default=Path("."), help="katalog wyników z checkpointami")
    recover.add_argument("-o", "--output", type=Path, default=None, help="katalog odzyskanych plików (domyślnie recovered)")
    recover.add_argument("--format", choices=["html", "doclang", *sorted(PANDOC_FORMATS)], default="html")
    recover.add_argument("--list", action="store_true", help="tylko pokaż, co da się odzyskać")
    recover.set_defaults(func=_recover)

    shrink = commands.add_parser("shrink", help="zmniejsz obrazy stron w pliku .dclg")
    shrink.add_argument("input", type=Path, help="plik .dclg")
    shrink.add_argument("-o", "--output", type=Path, default=None, help="plik wyjściowy (domyślnie <nazwa>-small.dclg)")
    shrink.add_argument("--webp", action="store_true", help="użyj WebP zamiast JPEG (mniejszy plik)")
    shrink.add_argument("--drop-page-images", action="store_true", help="usuń pełnostronicowe skany z .dclg")
    shrink.set_defaults(func=_shrink)

    doclang = commands.add_parser("doclang", help="wyeksportuj DocLang XML do HTML/EPUB/DOCX/ODT")
    doclang.add_argument("input", type=Path, help="plik .dclg")
    doclang.add_argument("-o", "--output", type=Path, default=Path("output"))
    doclang.add_argument("--format", choices=["html", *sorted(PANDOC_FORMATS)], default="html")
    doclang.add_argument("--chunk-pages", type=_positive_int, default=50)
    doclang.set_defaults(func=_doclang)

    stop = commands.add_parser("stop", help="zatrzymaj serwer uruchomiony przez skanllm")
    stop.set_defaults(func=_stop)

    doctor = commands.add_parser("doctor", help="sprawdź zależności, model i serwer")
    doctor.set_defaults(func=_doctor)
    return parser


def main() -> int:
    _prepare_streams()
    args = _parser().parse_args()
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("Przerwano.", file=sys.stderr)
        return 130
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        print(f"Błąd: {error}", file=sys.stderr)
        return 1

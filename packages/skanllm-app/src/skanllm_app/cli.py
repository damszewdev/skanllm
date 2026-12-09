from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from skanllm_core import __version__
from skanllm_core.export import EXPORT_FORMATS, PANDOC_FORMATS, DocumentMetadata, ExportDocument, convert_html, export_document, merge_html_files, safe_stem
from skanllm_core.djvu import DJVU_SUFFIXES, load_pages
from skanllm_core.formatting import format_eta
from skanllm_core.markdown import combine_markdown, document_to_markdown, index_to_markdown
from skanllm_core.ocr import SURYA_MODEL, model_alias
from skanllm_core.server import (
    CONTAINER_NAME,
    DEFAULT_URL,
    MODEL,
    MODEL_ID,
    _configure_surya,
    _natural_key,
    _normalize_url,
    _port_in_use,
    _ramalama,
    _runtime,
    _server_info,
)

MODEL = SURYA_MODEL
MODEL_ID = model_alias(MODEL)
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


def _ocr(args: argparse.Namespace) -> int:
    input_path = args.input.expanduser().resolve()
    output_root = args.output.expanduser().resolve()
    if not input_path.exists():
        raise RuntimeError(f"Ścieżka wejściowa nie istnieje: {input_path}")

    _configure_surya(args.url, args.parallel)
    files = _collect_inputs(input_path, output_root, args.recursive)
    outputs = _allocate_outputs(files, input_path, output_root)

    def needs_ocr(target: Path) -> bool:
        if args.overwrite or not target.exists():
            return True
        if args.format == "markdown":
            return False
        html_target = target.with_suffix(".html")
        selected_target = target.with_suffix(".html" if args.format == "html" else f".{args.format}")
        return not html_target.exists() or not selected_target.exists()

    pending = [(source, target) for source, target in zip(files, outputs) if needs_ocr(target)]
    pending_set = set(pending)

    if pending:
        healthy, models = _server_info(args.url)
        if not healthy:
            raise RuntimeError(
                f"Serwer OCR nie odpowiada pod {_normalize_url(args.url)}. "
                "Uruchom go poleceniem: skanllm serve"
            )
        if MODEL_ID not in models:
            raise RuntimeError(f"Serwer nie udostępnia modelu {MODEL_ID}. Dostępne modele: {models}")

    output_root.mkdir(parents=True, exist_ok=True)
    from skanllm_core.session import OcrSession, raw_html

    session = OcrSession.find(output_root) if getattr(args, "resume", False) else None
    if session is None:
        session = OcrSession(output_root, source=str(input_path.name), engine="surya", dpi=args.dpi)
        session.start()
    else:
        session.log("resume", "wznawiam przerwaną sesję OCR")
    failures = 0
    written = 0
    skipped = len(files) - len(pending)
    completed_targets = {
        target
        for source, target in zip(files, outputs)
        if target.exists() and (source, target) not in pending_set
    }

    queue_started = time.monotonic()
    queue_done = 0
    if pending:
        from surya.inference import SuryaInferenceManager
        from surya.recognition import RecognitionPredictor

        manager = SuryaInferenceManager()
        try:
            recognizer = RecognitionPredictor(manager)
            first_export_document = None
            for source, target in pending:
                print(f"OCR: {source}", flush=True)
                try:
                    images = load_pages(source, args.dpi)
                    if not images:
                        raise RuntimeError("Dokument nie zawiera stron.")
                    results = recognizer(images, full_page=True)
                    content = document_to_markdown(source.name, [result.blocks for result in results])
                    _write(target, content)
                    document = ExportDocument(
                        source.name,
                        list(zip(images, [result.blocks for result in results])),
                        cover=images[0] if images else None,
                        metadata=DocumentMetadata(title=source.stem),
                        pdf_toc=_pdf_toc(source),
                    )
                    if first_export_document is None:
                        first_export_document = document
                    if args.format != "markdown":
                        exported = export_document(
                            document,
                            target.parent,
                            args.format,
                            webp_images=args.webp_images,
                        )
                        print(f"  wyeksportowano: {exported}", flush=True)
                    else:
                        doclang = export_document(document, target.parent, "doclang")
                        print(f"  DocLang: {doclang}", flush=True)
                    if document.pages:
                        session.save_blocks(
                            files.index(source),
                            source.name,
                            [blocks for _, blocks in document.pages],
                            complete=True,
                            html=raw_html(document),
                        )
                    else:
                        session.save_markdown(files.index(source), source.name, document.markdown_pages or [], complete=True)
                    completed_targets.add(target)
                    written += 1
                    print(f"  zapisano: {target}", flush=True)
                    queue_done += 1
                    average = (time.monotonic() - queue_started) / queue_done
                    print(f"  ETA kolejki: {format_eta(average * max(0, len(pending) - queue_done))}", flush=True)
                except Exception as error:
                    failures += 1
                    session.log_error(f"plik nie został rozpoznany: {source.name}", error, file=source.name)
                    print(f"  błąd: {error}", file=sys.stderr, flush=True)
        finally:
            manager.stop()

    if input_path.is_dir():
        completed = [
            (str(source.relative_to(input_path)), target)
            for source, target in zip(files, outputs)
            if target in completed_targets
        ]
        _write(output_root / "index.md", index_to_markdown(input_path.name, completed, output_root))
        combined = combine_markdown(target.read_text(encoding="utf-8") for _, target in completed)
        combined_path = _combined_target(input_path, output_root)
        _write(combined_path, combined)
        print(f"Scalono: {combined_path}")

        if args.format != "markdown":
            html_paths = [target.with_suffix(".html") for _, target in completed if target.with_suffix(".html").exists()]
            if completed and len(html_paths) == len(completed):
                combined_html = combined_path.with_suffix(".html")
                merge_html_files(html_paths, combined_html, input_path.name, language=first_export_document.metadata.language if first_export_document and first_export_document.metadata else "pl")
                if args.format != "html":
                    exported = convert_html(
                        [combined_html],
                        combined_path.with_suffix(f".{args.format}"),
                        args.format,
                        metadata=first_export_document.metadata if first_export_document else None,
                        cover_image=first_export_document.cover if first_export_document else None,
                        toc=True,
                    )
                    print(f"Wyeksportowano: {exported}")
                else:
                    print(f"Wyeksportowano: {combined_html}")
            elif completed:
                print("Nie utworzono eksportu zbiorczego: część dokumentów nie ma pliku HTML.", file=sys.stderr)

    if failures:
        print(f"Przerwana sesja zachowana do wznowienia: {session.root}")
    else:
        session.finish()
    print(f"Gotowe: {written} zapisanych, {skipped} pominiętych, {failures} błędów.")
    return 1 if failures else 0


def _serve(args: argparse.Namespace) -> int:
    ramalama = _ramalama()
    _runtime()
    model = args.model
    alias = model_alias(model)
    lighton = "lightonocr" in model.casefold()
    ctx_size = args.ctx_size or (18000 if lighton else 98304)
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
    if not lighton:
        runtime_args += " --special --image-min-tokens 1024"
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
    if lighton:
        command.extend(["--thinking", "off"])
        if args.mtp is not False:
            command.extend(["--spec-type", "draft-mtp", "--spec-draft-n-max", "3"])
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


def _desktop(_args: argparse.Namespace) -> int:
    try:
        from .qt import main as qt_main
    except ImportError as error:
        raise RuntimeError("Brak PySide6. Zainstaluj zależności desktop: pip install '.[desktop]'.") from error
    return qt_main()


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
    if ramalama:
        try:
            result = subprocess.run([ramalama, "ls"], capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            print(f"Model {MODEL}: nie sprawdzono")
        else:
            if result.returncode == 0:
                print(f"Model {MODEL}: {'pobrany' if MODEL in result.stdout else 'niepobrany'}")
    return 0 if ramalama and runtime and healthy and MODEL_ID in models else 1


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
        from skanllm_core.toc import assign_anchors, extract_pdf_toc

        entries = assign_anchors(extract_pdf_toc(path))
        return entries or None
    except Exception:
        return None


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


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="skanllm",
        description="OCR PDF-ów i folderów z obrazami przez Ramalama i Surya 2.5.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="uruchom serwer Surya w Ramalama")
    serve.add_argument("-d", "--detach", action="store_true", help="działaj w tle")
    serve.add_argument("--port", type=_positive_int, default=8080)
    serve.add_argument("--model", default=MODEL, help="model HF/GGUF, np. LightOnOCR Q4_K_M")
    serve.add_argument("--mtp", action=argparse.BooleanOptionalAction, default=None, help="MTP dla LightOnOCR, domyślnie włączone")
    serve.add_argument("--ctx-size", type=_positive_int, default=None)
    serve.add_argument("--parallel", type=_positive_int, default=4)
    serve.add_argument("--backend", choices=["auto", "vulkan", "rocm"], default="auto")
    serve.add_argument("--ngl", default="auto")
    serve.add_argument("--pull", choices=["always", "missing", "never", "newer"], default="missing")
    serve.add_argument("--model-draft", default=None, help="model draft dla speculative decoding")
    serve.add_argument("--spec-type", default=None, help="typ speculative decoding, np. draft-dflash")
    serve.set_defaults(func=_serve)

    ocr = commands.add_parser("ocr", help="przetwórz PDF lub folder i zapisz Markdown")
    ocr.add_argument("input", type=Path, help="plik PDF/obraz lub folder")
    ocr.add_argument("-o", "--output", type=Path, default=Path("output"), help="katalog wyników")
    ocr.add_argument("--url", default=os.environ.get("SURYA_INFERENCE_URL", DEFAULT_URL))
    ocr.add_argument("--dpi", type=_positive_int, default=192, help="DPI podczas renderowania PDF")
    ocr.add_argument("--parallel", type=_positive_int, default=4, help="liczba równoległych zapytań")
    ocr.add_argument("--recursive", action=argparse.BooleanOptionalAction, default=True)
    ocr.add_argument("--overwrite", action="store_true", help="nadpisz istniejące pliki")
    ocr.add_argument("--resume", action="store_true", help="wznów przerwaną sesję OCR z katalogu wyników")
    ocr.add_argument("--format", choices=sorted(EXPORT_FORMATS), default="markdown", help="format dokumentu wyjściowego")
    ocr.add_argument("--webp-images", action=argparse.BooleanOptionalAction, default=False, help="konwertuj wycięte obrazy do WebP przez CaesiumCLT")
    ocr.set_defaults(func=_ocr)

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

    desktop = commands.add_parser("desktop", help="uruchom natywny interfejs Qt")
    desktop.set_defaults(func=_desktop)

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


def desktop_main() -> int:
    """Console entry point used by the desktop shortcut."""

    return _desktop(None)

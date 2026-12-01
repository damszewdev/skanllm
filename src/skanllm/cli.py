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

from . import __version__
from .export import EXPORT_FORMATS, PANDOC_FORMATS, DocumentMetadata, ExportDocument, convert_html, export_document, merge_html_files, safe_stem
from .markdown import combine_markdown, document_to_markdown, index_to_markdown
from .ocr import SURYA_MODEL, model_alias

MODEL = SURYA_MODEL
MODEL_ID = model_alias(MODEL)
CONTAINER_NAME = "skanllm-surya"
DEFAULT_URL = "http://127.0.0.1:8080/v1"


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


def _port_in_use(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def _ramalama() -> str:
    executable = shutil.which("ramalama")
    if not executable:
        raise RuntimeError("Nie znaleziono polecenia ramalama.")
    return executable


def _runtime() -> str:
    executable = shutil.which("podman") or shutil.which("docker")
    if not executable:
        raise RuntimeError("Nie znaleziono Podman ani Docker.")
    return executable


def _normalize_url(url: str) -> str:
    url = url.rstrip("/")
    return url if url.endswith("/v1") else f"{url}/v1"


def _get_json(url: str) -> dict:
    headers = {}
    api_key = os.environ.get("SURYA_INFERENCE_API_KEY")
    if api_key and api_key != "EMPTY":
        headers["Authorization"] = f"Bearer {api_key}"
    request = Request(url, headers=headers)
    with urlopen(request, timeout=5) as response:
        return json.load(response)


def _server_info(url: str) -> tuple[bool, list[str]]:
    base = _normalize_url(url)
    parsed = urlsplit(base)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False, []
    health_url = base.removesuffix("/v1")
    try:
        _get_json(f"{health_url}/health")
        payload = _get_json(f"{base}/models")
    except (URLError, TimeoutError, json.JSONDecodeError, ValueError, TypeError):
        return False, []
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        return False, []
    models = [
        item["id"]
        for item in payload["data"]
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    ]
    return True, models


def _configure_surya(url: str, parallel: int) -> None:
    normalized = _normalize_url(url)
    os.environ["SURYA_INFERENCE_BACKEND"] = "llamacpp"
    os.environ["SURYA_INFERENCE_URL"] = normalized
    os.environ["SURYA_MODEL_CHECKPOINT"] = MODEL_ID
    os.environ["SURYA_INFERENCE_PARALLEL"] = str(parallel)
    os.environ["DISABLE_TQDM"] = "true"
    os.environ.setdefault("SURYA_INFERENCE_LOGPROBS", "false")
    try:
        from surya.settings import settings

        settings.SURYA_INFERENCE_BACKEND = "llamacpp"
        settings.SURYA_INFERENCE_URL = normalized
        settings.SURYA_MODEL_CHECKPOINT = MODEL_ID
        settings.SURYA_INFERENCE_PARALLEL = parallel
        settings.DISABLE_TQDM = True
    except ImportError:
        pass


def _natural_key(path: Path) -> list:
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", str(path))]


def _collect_inputs(input_path: Path, output_root: Path, recursive: bool) -> list[Path]:
    from surya.input.load import SUPPORTED_FILE_EXTENSIONS, discover_input_files

    if input_path.is_file():
        if input_path.suffix.lower() not in SUPPORTED_FILE_EXTENSIONS:
            raise RuntimeError(f"Nieobsługiwany typ pliku: {input_path.suffix or '(brak rozszerzenia)'}")
        return [input_path]

    files = [Path(path) for path in discover_input_files(str(input_path), recursive=recursive)]
    if output_root != input_path and output_root.is_relative_to(input_path):
        files = [path for path in files if not path.is_relative_to(output_root)]
    files.sort(key=_natural_key)
    if not files:
        raise RuntimeError(f"Nie znaleziono PDF-ów ani obrazów w: {input_path}")
    return files


def _allocate_outputs(files: list[Path], input_path: Path, output_root: Path) -> list[Path]:
    used = {output_root / "index.md", output_root / "scany.md"}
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
    failures = 0
    written = 0
    skipped = len(files) - len(pending)
    completed_targets = {
        target
        for source, target in zip(files, outputs)
        if target.exists() and (source, target) not in pending_set
    }

    if pending:
        from surya.inference import SuryaInferenceManager
        from surya.input.load import load_from_file
        from surya.recognition import RecognitionPredictor

        manager = SuryaInferenceManager()
        try:
            recognizer = RecognitionPredictor(manager)
            first_export_document = None
            for source, target in pending:
                print(f"OCR: {source}", flush=True)
                try:
                    images, _ = load_from_file(str(source), dpi=args.dpi)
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
                    completed_targets.add(target)
                    written += 1
                    print(f"  zapisano: {target}", flush=True)
                except Exception as error:
                    failures += 1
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
        combined_path = output_root / "scany.md"
        _write(combined_path, combined)
        print(f"Scalono: {combined_path}")

        if args.format != "markdown":
            html_paths = [target.with_suffix(".html") for _, target in completed if target.with_suffix(".html").exists()]
            if completed and len(html_paths) == len(completed):
                combined_html = output_root / "scany.html"
                merge_html_files(html_paths, combined_html, input_path.name, language=first_export_document.metadata.language if first_export_document and first_export_document.metadata else "pl")
                if args.format != "html":
                    exported = convert_html(
                        [combined_html],
                        output_root / f"scany.{args.format}",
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


def _web(args: argparse.Namespace) -> int:
    from .webui import run_web

    run_web(args.port, args.url, args.parallel, args.dpi)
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
    ramalama = shutil.which("ramalama")
    runtime = shutil.which("podman") or shutil.which("docker")
    print(f"Ramalama: {ramalama or 'brak'}")
    print(f"Podman/Docker: {runtime or 'brak'}")
    healthy, models = _server_info(DEFAULT_URL)
    print(f"Serwer {DEFAULT_URL}: {'OK' if healthy else 'niedostępny'}")
    if models:
        print(f"Modele: {', '.join(models)}")
    if ramalama:
        result = subprocess.run([ramalama, "ls"], capture_output=True, text=True)
        if result.returncode == 0:
            print(f"Model {MODEL}: {'pobrany' if MODEL in result.stdout else 'niepobrany'}")
    return 0 if ramalama and runtime and healthy and MODEL_ID in models else 1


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


def _doclang(args) -> int:
    from .doclang import doclang_to_html, validate_doclang
    from .doclang_rules import derive_toc, normalize_doclang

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
    serve.set_defaults(func=_serve)

    ocr = commands.add_parser("ocr", help="przetwórz PDF lub folder i zapisz Markdown")
    ocr.add_argument("input", type=Path, help="plik PDF/obraz lub folder")
    ocr.add_argument("-o", "--output", type=Path, default=Path("output"), help="katalog wyników")
    ocr.add_argument("--url", default=os.environ.get("SURYA_INFERENCE_URL", DEFAULT_URL))
    ocr.add_argument("--dpi", type=_positive_int, default=192, help="DPI podczas renderowania PDF")
    ocr.add_argument("--parallel", type=_positive_int, default=4, help="liczba równoległych zapytań")
    ocr.add_argument("--recursive", action=argparse.BooleanOptionalAction, default=True)
    ocr.add_argument("--overwrite", action="store_true", help="nadpisz istniejące pliki")
    ocr.add_argument("--format", choices=sorted(EXPORT_FORMATS), default="markdown", help="format dokumentu wyjściowego")
    ocr.add_argument("--webp-images", action=argparse.BooleanOptionalAction, default=False, help="konwertuj wycięte obrazy do WebP przez CaesiumCLT")
    ocr.set_defaults(func=_ocr)

    doclang = commands.add_parser("doclang", help="wyeksportuj DocLang XML do HTML/EPUB/DOCX/ODT")
    doclang.add_argument("input", type=Path, help="plik .dclg")
    doclang.add_argument("-o", "--output", type=Path, default=Path("output"))
    doclang.add_argument("--format", choices=["html", *sorted(PANDOC_FORMATS)], default="html")
    doclang.add_argument("--chunk-pages", type=_positive_int, default=50)
    doclang.set_defaults(func=_doclang)

    web = commands.add_parser("web", help="uruchom lokalny interfejs HTML z pickerem plików")
    web.add_argument("--port", type=_port_number, default=8766)
    web.add_argument("--url", default=os.environ.get("SURYA_INFERENCE_URL", DEFAULT_URL))
    web.add_argument("--parallel", type=_positive_int, default=4)
    web.add_argument("--dpi", type=_positive_int, default=192)
    web.set_defaults(func=_web)

    desktop = commands.add_parser("desktop", help="uruchom natywny interfejs Qt")
    desktop.set_defaults(func=_desktop)

    stop = commands.add_parser("stop", help="zatrzymaj serwer uruchomiony przez skanllm")
    stop.set_defaults(func=_stop)

    doctor = commands.add_parser("doctor", help="sprawdź zależności, model i serwer")
    doctor.set_defaults(func=_doctor)
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("Przerwano.", file=sys.stderr)
        return 130
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        print(f"Błąd: {error}", file=sys.stderr)
        return 1

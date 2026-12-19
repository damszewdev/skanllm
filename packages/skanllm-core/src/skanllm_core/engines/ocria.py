"""Optional OCRia-nano runtime and model installer (LiteParse)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from urllib.request import urlopen

from ..djvu import DJVU_SUFFIXES, djvu_to_pdf, page_count
from ..missed import update_repair
from .base import EngineAdapter

LITEPARSE_VERSION = "2.23.3"
MODEL_KEY = "ocria-nano"
RUNTIME_ROOT = Path.home() / ".local" / "share" / "skanllm" / "runtimes"
RUNTIME_DIR = RUNTIME_ROOT / f"liteparse-{LITEPARSE_VERSION}"
MODEL_ROOT = Path.home() / ".cache" / "liteparse" / "models" / MODEL_KEY


def runtime_installed() -> bool:
    return (RUNTIME_DIR / "liteparse" / "__init__.py").is_file()


def models_installed() -> bool:
    return (MODEL_ROOT / "manifest.json").is_file()


def status() -> dict:
    runtime = runtime_installed()
    models = models_installed()
    return {"runtime": runtime, "models": models, "installed": runtime and models}


def _wheel() -> dict:
    url = f"https://pypi.org/pypi/liteparse/{LITEPARSE_VERSION}/json"
    with urlopen(url, timeout=30) as response:
        data = json.load(response)
    candidates = []
    for item in data.get("urls", []):
        name = str(item.get("filename", ""))
        if not name.endswith(".whl") or "manylinux" not in name or "x86_64" not in name:
            continue
        if "cp310-abi3" not in name and "py3-none" not in name:
            continue
        candidates.append(item)
    if not candidates:
        raise RuntimeError("Nie znaleziono wheelu LiteParse dla tej platformy.")
    item = candidates[0]
    return {"url": item["url"], "sha256": item["digests"]["sha256"], "filename": item["filename"]}


def install_runtime(progress=None) -> Path:
    if runtime_installed():
        return RUNTIME_DIR
    wheel = _wheel()
    RUNTIME_ROOT.mkdir(parents=True, exist_ok=True)
    temporary = RUNTIME_ROOT / f".{wheel['filename']}.part"
    sha = hashlib.sha256()
    if progress:
        progress(f"Pobieram {wheel['filename']}…")
    try:
        with urlopen(wheel["url"], timeout=120) as response, temporary.open("wb") as stream:
            total = int(response.headers.get("Content-Length", 0) or 0)
            received = 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                stream.write(chunk)
                sha.update(chunk)
                received += len(chunk)
                if progress and total:
                    progress(f"Pobieram LiteParse… {received * 100 // total}%")
        if sha.hexdigest() != wheel["sha256"]:
            raise RuntimeError("Suma kontrolna wheelu LiteParse jest nieprawidłowa.")
        if RUNTIME_DIR.exists():
            shutil.rmtree(RUNTIME_DIR)
        RUNTIME_DIR.mkdir(parents=True)
        with zipfile.ZipFile(temporary) as archive:
            for member in archive.infolist():
                target = (RUNTIME_DIR / member.filename).resolve()
                if RUNTIME_DIR.resolve() not in target.parents and target != RUNTIME_DIR.resolve():
                    raise RuntimeError("Nieprawidłowa ścieżka w wheelu LiteParse.")
            archive.extractall(RUNTIME_DIR)
        (RUNTIME_DIR / ".complete").write_text(wheel["filename"], encoding="utf-8")
        return RUNTIME_DIR
    finally:
        temporary.unlink(missing_ok=True)


def _run_python(code: str, progress=None) -> None:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(RUNTIME_DIR) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    process = subprocess.Popen(
        [sys.executable, "-c", code],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )
    try:
        if process.stdout is not None:
            for line in process.stdout:
                text = line.strip()
                if text and progress:
                    progress(text[:240])
    finally:
        code_value = process.wait()
    if code_value != 0:
        raise RuntimeError(f"LiteParse zakończył się kodem {code_value}.")


def install_models(progress=None) -> None:
    install_runtime(progress)
    if models_installed():
        return
    if progress:
        progress("Pobieram modele OCRia-nano…")
    _run_python("from liteparse import models; models.pull('ocria-nano')", progress)


def install_all(progress=None) -> None:
    install_runtime(progress)
    install_models(progress)


def remove_all() -> None:
    if RUNTIME_ROOT.exists() and RUNTIME_ROOT.name:
        shutil.rmtree(RUNTIME_DIR, ignore_errors=True)
    shutil.rmtree(MODEL_ROOT, ignore_errors=True)


def parse_document(path: Path, progress=None) -> str:
    if not runtime_installed() or not models_installed():
        raise RuntimeError("OCRia-nano nie jest zainstalowana. Użyj Ustawienia → Modele.")
    if progress:
        progress("Uruchamiam OCRia-nano…")
    if str(RUNTIME_DIR) not in sys.path:
        sys.path.insert(0, str(RUNTIME_DIR))
    try:
        from liteparse import LiteParse
    except Exception as error:  # noqa: BLE001 - surface the runtime problem
        raise RuntimeError(f"Nie można załadować LiteParse: {error}") from error
    parser = LiteParse(ocr_backend=MODEL_KEY, output_format="markdown")
    result = parser.parse(str(path))
    return str(getattr(result, "text", "") or "")


class OcriaEngine(EngineAdapter):
    key = "ocria"
    label = "OCRia-nano 1.5"
    catalog_label = "OCRia-nano 1.5 (LiteParse)"
    settings_label = "OCRia-nano 1.5 (LiteParse, CPU)"
    default_model = "ocria-nano"
    reference = "ocria:nano"
    aliases = ("ocria", "ocria-nano", "ocria:nano")
    needs_server = False
    supports_grounding = False
    supports_mtp = False
    uses_parallel = False
    uses_dpi = False
    repairs_missed = True
    catalog = True
    manageable = True
    license_required = True
    license_title = "models.ocria_license_title"
    license_text = "models.ocria_license"
    install_license_message = (
        "OCRia-nano ma własną licencję LlamaIndex. Użyj "
        "`skanllm models install ocria --accept-license`, aby ją zaakceptować."
    )

    def label_for(self, model: str) -> str:
        return self.label

    def status(self, installed_models: dict | None = None) -> dict:
        state = status()
        state["size"] = "~134 MB"
        return state

    def install(self, progress=None) -> None:
        install_all(progress)

    def remove(self) -> None:
        remove_all()

    def doctor_line(self, installed_models: dict | None = None) -> str:
        state = status()
        return "OCRia-nano: " + ("gotowa" if state["installed"] else "brak modeli/runtime")

    def recognize_file(self, ctx):
        from ..export import ExportDocument
        from .base import pdf_toc

        path = ctx.path
        total_pages = page_count(path) if path.suffix.lower() in {".pdf", ".djvu", ".djv"} else 1
        ctx.file_pages(total_pages)
        started = time.monotonic()
        if path.suffix.lower() in DJVU_SUFFIXES:
            from tempfile import TemporaryDirectory

            with TemporaryDirectory(prefix="skanllm-ocria-") as directory:
                converted = Path(directory) / f"{path.stem}.pdf"
                djvu_to_pdf(path, converted)
                markdown = parse_document(converted, progress=None)
        else:
            markdown = parse_document(path, progress=None)
        ctx.report(1, 1, max(time.monotonic() - started, 0.001), 1.0, 0.0)
        export_doc = ExportDocument(
            ctx.name,
            [],
            markdown_pages=[markdown],
            cover=None,
            pdf_toc=pdf_toc(path),
        )
        return markdown, export_doc

    def repair_missed_pages(self, ctx, document, pages):
        if not document.markdown_pages or 0 not in pages:
            return 0
        markdown = parse_document(ctx.path, progress=None)
        return update_repair(document, [0], markdown_pages=[markdown])

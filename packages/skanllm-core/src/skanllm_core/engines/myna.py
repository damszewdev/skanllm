"""Myna OCR 1.1.0 adapter (local ONNX, CPU, on-demand runtime and model).

Myna is a compact document parser built from small ONNX networks. Its model
bundle lives on Hugging Face and its pure-Python ``myna_ocr`` wheel is fetched
on demand into ``~/.local/share/skanllm/runtimes``. When the ``onnxruntime``
Python wheel is absent, :mod:`skanllm_core.onnx_runtime` provides the
compatibility shim.
"""

from __future__ import annotations

import hashlib
import importlib.util
import shutil
import sys
import time
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from PIL import Image

from .. import onnx_runtime
from ..djvu import DJVU_SUFFIXES, djvu_to_pdf, load_pages, page_count
from ..export import ExportDocument
from ..image_ops import quantize_two_bit
from ..markdown import text_pages_to_markdown
from ..missed import update_repair
from .base import EngineAdapter, FileContext, Runtime, pdf_toc

MYNA_REPO = "greasebird/myna-ocr"
MYNA_REVISION = "c13629a2e3576fa61a2e5ee6594600060a45ea38"
MYNA_VERSION = "1.1.0"
MYNA_WHEEL_FILENAME = "myna_ocr-1.1.0-py3-none-any.whl"
MYNA_WHEEL_URL = (
    "https://files.pythonhosted.org/packages/64/17/"
    "b8675fd54e9a175f411cfe451d2baaccb67c63c6310f4bdf2d326515e4cb/"
    "myna_ocr-1.1.0-py3-none-any.whl"
)
MYNA_WHEEL_SHA256 = "c1541a0fb4caec7acbddd72ec42693748c986c755ca966f79a89ad02ac593b41"
MODELS_DIR = Path.home() / ".local" / "share" / "skanllm" / "models"
MODEL_ROOT = MODELS_DIR / "myna-ocr"
RUNTIME_ROOT = Path.home() / ".local" / "share" / "skanllm" / "runtimes"
RUNTIME_DIR = RUNTIME_ROOT / f"myna-ocr-{MYNA_VERSION}"
SIZE_MB = 70

_MODEL_PATTERNS = ("*.onnx", "*.json", "*.npz", "*.npy", "*.marisa", "LICENSE", "NOTICE")
_MISSING_RUNTIME = (
    "Brak biblioteki ONNX Runtime. W AppImage jest dołączona; "
    "poza AppImage zainstaluj pakiet onnxruntime dla swojego systemu "
    "albo wskaż SKANLLM_ONNXRUNTIME_LIB na libonnxruntime.so."
)


def runtime_installed() -> bool:
    return (RUNTIME_DIR / "myna_ocr" / "__init__.py").is_file() and (RUNTIME_DIR / ".complete").is_file()


def package_available() -> bool:
    if runtime_installed():
        return True
    try:
        return importlib.util.find_spec("myna_ocr") is not None
    except (ImportError, ValueError):
        return False


def runtime_available() -> bool:
    return onnx_runtime.available() and package_available()


def _bundle_present(target: Path) -> bool:
    return (
        (target / "det.onnx").is_file()
        and (target / "rec_topk.onnx").is_file()
        and (target / "meta.json").is_file()
    )


def models_installed() -> bool:
    return _bundle_present(MODEL_ROOT) and (MODEL_ROOT / ".complete").is_file()


def status() -> dict:
    models = models_installed()
    runtime = runtime_available()
    return {
        "runtime": runtime,
        "runtime_version": onnx_runtime.version(),
        "models": models,
        "installed": models and runtime,
        "size": f"~{SIZE_MB} MB" if not models else f"{SIZE_MB} MB",
    }


def install_runtime(progress=None) -> Path | None:
    if package_available():
        return RUNTIME_DIR if runtime_installed() else None
    RUNTIME_ROOT.mkdir(parents=True, exist_ok=True)
    temporary = RUNTIME_ROOT / f".{MYNA_WHEEL_FILENAME}.part"
    sha = hashlib.sha256()
    if progress:
        progress(f"Pobieram pakiet myna-ocr {MYNA_VERSION}…")
    try:
        with urlopen(MYNA_WHEEL_URL, timeout=120) as response, temporary.open("wb") as stream:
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
                    progress(f"Pobieram myna-ocr… {received * 100 // total}%")
        if sha.hexdigest() != MYNA_WHEEL_SHA256:
            raise RuntimeError("Suma kontrolna pakietu myna-ocr jest nieprawidłowa.")
        if RUNTIME_DIR.exists():
            shutil.rmtree(RUNTIME_DIR)
        RUNTIME_DIR.mkdir(parents=True)
        with zipfile.ZipFile(temporary) as archive:
            root = RUNTIME_DIR.resolve()
            for member in archive.infolist():
                target = (RUNTIME_DIR / member.filename).resolve()
                if root not in target.parents and target != root:
                    raise RuntimeError("Nieprawidłowa ścieżka w pakiecie myna-ocr.")
            archive.extractall(RUNTIME_DIR)
        (RUNTIME_DIR / ".complete").write_text(MYNA_VERSION, encoding="utf-8")
        if progress:
            progress(f"myna-ocr {MYNA_VERSION} gotowy.")
        return RUNTIME_DIR
    finally:
        temporary.unlink(missing_ok=True)


def _register_runtime_path() -> None:
    if runtime_installed():
        path = str(RUNTIME_DIR)
        if path not in sys.path:
            sys.path.insert(0, path)


def _download_bundle(target: Path, progress=None) -> None:
    try:
        from huggingface_hub import snapshot_download
    except ImportError as error:
        raise RuntimeError("Brak pakietu huggingface-hub. Zainstaluj zależności aplikacji.") from error
    target.mkdir(parents=True, exist_ok=True)
    snapshot_download(
        repo_id=MYNA_REPO,
        revision=MYNA_REVISION,
        local_dir=str(target),
        allow_patterns=list(_MODEL_PATTERNS),
    )


def install_models(progress=None) -> None:
    if not onnx_runtime.available():
        raise RuntimeError(_MISSING_RUNTIME)
    install_runtime(progress)
    if models_installed():
        return
    if progress:
        progress(f"Pobieram Myna OCR {MYNA_VERSION} (~{SIZE_MB} MB)…")
    _download_bundle(MODEL_ROOT, progress)
    if not _bundle_present(MODEL_ROOT):
        raise RuntimeError("Nie znaleziono plików modelu Myna OCR po pobraniu.")
    (MODEL_ROOT / ".complete").write_text(MYNA_REVISION, encoding="utf-8")
    if progress:
        progress(f"Myna OCR {MYNA_VERSION} gotowy.")


def remove_all() -> None:
    shutil.rmtree(MODEL_ROOT, ignore_errors=True)
    shutil.rmtree(RUNTIME_DIR, ignore_errors=True)


def _load_converter(model_dir: Path, threads: int):
    if not _bundle_present(model_dir) or not (model_dir / ".complete").is_file():
        raise RuntimeError("Myna OCR nie jest zainstalowany. Użyj Ustawienia → Modele.")
    if not onnx_runtime.available():
        raise RuntimeError(_MISSING_RUNTIME)
    _register_runtime_path()
    if not package_available():
        raise RuntimeError("Brak pakietu myna-ocr. Użyj `skanllm models install myna`.")
    onnx_runtime.ensure_onnxruntime()
    from myna_ocr import Converter

    return Converter(str(model_dir), threads=max(1, int(threads)))


class MynaRuntime(Runtime):
    def __init__(self, model_dir: Path, threads: int):
        self.model_dir = model_dir
        self.threads = max(1, int(threads))
        self._converter = None

    @property
    def converter(self):
        if self._converter is None:
            self._converter = _load_converter(self.model_dir, self.threads)
        return self._converter

    def close(self) -> None:
        self._converter = None


def _page_total(path: Path) -> int:
    suffix = path.suffix.lower()
    if suffix == ".pdf" or suffix in DJVU_SUFFIXES:
        try:
            return int(page_count(path))
        except Exception:
            return 1
    if suffix in {".tif", ".tiff"}:
        try:
            with Image.open(path) as image:
                return int(getattr(image, "n_frames", 1) or 1)
        except Exception:
            return 1
    return 1


class MynaEngine(EngineAdapter):
    key = "myna"
    label = f"Myna OCR {MYNA_VERSION}"
    catalog_label = f"Myna OCR {MYNA_VERSION} (ONNX, CPU)"
    settings_label = f"Myna OCR {MYNA_VERSION} (ONNX, CPU)"
    default_model = MYNA_REPO
    reference = MYNA_REPO
    aliases = ("myna", "myna-ocr", MYNA_REPO)
    needs_server = False
    supports_grounding = False
    mode = "local"
    uses_parallel = False
    uses_dpi = False
    repairs_missed = True
    catalog = True
    manageable = True

    def label_for(self, model: str) -> str:
        return self.label

    def status(self, installed_models: dict | None = None) -> dict:
        return status()

    def install(self, progress=None) -> None:
        install_models(progress)

    def remove(self) -> None:
        remove_all()

    def doctor_line(self, installed_models: dict | None = None) -> str:
        if not onnx_runtime.available():
            return f"{self.label}: brak ONNX Runtime"
        if not package_available():
            return f"{self.label}: brak pakietu myna-ocr"
        if not models_installed():
            return f"{self.label}: brak modeli"
        return f"{self.label}: gotowy (ONNX Runtime {onnx_runtime.version()})"

    def open(self, config, *, progress=None) -> MynaRuntime:
        return MynaRuntime(MODEL_ROOT, max(1, config.parallel))

    def recognize_file(self, ctx: FileContext) -> tuple[str, ExportDocument]:
        converter = ctx.runtime.converter
        path = ctx.path
        name = ctx.name
        total = max(1, _page_total(path))
        ctx.file_pages(total)
        pages: list[str] = []
        started = time.monotonic()

        def consume(source: Path) -> None:
            iterator = converter.convert(str(source))
            try:
                for _index, page in iterator:
                    ctx.check_cancel()
                    ctx.check_pause()
                    pages.append(str(getattr(page, "markdown", "") or "").strip())
                    processed = len(pages)
                    elapsed = max(time.monotonic() - started, 0.001)
                    speed = processed / elapsed
                    eta = max(total - processed, 0) / speed if speed else 0
                    ctx.report(processed, max(total, processed), elapsed, speed, eta)
            finally:
                close = getattr(iterator, "close", None)
                if close is not None:
                    close()

        if path.suffix.lower() in DJVU_SUFFIXES:
            with TemporaryDirectory(prefix="skanllm-myna-") as directory:
                converted = Path(directory) / f"{path.stem}.pdf"
                djvu_to_pdf(path, converted)
                consume(converted)
        else:
            consume(path)
        if not pages:
            raise RuntimeError("Dokument nie zawiera stron.")
        markdown = text_pages_to_markdown(name, pages)
        export_doc = ExportDocument(
            name,
            [],
            markdown_pages=pages,
            cover=None,
            pdf_toc=pdf_toc(path),
            source=path,
            source_dpi=ctx.render_dpi,
        )
        return markdown, export_doc

    def repair_missed_pages(self, ctx: FileContext, document: ExportDocument, pages: list[int]) -> int:
        images = load_pages(ctx.path, ctx.render_dpi, page_range=pages)
        if not images:
            return 0
        selected = pages[: len(images)]
        converter = ctx.runtime.converter
        texts: list[str] = []
        started = time.monotonic()
        with TemporaryDirectory(prefix="skanllm-myna-") as directory:
            for position, image in enumerate(images, start=1):
                ctx.check_cancel()
                ctx.check_pause()
                page_number = selected[position - 1] + 1
                image_path = Path(directory) / f"page-{page_number:05d}.png"
                if getattr(ctx.config, "two_bit_input", False):
                    quantize_two_bit(image).save(image_path, format="PNG")
                else:
                    image.convert("RGB").save(image_path, format="PNG")
                text = ""
                for _index, page in converter.convert(str(image_path)):
                    text = str(getattr(page, "markdown", "") or "").strip()
                texts.append(text)
                elapsed = max(time.monotonic() - started, 0.001)
                speed = position / elapsed
                eta = (len(images) - position) / speed if speed else 0
                ctx.report(position, len(images), elapsed, speed, eta)
        return update_repair(document, selected, markdown_pages=texts)

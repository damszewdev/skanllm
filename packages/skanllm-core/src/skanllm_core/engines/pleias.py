"""Pleias-OCR and Pleias-OCR-Extended adapters (pure ONNX, CPU, on-demand install).

Both repositories bundle a small ``pleias_ocr`` Python package next to ``onnx/``
(and ``onnx_music/`` in the Extended bundle). The adapter downloads the pinned
bundle into ``~/.local/share/skanllm/models`` and runs ``PleiasOCR.predict_image``
per rendered page. When the ``onnxruntime`` Python wheel is absent, the bundled
package is served by :mod:`skanllm_core.onnx_runtime` through a compatibility shim.
"""

from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path

import numpy as np

from .. import onnx_runtime
from ..djvu import load_pages, page_count
from ..export import ExportDocument
from ..image_ops import quantize_two_bit
from ..markdown import text_pages_to_markdown
from ..missed import update_repair
from .base import EngineAdapter, FileContext, Runtime, pdf_toc

PLEIAS_REPO = "PleIAs/Pleias-OCR"
PLEIAS_EXTENDED_REPO = "PleIAs/Pleias-OCR-Extended"
PLEIAS_REVISION = "1b64b7684b082493708657aab7dd6fb39103ef70"
PLEIAS_EXTENDED_REVISION = "80d857cf1e11fec32738e82a28710a204f0a8a12"
PLEIAS_MODELS_DIR = Path.home() / ".local" / "share" / "skanllm" / "models"

_COMMON_PATTERNS = ("pleias_ocr/*", "onnx/*")
_EXTENDED_PATTERNS = (*_COMMON_PATTERNS, "onnx_music/*")
# The Extended repo ships ~1.3 GB optional language priors under this folder;
# PleiasOCR runs without them and the lazy specialists still load.
_EXTENDED_IGNORE = ("onnx/engram_v2_31lang/*",)
_MISSING_RUNTIME = (
    "Brak biblioteki ONNX Runtime. W AppImage jest dołączona; "
    "poza AppImage zainstaluj pakiet onnxruntime dla swojego systemu "
    "albo wskaż SKANLLM_ONNXRUNTIME_LIB na libonnxruntime.so."
)


def _runtime_available() -> bool:
    try:
        import onnxruntime  # noqa: F401

        return True
    except (ImportError, OSError):
        return onnx_runtime.available()


def _runtime_version() -> str:
    try:
        import onnxruntime

        return str(getattr(onnxruntime, "__version__", "") or "")
    except (ImportError, OSError):
        return onnx_runtime.version()


def _bundle_present(target: Path) -> bool:
    return (target / "onnx" / "manifest.json").is_file() and (target / "pleias_ocr" / "__init__.py").is_file()


def _models_installed(target: Path) -> bool:
    return _bundle_present(target) and (target / ".complete").is_file()


def _download_bundle(
    repo_id: str,
    revision: str,
    target: Path,
    patterns: tuple[str, ...],
    ignore_patterns: tuple[str, ...] = (),
) -> None:
    try:
        from huggingface_hub import snapshot_download
    except ImportError as error:
        raise RuntimeError("Brak pakietu huggingface-hub. Zainstaluj zależności aplikacji.") from error
    target.mkdir(parents=True, exist_ok=True)
    snapshot_download(
        repo_id=repo_id,
        revision=revision,
        local_dir=str(target),
        allow_patterns=list(patterns),
        ignore_patterns=list(ignore_patterns) or None,
    )


def _load_ocr(target: Path, threads: int):
    if not _models_installed(target):
        raise RuntimeError("Pleias-OCR nie jest zainstalowany. Użyj Ustawień → Modele.")
    if not _runtime_available():
        raise RuntimeError(_MISSING_RUNTIME)
    onnx_runtime.ensure_onnxruntime()
    module_path = str(target)
    if module_path not in sys.path:
        sys.path.insert(0, module_path)
    from pleias_ocr import PleiasOCR

    return PleiasOCR(str(target / "onnx"), threads=max(1, int(threads)), device="cpu")


def _read_page(ocr, image, name: str, number: int) -> str:
    gray = np.ascontiguousarray(np.asarray(image.convert("L"), dtype=np.uint8))
    result = ocr.predict_image(gray, page_id=f"{Path(name).stem}-{number:04d}")
    return str(result.get("markdown", "") or "").strip()


class PleiasRuntime(Runtime):
    def __init__(self, model_dir: Path, threads: int):
        self.model_dir = model_dir
        self.threads = max(1, int(threads))
        self._ocr = None

    @property
    def ocr(self):
        if self._ocr is None:
            self._ocr = _load_ocr(self.model_dir, self.threads)
        return self._ocr

    def close(self) -> None:
        self._ocr = None


class _PleiasBase(EngineAdapter):
    repo_id = PLEIAS_REPO
    revision = PLEIAS_REVISION
    dir_name = "pleias-ocr"
    patterns: tuple[str, ...] = _COMMON_PATTERNS
    ignored_patterns: tuple[str, ...] = ()
    size_mb = 110
    mode = "local"
    supports_grounding = False
    uses_parallel = True
    uses_dpi = True
    repairs_missed = True
    catalog = True
    manageable = True

    @property
    def model_dir(self) -> Path:
        return PLEIAS_MODELS_DIR / self.dir_name

    def label_for(self, model: str) -> str:
        return self.settings_label or self.label

    def status(self, installed_models: dict | None = None) -> dict:
        models = _models_installed(self.model_dir)
        runtime = _runtime_available()
        return {
            "runtime": runtime,
            "runtime_version": _runtime_version(),
            "models": models,
            "installed": models and runtime,
            "size": f"~{self.size_mb} MB" if not models else f"{self.size_mb} MB",
        }

    def install(self, progress=None) -> None:
        if not _runtime_available():
            raise RuntimeError(_MISSING_RUNTIME)
        if _models_installed(self.model_dir):
            return
        if progress:
            progress(f"Pobieram {self.label} (~{self.size_mb} MB)…")
        _download_bundle(
            self.repo_id,
            self.revision,
            self.model_dir,
            self.patterns,
            self.ignored_patterns,
        )
        if not _bundle_present(self.model_dir):
            raise RuntimeError(f"Nie znaleziono plików modelu {self.label} po pobraniu.")
        (self.model_dir / ".complete").write_text(self.revision, encoding="utf-8")
        if progress:
            progress(f"{self.label} gotowy.")

    def remove(self) -> None:
        shutil.rmtree(self.model_dir, ignore_errors=True)

    def doctor_line(self, installed_models: dict | None = None) -> str:
        if not _runtime_available():
            return f"{self.label}: brak ONNX Runtime"
        if _models_installed(self.model_dir):
            return f"{self.label}: gotowy"
        return f"{self.label}: brak modeli"

    def open(self, config, *, progress=None) -> PleiasRuntime:
        return PleiasRuntime(self.model_dir, max(1, config.parallel))

    def recognize_file(self, ctx: FileContext) -> tuple[str, ExportDocument]:
        config = ctx.config
        path = ctx.path
        name = ctx.name
        dpi = ctx.render_dpi
        parallel = max(1, config.parallel)
        ocr = ctx.runtime.ocr
        pages: list[str] = []
        cover = None
        started = time.monotonic()

        def run_page(image, total: int) -> None:
            ctx.check_cancel()
            ctx.check_pause()
            model_image = quantize_two_bit(image) if getattr(config, "two_bit_input", False) else image
            pages.append(_read_page(ocr, model_image, name, len(pages) + 1))
            processed = len(pages)
            elapsed = max(time.monotonic() - started, 0.001)
            speed = processed / elapsed
            eta = max(total - processed, 0) / speed if speed else 0
            ctx.report(processed, total, elapsed, speed, eta)

        if path.suffix.lower() in {".pdf", ".djvu", ".djv"}:
            total_pages = page_count(path)
            if not total_pages:
                raise RuntimeError("Dokument nie zawiera stron.")
            ctx.file_pages(total_pages)
            chunk_size = max(1, min(parallel, 4))
            for offset in range(0, total_pages, chunk_size):
                ctx.check_cancel()
                ctx.check_pause()
                images = load_pages(
                    path,
                    dpi,
                    page_range=list(range(offset, min(offset + chunk_size, total_pages))),
                )
                if not images:
                    continue
                if cover is None:
                    cover = images[0].copy()
                for image in images:
                    run_page(image, total_pages)
                del images
        else:
            images = load_pages(path, dpi)
            if not images:
                raise RuntimeError("Dokument nie zawiera stron.")
            total_pages = len(images)
            ctx.file_pages(total_pages)
            cover = images[0].copy()
            for image in images:
                run_page(image, total_pages)

        markdown = text_pages_to_markdown(name, pages)
        export_doc = ExportDocument(
            name,
            [],
            markdown_pages=pages,
            cover=cover,
            pdf_toc=pdf_toc(path),
            source=path,
            source_dpi=dpi,
        )
        return markdown, export_doc

    def repair_missed_pages(self, ctx: FileContext, document: ExportDocument, pages: list[int]) -> int:
        images = load_pages(ctx.path, ctx.render_dpi, page_range=pages)
        if not images:
            return 0
        selected = pages[: len(images)]
        ocr = ctx.runtime.ocr
        texts: list[str] = []
        started = time.monotonic()
        for position, image in enumerate(images, start=1):
            ctx.check_cancel()
            ctx.check_pause()
            page_number = selected[position - 1] + 1
            model_image = quantize_two_bit(image) if getattr(ctx.config, "two_bit_input", False) else image
            texts.append(_read_page(ocr, model_image, ctx.name, page_number))
            elapsed = max(time.monotonic() - started, 0.001)
            ctx.report(position, len(images), elapsed, position / elapsed, (len(images) - position) * elapsed / position)
        return update_repair(document, selected, markdown_pages=texts)


class PleiasEngine(_PleiasBase):
    key = "pleias"
    label = "Pleias-OCR"
    catalog_label = f"Pleias-OCR {PLEIAS_REVISION[:7]} (ONNX, CPU)"
    settings_label = f"Pleias-OCR {PLEIAS_REVISION[:7]} (ONNX, CPU)"
    default_model = PLEIAS_REPO
    reference = PLEIAS_REPO
    aliases = ("pleias", "pleias-ocr", PLEIAS_REPO)


class PleiasExtendedEngine(_PleiasBase):
    key = "pleias-extended"
    label = "Pleias-OCR-Extended"
    catalog_label = f"Pleias-OCR-Extended {PLEIAS_EXTENDED_REVISION[:7]} (ONNX, CPU)"
    settings_label = f"Pleias-OCR-Extended {PLEIAS_EXTENDED_REVISION[:7]} (ONNX, CPU)"
    default_model = PLEIAS_EXTENDED_REPO
    reference = PLEIAS_EXTENDED_REPO
    aliases = ("pleias-extended", "pleias-ocr-extended", PLEIAS_EXTENDED_REPO)
    repo_id = PLEIAS_EXTENDED_REPO
    revision = PLEIAS_EXTENDED_REVISION
    dir_name = "pleias-ocr-extended"
    patterns = _EXTENDED_PATTERNS
    ignored_patterns = _EXTENDED_IGNORE
    size_mb = 233

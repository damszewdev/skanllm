"""DjVu input support.

Surya's loader knows PDFs and images only, so DjVu pages are rendered with
DjVuLibre (``ddjvu``) and handed to the same OCR path. The tools are looked up
at call time; no import-time dependency.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from PIL import Image

DJVU_SUFFIXES = {".djvu", ".djv"}
# PDFium (used by Surya's loader) is not safe for concurrent document rendering.
_PDF_RENDER_LOCK = threading.Lock()


def is_djvu(path: Path) -> bool:
    return Path(path).suffix.lower() in DJVU_SUFFIXES


def _tool(name: str) -> str:
    executable = shutil.which(name)
    if not executable:
        raise RuntimeError(
            f"Brak {name}. Zainstaluj DjVuLibre (pakiet djvulibre), aby odczytywać pliki DjVu."
        )
    return executable


def page_count(path: Path) -> int:
    """Number of pages in a PDF or DjVu document."""

    path = Path(path)
    if is_djvu(path):
        result = subprocess.run(
            [_tool("djvused"), str(path), "-e", "n"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Nie można odczytać liczby stron DjVu: {result.stderr.strip()}")
        numbers = [int(value) for value in result.stdout.split() if value.isdigit()]
        if not numbers:
            raise RuntimeError("Nie można odczytać liczby stron DjVu.")
        return numbers[-1]
    from pypdf import PdfReader

    return len(PdfReader(str(path)).pages)


def _render_djvu(path: Path, page_range: list[int] | None = None) -> list[Image.Image]:
    executable = _tool("ddjvu")
    total = page_count(path)
    pages = page_range or list(range(total))
    images = []
    with tempfile.TemporaryDirectory(prefix="skanllm-djvu-") as directory:
        for page in pages:
            target = Path(directory) / f"page-{page + 1:05d}.ppm"
            result = subprocess.run(
                [executable, "-format=ppm", f"-page={page + 1}", str(path), str(target)],
                capture_output=True,
                text=True,
                timeout=300,
            )
            if result.returncode != 0 or not target.is_file():
                raise RuntimeError(f"Nie można wyrenderować strony DjVu {page + 1}: {result.stderr.strip()}")
            with Image.open(target) as image:
                images.append(image.convert("RGB"))
    return images



def djvu_to_pdf(path: Path, target: Path) -> Path:
    """Convert a DjVu document to a temporary PDF for engines without DjVu input."""

    executable = _tool("ddjvu")
    result = subprocess.run(
        [executable, "-format=pdf", str(path), str(target)],
        capture_output=True,
        text=True,
        timeout=300,
    )
    if result.returncode != 0 or not target.is_file():
        raise RuntimeError(f"Nie można przekonwertować DjVu do PDF: {result.stderr.strip()}")
    return target


def load_pages(path: Path, dpi: int, page_range: list[int] | None = None) -> list[Image.Image]:
    """Load document pages, routing DjVu through DjVuLibre."""

    path = Path(path)
    if is_djvu(path):
        return _render_djvu(path, page_range)
    from surya.input.load import load_from_file

    kwargs = {"dpi": dpi}
    if page_range is not None:
        kwargs["page_range"] = page_range
    with _PDF_RENDER_LOCK:
        images, _ = load_from_file(str(path), **kwargs)
    return images

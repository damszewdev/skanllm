"""Contract shared by OCR engine adapters and per-file recognition context."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from PIL import Image

from .. import server
from ..errors import PAUSED, PipelinePaused
from ..ocr import ProgressCallback

if TYPE_CHECKING:
    from ..config import RunConfig


class Runtime:
    """Per-run engine state; engines without a local server inherit the no-ops."""

    def before_file(self) -> None:
        return None

    def ensure_server(self, *, force: bool = False) -> bool:
        return False

    def close(self) -> None:
        return None


@dataclass
class PageContext:
    """One page handed to a page-parallel adapter."""

    name: str
    path: Path
    index: int
    page: int
    config: "RunConfig"
    runtime: Runtime
    image: Image.Image
    check_cancel: Callable[[], None]
    ensure_server: Callable[..., bool]
    should_pause: Callable[[], bool] | None = None


@dataclass
class PageResult:
    """OCR output for one page: blocks, markdown, or both for grounding."""

    blocks: list | None = None
    markdown: str | None = None


@dataclass
class FileContext:
    name: str
    path: Path
    index: int
    config: "RunConfig"
    runtime: Runtime
    session: Any
    progress: Callable[[dict], None] | None
    report: ProgressCallback
    check_cancel: Callable[[], None]
    should_pause: Callable[[], bool] | None
    ensure_server: Callable[..., bool]
    pages_dir: Path | None
    render_dpi: int

    def emit(self, event: dict) -> None:
        if self.progress is not None:
            self.progress(event)

    def file_pages(self, pages: int) -> None:
        self.emit({"type": "file-pages", "index": self.index, "name": self.name, "pages": pages})

    def check_pause(self, code: str = PAUSED) -> None:
        if self.should_pause is not None and self.should_pause():
            raise PipelinePaused(code=code)


def pdf_toc(path: Path):
    if path.suffix.lower() != ".pdf":
        return None
    try:
        with path.open("rb") as handle:
            if handle.read(5) != b"%PDF-":
                return None
    except OSError:
        return None
    try:
        from ..toc import assign_anchors, extract_pdf_toc

        entries = assign_anchors(extract_pdf_toc(path))
        return entries or None
    except Exception:
        return None


class EngineAdapter:
    key = ""
    label = ""
    catalog_label = ""
    settings_label = ""
    default_model = ""
    reference = ""
    aliases: tuple[str, ...] = ()
    needs_server = False
    cloud = False
    mode = ""
    supports_grounding = False
    supports_mtp = False
    uses_parallel = True
    # Page-parallel adapters feed one global page queue; document-oriented
    # engines keep the per-file path.  ``page_previews`` asks the queue to keep
    # a JPEG copy of each rendered page for lazy export.
    page_parallel = False
    page_previews = False
    page_blocks_use_markdown = False
    uses_dpi = True
    repairs_empty = False
    repairs_missed = False
    catalog = True
    manageable = True
    license_required = False
    license_title = ""
    license_text = ""
    install_license_message = ""

    def model_for(self, config) -> str:
        return getattr(config, "model", "") or self.default_model

    def label_for(self, model: str) -> str:
        if model == self.default_model:
            return self.label
        return model.removeprefix("hf://").split(":", 1)[0]

    def render_dpi(self, dpi: int) -> int:
        return dpi

    def preflight(self, config) -> None:
        return None

    def open(self, config, *, progress=None) -> Runtime:
        return Runtime()

    def load_page(self, path: Path, dpi: int, page: int):
        from ..djvu import load_pages

        images = load_pages(path, dpi, page_range=[page])
        return images[0] if images else None

    def page_output(self, config) -> str:
        """Checkpoint/export shape for page-parallel work: ``blocks`` or ``markdown``."""

        return "blocks"

    def recognize_page(self, ctx: PageContext) -> PageResult:
        raise NotImplementedError

    def status(self, installed_models: dict | None = None) -> dict:
        if installed_models is None:
            installed_models = server.list_models()
        info = installed_models.get(self.reference)
        return {"installed": info is not None, "size": info["size"] if info else "—"}

    def install(self, progress=None) -> None:
        server.pull_model(self.reference, progress)

    def remove(self) -> None:
        server.remove_model(self.reference)

    def doctor_line(self, installed_models: dict | None = None) -> str:
        state = self.status(installed_models)
        return f"{self.label}: {'pobrany' if state['installed'] else 'niepobrany'}"

    def recognize_file(self, ctx: FileContext) -> tuple[str, Any]:
        raise NotImplementedError

    def repair_saved_blocks(self, ctx: FileContext, blocks: list) -> tuple[list, int]:
        return blocks, 0

    def repair_missed_pages(self, ctx: FileContext, document: Any, pages: list[int]) -> int:
        """Retry OCR for selected missed pages; adapters mutate ``document``."""

        return 0

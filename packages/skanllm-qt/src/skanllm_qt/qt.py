from __future__ import annotations

import os
import re
import shutil
import subprocess
import json
import threading
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QSettings, QStandardPaths, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QDragEnterEvent, QDropEvent, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QAbstractItemView,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from skanllm_core import __version__, catalog, engines, runner, workflow
from skanllm_core.config import RunConfig
from skanllm_core.errors import WORKFLOW_CANCELLED
from skanllm_core.export import DocumentMetadata, ExportDocument, safe_stem
from skanllm_core.formatting import format_eta, format_speed
from skanllm_core.hardware import detect_hardware, recommend_models
from skanllm_core.editors import DEFAULT_EDITOR_MODEL, EDITOR_MODELS, editor_model
from skanllm_core.flow import document_markdown
from skanllm_core.i18n import Translator, available_languages
from skanllm_core.markdown import combine_markdown
from skanllm_core.ocr import SURYA_MODEL
from skanllm_core.pipeline import (
    AUTO_BATCH_FILES,
    PipelineCancelled,
    _import_doclang,
    _import_html,
    _import_ready,
    _ocr_uploads,
    edit_documents,
    export_bundle,
    managed_local_server,
)

SUPPORTED_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".tif", ".tiff", ".bmp"}
FORMATS = {"markdown": "md", "html": "html", "pdf": "pdf", "docx": "docx", "odt": "odt", "epub": "epub", "doclang": "dclg"}
METADATA_TYPES = (
    ("", "metadata.none"),
    ("book", "metadata.book"),
    ("article", "metadata.article"),
    ("report", "metadata.report"),
    ("document", "metadata.document"),
)

UX_STYLESHEET = """
QWidget { color: #20251f; }
QMainWindow, QDialog { background: #f4f1ea; }
QGroupBox {
    background: #fffdf8;
    border: 1px solid #d8d2c4;
    border-radius: 8px;
    margin-top: 8px;
    padding: 6px 8px 4px 8px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 4px;
    color: #4f493d;
}
QPushButton {
    background: #fffdf8;
    border: 1px solid #c9c2b3;
    border-radius: 6px;
    padding: 3px 10px;
    color: #20251f;
    font-weight: 500;
}
QPushButton:hover { background: #f2eee5; border-color: #b5ad9c; }
QPushButton:pressed { background: #e8e2d4; }
QPushButton:focus { border: 1px solid #16324f; }
QPushButton:disabled { background: #f0ede5; border-color: #dfd9cb; color: #9a9488; }
QPushButton#primary-action {
    background: #2b5f94;
    border: 1px solid #244f7c;
    color: #ffffff;
    font-weight: 700;
    padding: 4px 14px;
}
QPushButton#primary-action:hover { background: #244f7c; }
QPushButton#primary-action:pressed { background: #1c3f64; }
QPushButton#primary-action:focus { border: 1px solid #16324f; }
QPushButton#primary-action:disabled { background: #c9d6e2; border-color: #c9d6e2; color: #f5f7fa; }
QLineEdit, QComboBox, QSpinBox, QTextEdit, QListWidget, QTableWidget {
    background: #ffffff;
    border: 1px solid #cfc8b8;
    border-radius: 5px;
    padding: 2px 5px;
    selection-background-color: #dbe9f4;
    selection-color: #20251f;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QTextEdit:focus, QListWidget:focus, QTableWidget:focus {
    border: 1px solid #2b5f94;
}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled { background: #f0ede5; color: #9a9488; }
QTabWidget::pane { border: 1px solid #d8d2c4; border-radius: 7px; background: #fffdf8; top: -1px; }
QTabBar::tab {
    background: #ebe6da;
    border: 1px solid #d8d2c4;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 5px 10px;
    margin-right: 2px;
    color: #4f493d;
}
QTabBar::tab:selected {
    background: #fffdf8;
    color: #20251f;
    border-top: 2px solid #2b5f94;
}
QTabBar::tab:hover:!selected { background: #f3efe5; }
QProgressBar {
    border: 1px solid #d8d2c4;
    border-radius: 4px;
    background: #ede9df;
    min-height: 8px;
    max-height: 10px;
    text-align: center;
}
QProgressBar::chunk { background: #2b5f94; border-radius: 3px; }
QProgressBar#queue-bar::chunk { background: #3e6b35; }
QLabel#brand { font-size: 19px; font-weight: 700; color: #20251f; }
QLabel#server-state {
    background: #e6eef6;
    border: 1px solid #c7d8e8;
    border-radius: 10px;
    padding: 3px 10px;
    color: #24475f;
    font-weight: 600;
}
QLabel#hint-label { color: #6a6356; }
QLabel#recommendation {
    background: #e6eef6;
    border: 1px solid #c7d8e8;
    border-radius: 7px;
    padding: 6px 8px;
    color: #24475f;
}
QLabel#stage-status {
    background: #fbf9f4;
    border: 1px solid #e3ded1;
    border-radius: 7px;
    padding: 5px 8px;
    color: #3f3a31;
}
QLabel#stage-status[tone="working"] { background: #eef4fa; border-color: #c7d8e8; color: #24475f; }
QLabel#stage-status[tone="ok"] { background: #edf6ea; border-color: #bfd7b7; color: #2e5b25; }
QLabel#stage-status[tone="error"] { background: #fbeeea; border-color: #e6c2b8; color: #9b342b; }
QLabel#workflow-step {
    background: #eee9dd;
    border: 1px solid #ddd6c7;
    border-radius: 10px;
    padding: 3px 9px;
    color: #6a6356;
    font-size: 12px;
}
QLabel#workflow-step[state="active"] { background: #e6eef6; border-color: #2b5f94; color: #1f4c78; font-weight: 700; }
QLabel#workflow-step[state="done"] { background: #edf6ea; border-color: #bfd7b7; color: #2e5b25; }
QLabel#drop-hint { color: #6a6356; background: transparent; padding: 10px; }
QGroupBox#inputs-group[dropActive="true"] { border: 2px solid #2b5f94; background: #eef4fa; }
"""


def install_ux_style(app: QApplication | None = None) -> None:
    """Apply the shared Laws-of-UX styling once per QApplication."""

    app = app or QApplication.instance()
    if app is None or app.property("skanllm_ux_style"):
        return
    app.setStyleSheet(UX_STYLESHEET)
    app.setProperty("skanllm_ux_style", True)


class HintListWidget(QListWidget):
    """List with a centered empty-state hint when it contains no rows."""

    def __init__(self, hint: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._hint = QLabel(hint, self.viewport())
        self._hint.setObjectName("drop-hint")
        self._hint.setAlignment(Qt.AlignCenter)
        self._hint.setWordWrap(True)
        self._hint.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.model().rowsInserted.connect(self._sync_hint)
        self.model().rowsRemoved.connect(self._sync_hint)
        self.model().modelReset.connect(self._sync_hint)
        self._sync_hint()

    def set_hint_text(self, hint: str) -> None:
        self._hint.setText(hint)

    def _sync_hint(self, *_args) -> None:
        self._hint.setGeometry(self.viewport().rect().adjusted(14, 14, -14, -14))
        self._hint.setVisible(self.count() == 0)
        if self.count() == 0:
            self._hint.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_hint()


def metadata_type_label(translator: Translator, kind: str) -> str:
    key = next((label for value, label in METADATA_TYPES if value == kind), "metadata.none")
    return translator(key)


def default_model(engine: str, current: str = SURYA_MODEL) -> str:
    try:
        return engines.default_model(engine)
    except Exception:
        return current


@dataclass
class Fixes:
    """Which post-OCR corrections run; everything is on by default."""

    strip_tokens: bool = True
    page_furniture: bool = True
    generate_metadata: bool = True
    numbered_runs: bool = True
    dialogue_lists: bool = True
    merge_lines: bool = True
    reorder_blocks: bool = True
    toc: bool = True
    llm_order: bool = True
    llm_image_breaks: bool = True
    llm_list_levels: bool = True
    llm_merge: bool = True
    llm_headings: bool = True
    llm_metadata: bool = True

    def as_dict(self) -> dict[str, bool]:
        return asdict(self)


FIX_GROUPS = (
    (
        "fixes.scripts",
        (
            ("strip_tokens", "fixes.strip_tokens", "fixes.strip_tokens_help"),
            ("page_furniture", "fixes.page_furniture", "fixes.page_furniture_help"),
            ("generate_metadata", "fixes.generate_metadata", "fixes.generate_metadata_help"),
            ("numbered_runs", "fixes.numbered_runs", "fixes.numbered_runs_help"),
            ("dialogue_lists", "fixes.dialogue_lists", "fixes.dialogue_lists_help"),
            ("merge_lines", "fixes.merge_lines", "fixes.merge_lines_help"),
            ("reorder_blocks", "fixes.reorder_blocks", "fixes.reorder_blocks_help"),
            ("toc", "fixes.toc", "fixes.toc_help"),
        ),
    ),
    (
        "fixes.llm",
        (
            ("llm_order", "fixes.llm_order", "fixes.llm_order_help"),
            ("llm_image_breaks", "fixes.llm_image_breaks", "fixes.llm_image_breaks_help"),
            ("llm_list_levels", "fixes.llm_list_levels", "fixes.llm_list_levels_help"),
            ("llm_merge", "fixes.llm_merge", "fixes.llm_merge_help"),
            ("llm_headings", "fixes.llm_headings", "fixes.llm_headings_help"),
            ("llm_metadata", "fixes.llm_metadata", "fixes.llm_metadata_help"),
        ),
    ),
)


AFTER_FINISH_OPTIONS = ("nothing", "quit", "suspend", "shutdown")


def load_after_finish() -> str:
    store = QSettings("skanllm", "desktop")
    value = str(store.value("after_finish", "nothing") or "nothing")
    return value if value in AFTER_FINISH_OPTIONS else "nothing"


def save_after_finish(value: str) -> None:
    QSettings("skanllm", "desktop").setValue("after_finish", value if value in AFTER_FINISH_OPTIONS else "nothing")


@dataclass
class Settings:
    engine: str = "surya"
    model: str = SURYA_MODEL
    url: str = "http://127.0.0.1:8080/v1"
    parallel: int = 4
    dpi: int = 192
    pandoc_chunk_pages: int = 50
    grounding: bool = True
    fix_flow: bool = True
    flow_qwen: bool = True
    flow_thinking: bool = False
    flow_model: str = DEFAULT_EDITOR_MODEL
    webp_images: bool = True
    export_ocr_formats: bool = True
    repair_empty: bool = True
    notifications: bool = True
    language: str = "system"
    fixes: Fixes = field(default_factory=Fixes)


def as_bool(value) -> bool:
    return value is True or str(value).strip().lower() in {"1", "true", "yes", "on"}


def run_config(
    settings: Settings,
    *,
    output_dir: Path | None = None,
    filename: str = "document",
    output_format: str = "markdown",
    metadata: DocumentMetadata | None = None,
    batch: bool = False,
    fix_flow: bool | None = None,
    flow_qwen: bool | None = None,
    auto_edit: bool = True,
    auto_export: bool = True,
    resume: bool = False,
    webp_images: bool | None = None,
) -> RunConfig:
    """Translate desktop settings plus per-run choices into the pipeline config."""

    return RunConfig(
        output_format=output_format,
        output_dir=output_dir,
        filename=filename,
        engine=settings.engine,
        model=settings.model,
        ocr_url=settings.url,
        parallel=settings.parallel,
        dpi=settings.dpi,
        batch=batch,
        pandoc_chunk_pages=settings.pandoc_chunk_pages,
        webp_images=settings.webp_images if webp_images is None else webp_images,
        grounding=settings.grounding,
        fix_flow=settings.fix_flow if fix_flow is None else fix_flow,
        flow_qwen=settings.flow_qwen if flow_qwen is None else flow_qwen,
        flow_model=settings.flow_model,
        flow_thinking=settings.flow_thinking,
        auto_unload=True,
        keep_ocr_formats=settings.export_ocr_formats,
        fixes=settings.fixes.as_dict(),
        metadata=metadata,
        resume=resume,
        repair_empty=settings.repair_empty,
        auto_edit=auto_edit,
        auto_export=auto_export,
    )


def load_output_dir() -> str:
    """Last folder picked for results, kept across sessions."""

    store = QSettings("skanllm", "desktop")
    return str(store.value("output_dir", "") or "").strip()


def save_output_dir(path: str) -> None:
    store = QSettings("skanllm", "desktop")
    store.setValue("output_dir", str(path))
    store.sync()


def load_settings() -> Settings:
    store = QSettings("skanllm", "desktop")
    values = asdict(Settings())
    values.pop("fixes", None)
    for key in values:
        stored = store.value(key)
        if stored is not None:
            values[key] = stored
    if store.value("flow_qwen") is None and store.contains("flow_gemma"):
        values["flow_qwen"] = store.value("flow_gemma")
    fixes = Fixes()
    stored_fixes = store.value("fixes")
    if stored_fixes:
        try:
            data = json.loads(stored_fixes)
        except (TypeError, ValueError):
            data = {}
        for key in asdict(fixes):
            if key in data:
                setattr(fixes, key, as_bool(data[key]))
    settings = Settings(**values, fixes=fixes)
    if settings.engine not in engines.NAMES:
        settings.engine = "surya"
    if settings.language != "system" and settings.language not in {language.code for language in available_languages()}:
        settings.language = "system"
    settings.model = default_model(settings.engine, settings.model)
    settings.parallel = max(1, min(32, int(settings.parallel)))
    settings.dpi = max(72, min(600, int(settings.dpi)))
    settings.pandoc_chunk_pages = max(1, min(1000, int(settings.pandoc_chunk_pages)))
    settings.grounding = as_bool(settings.grounding)
    settings.fix_flow = as_bool(settings.fix_flow)
    settings.flow_qwen = as_bool(settings.flow_qwen)
    settings.flow_thinking = as_bool(settings.flow_thinking)
    settings.flow_model = settings.flow_model if settings.flow_model in EDITOR_MODELS else DEFAULT_EDITOR_MODEL
    settings.webp_images = True
    settings.export_ocr_formats = as_bool(settings.export_ocr_formats)
    settings.repair_empty = as_bool(settings.repair_empty)
    settings.notifications = as_bool(settings.notifications)
    return settings


def save_settings(settings: Settings) -> None:
    store = QSettings("skanllm", "desktop")
    for key, value in asdict(settings).items():
        if key == "fixes":
            continue
        store.setValue(key, value)
    store.setValue("fixes", json.dumps(settings.fixes.as_dict(), ensure_ascii=False))
    store.setValue("setup_done", True)
    store.sync()


def needs_first_time_setup() -> bool:
    """True on a fresh profile, but not for existing installations."""

    store = QSettings("skanllm", "desktop")
    if as_bool(store.value("setup_done", False)):
        return False
    if any(store.contains(key) for key in ("engine", "model", "flow_model")):
        store.setValue("setup_done", True)
        store.sync()
        return False
    return True


def mark_setup_done() -> None:
    store = QSettings("skanllm", "desktop")
    store.setValue("setup_done", True)
    store.sync()


def natural_key(path: Path):
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", path.name)]


def collect_files(paths: list[Path]) -> tuple[list[Path], Path | None]:
    files: list[Path] = []
    base = paths[0] if len(paths) == 1 and paths[0].is_dir() else None
    for path in paths:
        if path.is_dir():
            files.extend(item for item in path.rglob("*") if item.is_file() and item.suffix.lower() in SUPPORTED_SUFFIXES)
        elif path.suffix.lower() in SUPPORTED_SUFFIXES:
            files.append(path)
    return sorted(dict.fromkeys(files), key=natural_key), base


def _native_picker(
    arguments: list[str],
    fallback: Callable[[], list[str]],
    kdialog_arguments: list[str] | None = None,
) -> list[str]:
    """Prefer the desktop's own picker: zenity on GTK, kdialog on KDE, Qt as last resort."""

    for name, argv in (("zenity", arguments), ("kdialog", kdialog_arguments)):
        if not argv:
            continue
        executable = shutil.which(name)
        if not executable:
            continue
        result = subprocess.run([executable, *argv], capture_output=True, text=True)
        if result.returncode == 0:
            return [line for line in result.stdout.splitlines() if line]
        if result.returncode == 1:
            return []
    return fallback()


def _kdialog_filter(filters: list[str]) -> str:
    """kdialog wants "glob|label"; zenity labels are already "label | glob"."""

    parts = []
    for label in filters:
        name, _, globs = label.partition("|")
        parts.append(f"{globs.strip()}|{name.strip()}")
    return "\n".join(part for part in parts if part)



def pick_files(parent: QWidget | None, start: str, translator: Translator | None = None) -> list[str]:
    t = translator or Translator()
    return _native_picker(
        [
            "--file-selection",
            f"--title={t('dialogs.choose_documents')}",
            "--multiple",
            "--separator",
            "\n",
            f"--filename={start}/",
            f"--file-filter={t('dialogs.pdf_filter')}",
            f"--file-filter={t('dialogs.images_filter')}",
            f"--file-filter={t('dialogs.all_files_filter')}",
        ],
        lambda: QFileDialog.getOpenFileNames(
            parent,
            t("dialogs.choose_documents"),
            start,
            t("dialogs.documents_filter"),
        )[0],
        [
            "--getopenfilename",
            start,
            _kdialog_filter(
                [t("dialogs.pdf_filter"), t("dialogs.images_filter"), t("dialogs.all_files_filter")]
            ),
            "--multiple",
        ],
    )


def pick_html(parent: QWidget | None, start: str, translator: Translator | None = None) -> list[str]:
    t = translator or Translator()
    return _native_picker(
        [
            "--file-selection",
            f"--title={t('dialogs.choose_html')}",
            f"--filename={start}/",
            f"--file-filter={t('dialogs.html_filter')}",
        ],
        lambda: list(
            QFileDialog.getOpenFileName(
                parent,
                t("dialogs.choose_html"),
                start,
                t("dialogs.html_filter"),
            )[:1]
        ),
        ["--getopenfilename", start, _kdialog_filter([t("dialogs.html_filter")])],
    )


def pick_ready_files(parent: QWidget | None, start: str, translator: Translator | None = None) -> list[str]:
    """Pick several ready OCR artifacts (DocLang/HTML) at once."""

    t = translator or Translator()
    return _native_picker(
        [
            "--file-selection",
            f"--title={t('dialogs.choose_ready')}",
            "--multiple",
            "--separator",
            "\n",
            f"--filename={start}/",
            f"--file-filter={t('dialogs.html_filter')}",
        ],
        lambda: QFileDialog.getOpenFileNames(
            parent,
            t("dialogs.choose_ready"),
            start,
            t("dialogs.html_filter"),
        )[0],
        ["--getopenfilename", start, _kdialog_filter([t("dialogs.html_filter")]), "--multiple"],
    )


def pick_cover(parent: QWidget | None, start: str, translator: Translator | None = None) -> list[str]:
    """Pick a cover image with the native picker."""

    t = translator or Translator()
    return _native_picker(
        [
            "--file-selection",
            f"--title={t('dialogs.choose_cover')}",
            f"--filename={start}/",
            f"--file-filter={t('dialogs.image_filter')}",
        ],
        lambda: list(
            QFileDialog.getOpenFileName(
                parent,
                t("dialogs.choose_cover"),
                start,
                t("dialogs.image_filter"),
            )[:1]
        ),
        ["--getopenfilename", start, _kdialog_filter([t("dialogs.image_filter")])],
    )


def pick_directory(parent: QWidget | None, start: str, title: str) -> list[str]:
    def fallback() -> list[str]:
        path = QFileDialog.getExistingDirectory(parent, title, start)
        return [path] if path else []

    return _native_picker(
        ["--file-selection", "--directory", f"--title={title}", f"--filename={start}/"],
        fallback,
        ["--getexistingdirectory", start],
    )


def model_label(settings: Settings) -> str:
    return engines.get(settings.engine).label_for(settings.model)


def settings_summary(settings: Settings) -> str:
    adapter = engines.get(settings.engine)
    flags = []
    if adapter.mode:
        flags.append(adapter.mode)
    elif adapter.supports_grounding and settings.grounding:
        flags.append("grounding")
    if adapter.supports_mtp:
        flags.append("MTP")
    if settings.fix_flow:
        flags.append("fix-flow")
    if settings.fix_flow and settings.flow_qwen:
        flags.append(editor_model(settings.flow_model).label)
    if settings.webp_images:
        flags.append("WebP")
    return " · ".join([model_label(settings), *flags])


class TaskWorker(QThread):
    result = Signal(object)
    failed = Signal(str)

    def __init__(self, function: Callable, *args, parent: QObject | None = None):
        super().__init__(parent)
        self.function = function
        self.args = args

    def run(self) -> None:
        try:
            self.result.emit(self.function(*self.args))
        except Exception as error:
            self.failed.emit(str(error))


class OcrWorker(QThread):
    progress = Signal(dict)
    result = Signal(dict)
    failed = Signal(str)

    def __init__(self, paths: list[Path], base: Path | None, output_dir: Path, settings: Settings, output_format: str, filename: str, batch: bool, metadata: DocumentMetadata, resume: bool = False):
        super().__init__()
        self.paths = paths
        self.resume = resume
        self.base = base
        self.output_dir = output_dir
        self.settings = settings
        self.output_format = output_format
        self.filename = filename
        self.batch = batch
        self.metadata = metadata
        self.exports: list[ExportDocument] | None = None
        self._cancel = threading.Event()
        self._pause = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def pause(self) -> None:
        self._pause.set()

    def run(self) -> None:
        try:
            uploads = []
            for path in self.paths:
                name = path.relative_to(self.base).as_posix() if self.base else path.name
                uploads.append((name, path))
            config = run_config(
                self.settings,
                output_dir=self.output_dir,
                filename=self.filename,
                output_format=self.output_format,
                metadata=self.metadata,
                batch=self.batch,
                resume=self.resume,
                auto_edit=False,
                auto_export=False,
            )
            with managed_local_server(config, progress=self.progress.emit):
                payload = _ocr_uploads(
                    config,
                    uploads,
                    retain_exports=lambda documents: setattr(self, "exports", documents),
                    progress=self.progress.emit,
                    should_stop=self._cancel.is_set,
                    should_pause=self._pause.is_set,
                )
        except Exception as error:
            from skanllm_core.session import log_failure

            log_failure(self.output_dir, "OCR nie powiódł się", error)
            self.failed.emit(str(error))
        else:
            self.result.emit(payload)


class FullWorker(QThread):
    """OCR/import → AI editing → export with pause and crash checkpoints."""

    progress = Signal(dict)
    result = Signal(dict)
    failed = Signal(str)
    paused = Signal(dict)

    def __init__(
        self,
        paths: list[Path],
        ready_files: list[Path],
        base: Path | None,
        output_dir: Path,
        settings: Settings,
        output_format: str,
        filename: str,
        batch: bool,
        metadata: DocumentMetadata,
        resume: bool = False,
    ):
        super().__init__()
        self.paths = paths
        self.ready_files = ready_files
        self.base = base
        self.output_dir = output_dir
        self.settings = settings
        self.output_format = output_format
        self.filename = filename
        self.batch = batch
        self.metadata = metadata
        self.resume = resume
        self.documents: list[ExportDocument] = []
        self.paths_out: list[Path] = []
        self.errors: list[str] = []
        self.stage = runner.OCR
        self._cancel = threading.Event()
        self._pause = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def pause(self) -> None:
        self._pause.set()

    def _cancel_check(self) -> None:
        if self._cancel.is_set():
            raise PipelineCancelled(code=WORKFLOW_CANCELLED)

    def _adopt(self, state: runner.RunState) -> None:
        self.documents = state.documents
        self.paths_out = state.paths_out
        self.errors = state.errors
        self.stage = state.stage
        self.output_format = state.config.output_format
        self.filename = state.config.filename
        self.batch = state.config.batch
        if state.config.metadata is not None:
            self.metadata = state.config.metadata

    def run(self) -> None:
        try:
            uploads = [
                (path.relative_to(self.base).as_posix() if self.base else path.name, path)
                for path in self.paths
            ]
            config = run_config(
                self.settings,
                output_dir=self.output_dir,
                filename=self.filename,
                output_format=self.output_format,
                metadata=self.metadata,
                batch=self.batch,
                resume=self.resume,
            )
            state = runner.run(
                config,
                uploads=uploads,
                ready_paths=list(self.ready_files) or None,
                resume=self.resume,
                progress=self.progress.emit,
                should_stop=self._cancel_check,
                should_pause=self._pause.is_set,
                manage_server=True,
            )
        except runner.RunPaused as paused:
            self._adopt(paused.state)
            self.paused.emit({"stage": paused.stage, "documents": len(self.documents)})
        except PipelineCancelled as error:
            self.failed.emit(str(error))
        except Exception as error:  # noqa: BLE001 - shown to the user
            from skanllm_core.session import log_failure

            log_failure(self.output_dir, "Pełny przebieg nie powiódł się", error)
            self.failed.emit(str(error))
        else:
            self._adopt(state)
            self.result.emit(state.result())


class EditWorker(QThread):
    progress = Signal(dict)
    result = Signal(dict)
    failed = Signal(str)

    def __init__(self, documents: list[ExportDocument], settings: Settings):
        super().__init__()
        self.documents = documents
        self.settings = settings

    def run(self) -> None:
        try:
            reports = edit_documents(
                self.documents,
                run_config(self.settings),
                progress=self.progress.emit,
            )
        except Exception as error:  # noqa: BLE001 - shown to the user
            self.failed.emit(str(error))
        else:
            self.result.emit(
                {
                    "ok": True,
                    "stage": "edit",
                    "reports": {
                        "headings": sum(report.headings for report in reports),
                        "merged": sum(report.blocks_merged for report in reports),
                        "reordered": sum(report.pages_reordered for report in reports),
                    },
                }
            )


class HtmlWorker(QThread):
    progress = Signal(dict)
    result = Signal(dict)
    failed = Signal(str)

    def __init__(self, path: Path, output_dir: Path, settings: Settings, output_format: str, filename: str):
        super().__init__()
        self.path = path
        self.output_dir = output_dir
        self.settings = settings
        self.output_format = output_format
        self.filename = filename
        self.exports: list[ExportDocument] | None = None

    def run(self) -> None:
        try:
            config = run_config(
                self.settings,
                output_dir=self.output_dir,
                filename=self.filename,
                output_format=self.output_format,
                webp_images=True,
            )
            if self.path.suffix.lower() == ".dclg":
                payload = _import_doclang(
                    self.path.read_bytes(),
                    self.path.name,
                    config,
                    retain_exports=lambda documents: setattr(self, "exports", documents),
                    progress=self.progress.emit,
                )
            else:
                payload = _import_html(
                    self.path.read_bytes(),
                    self.path.name,
                    config,
                    retain_exports=lambda documents: setattr(self, "exports", documents),
                    progress=self.progress.emit,
                )
        except Exception as error:
            from skanllm_core.session import log_failure

            log_failure(self.output_dir, "Import nie powiódł się", error)
            self.failed.emit(str(error))
        else:
            self.result.emit(payload)


class ReadyWorker(QThread):
    """Import several ready HTML/DocLang files as one document."""

    progress = Signal(dict)
    result = Signal(dict)
    failed = Signal(str)

    def __init__(self, paths: list[Path], output_dir: Path, settings: Settings, output_format: str, filename: str, metadata: DocumentMetadata):
        super().__init__()
        self.paths = paths
        self.output_dir = output_dir
        self.settings = settings
        self.output_format = output_format
        self.filename = filename
        self.metadata = metadata
        self.exports: list[ExportDocument] | None = None

    def run(self) -> None:
        try:
            payload = _import_ready(
                self.paths,
                run_config(
                    self.settings,
                    output_dir=self.output_dir,
                    filename=self.filename,
                    output_format=self.output_format,
                    metadata=self.metadata,
                    webp_images=True,
                    auto_edit=False,
                    auto_export=False,
                ),
                retain_exports=lambda documents: setattr(self, "exports", documents),
                progress=self.progress.emit,
            )
        except Exception as error:
            from skanllm_core.session import log_failure

            log_failure(self.output_dir, "Import gotowego OCR nie powiódł się", error)
            self.failed.emit(str(error))
        else:
            self.result.emit(payload)


def _scroll_body(dialog: QDialog, min_width: int = 560) -> tuple[QWidget, QVBoxLayout, QHBoxLayout]:
    """Give a dialog a scrollable body and a pinned button row.

    Dialogs that grow with content (a wrapped note, an eleventh checkbox) used to
    squeeze their own widgets below the size the layout needs, which clipped labels.
    Scrolling keeps every row readable and keeps the buttons reachable on small screens.
    """

    outer = QVBoxLayout(dialog)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    content = QWidget()
    body = QVBoxLayout(content)
    body.setContentsMargins(0, 0, 0, 0)
    scroll.setWidget(content)
    outer.addWidget(scroll, 1)
    buttons = QHBoxLayout()
    outer.addLayout(buttons)
    dialog.setMinimumWidth(min_width)
    dialog.setMinimumHeight(320)
    dialog.content = content  # type: ignore[attr-defined]
    return content, body, buttons


def _fit_dialog(dialog: QDialog, content: QWidget, extra: int = 96) -> None:
    """Open at the height the content actually needs, capped by the screen."""

    width = dialog.width()
    needed = content.layout().heightForWidth(width - 24) if content.layout() else -1
    height = (needed if needed > 0 else content.sizeHint().height()) + extra
    screen = dialog.screen()
    if screen:
        available = screen.availableGeometry()
        width = min(width, available.width() - 40)
        height = min(height, available.height() - 60)
    dialog.resize(width, max(height, dialog.minimumHeight()))


class MetadataDialog(QDialog):
    def __init__(self, metadata: DocumentMetadata, translator: Translator, parent: QWidget | None = None, default_title: str = ""):
        super().__init__(parent)
        self.t = translator
        self.setWindowTitle(self.t("metadata.title"))
        self.resize(620, 680)
        content, layout, buttons = _scroll_body(self)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.kind = QComboBox()
        for key, label_key in METADATA_TYPES:
            self.kind.addItem(self.t(label_key), key)
        self.kind.setCurrentIndex(max(0, self.kind.findData(metadata.kind)))
        self.title = QLineEdit(metadata.title or default_title)
        self.author = QLineEdit(metadata.author)
        self.publisher = QLineEdit(metadata.publisher)
        self.year = QLineEdit(metadata.year)
        self.identifier = QLineEdit(metadata.identifier)
        self.identifier.setPlaceholderText(self.t("metadata.identifier_placeholder"))
        self.language = QLineEdit(metadata.language or "pl")
        form.addRow(self.t("metadata.type"), self.kind)
        form.addRow(self.t("metadata.document_title"), self.title)
        form.addRow(self.t("metadata.author"), self.author)
        form.addRow(self.t("metadata.publisher"), self.publisher)
        form.addRow(self.t("metadata.year"), self.year)
        form.addRow(self.t("metadata.identifier"), self.identifier)
        form.addRow(self.t("metadata.language"), self.language)
        layout.addLayout(form)

        self.cover_group = QGroupBox(self.t("metadata.cover"))
        cover_layout = QVBoxLayout(self.cover_group)
        self.cover_page = QRadioButton(self.t("metadata.cover_page"))
        self.cover_file = QRadioButton(self.t("metadata.cover_file"))
        self.cover_url = QRadioButton(self.t("metadata.cover_url"))
        self.cover_path = QLineEdit()
        self.cover_browse = QPushButton(self.t("metadata.cover_browse"))
        path_row = QHBoxLayout()
        path_row.addWidget(self.cover_path, 1)
        path_row.addWidget(self.cover_browse)
        self.cover_link = QLineEdit()
        self.cover_link.setPlaceholderText("https://...")
        cover_layout.addWidget(self.cover_page)
        cover_layout.addWidget(self.cover_file)
        cover_layout.addLayout(path_row)
        cover_layout.addWidget(self.cover_url)
        cover_layout.addWidget(self.cover_link)
        cover_note = QLabel(self.t("metadata.cover_note"))
        cover_note.setWordWrap(True)
        cover_note.setObjectName("hint-label")
        cover_layout.addWidget(cover_note)
        layout.addWidget(self.cover_group)

        choice = str(metadata.cover or "").strip()
        if choice.startswith("file:"):
            self.cover_file.setChecked(True)
            self.cover_path.setText(choice[5:])
        elif choice.startswith("url:"):
            self.cover_url.setChecked(True)
            self.cover_link.setText(choice[4:])
        else:
            self.cover_page.setChecked(True)
        self.cover_browse.clicked.connect(self.pick_cover)
        for button in (self.cover_page, self.cover_file, self.cover_url):
            button.toggled.connect(self.update_cover_fields)
        self.update_cover_fields()

        note = QLabel(self.t("metadata.note"))
        note.setWordWrap(True)
        note.setObjectName("hint-label")
        layout.addWidget(note)
        save = QPushButton(self.t("common.apply"))
        save.setObjectName("primary-action")
        cancel = QPushButton(self.t("common.cancel"))
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        save.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        _fit_dialog(self, content)

    def update_cover_fields(self) -> None:
        self.cover_path.setEnabled(self.cover_file.isChecked())
        self.cover_browse.setEnabled(self.cover_file.isChecked())
        self.cover_link.setEnabled(self.cover_url.isChecked())

    def pick_cover(self) -> None:
        picked = pick_cover(self, self.cover_path.text().strip(), self.t)
        if picked:
            self.cover_path.setText(picked[0])

    def metadata(self) -> DocumentMetadata:
        cover = ""
        if self.cover_file.isChecked():
            path = self.cover_path.text().strip()
            cover = f"file:{path}" if path else ""
        elif self.cover_url.isChecked():
            link = self.cover_link.text().strip()
            cover = f"url:{link}" if link else ""
        return DocumentMetadata(
            kind=self.kind.currentData(),
            title=self.title.text().strip(),
            author=self.author.text().strip(),
            publisher=self.publisher.text().strip(),
            year=self.year.text().strip(),
            identifier=self.identifier.text().strip(),
            language=self.language.text().strip() or "pl",
            cover=cover,
        )


class FixesDialog(QDialog):
    """Fine-grained toggles for post-OCR scripts and the LLM redactor."""

    def __init__(self, fixes: Fixes, translator: Translator, parent: QWidget | None = None):
        super().__init__(parent)
        self.t = translator
        self.setWindowTitle(self.t("fixes.title"))
        self.resize(660, 640)
        content, layout, buttons = _scroll_body(self, 620)
        self.boxes: dict[str, QCheckBox] = {}
        for group_key, items in FIX_GROUPS:
            group = QGroupBox(self.t(group_key))
            group_layout = QVBoxLayout(group)
            for key, label_key, help_key in items:
                checkbox = QCheckBox(self.t(label_key))
                checkbox.setChecked(bool(getattr(fixes, key)))
                checkbox.setToolTip(self.t(help_key))
                self.boxes[key] = checkbox
                group_layout.addWidget(checkbox)
            layout.addWidget(group)
        for label_key, value in (
            ("fixes.enable_all", True),
            ("fixes.disable_all", False),
        ):
            button = QPushButton(self.t(label_key))
            button.clicked.connect(lambda _checked=False, state=value: self.set_all(state))
            buttons.addWidget(button)
        defaults = QPushButton(self.t("settings.restore_defaults"))
        defaults.clicked.connect(lambda: self.apply(Fixes()))
        buttons.addWidget(defaults)
        buttons.addStretch(1)
        cancel = QPushButton(self.t("common.cancel"))
        save = QPushButton(self.t("common.apply"))
        save.setObjectName("primary-action")
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addStretch(1)
        _fit_dialog(self, content)

    def set_all(self, state: bool) -> None:
        for checkbox in self.boxes.values():
            checkbox.setChecked(state)

    def apply(self, fixes: Fixes) -> None:
        for key, checkbox in self.boxes.items():
            checkbox.setChecked(bool(getattr(fixes, key)))

    def values(self) -> Fixes:
        return Fixes(**{key: checkbox.isChecked() for key, checkbox in self.boxes.items()})


class ModelWorker(QThread):
    line = Signal(str)
    done = Signal(bool, str)

    def __init__(self, action: str, reference: str):
        super().__init__()
        self.action = action
        self.reference = reference

    def run(self) -> None:
        try:
            if self.action == "pull":
                catalog.install_model(self.reference, self.line.emit, accept_license=True)
            else:
                catalog.remove_model(self.reference)
        except Exception as error:  # noqa: BLE001 - shown to the user
            self.done.emit(False, str(error))
        else:
            self.done.emit(True, "")


class ModelManagerDialog(QDialog):
    """Download, inspect and delete OCR and editor models."""

    def __init__(self, translator: Translator, parent: QWidget | None = None):
        super().__init__(parent)
        from skanllm_core.server import list_models

        self.t = translator
        self._list_models = list_models
        self.entries: list[dict] = []
        self.worker: ModelWorker | None = None
        self.setWindowTitle(self.t("models.title"))
        self.resize(760, 420)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            [
                self.t("models.model"),
                self.t("models.role"),
                self.t("models.size"),
                self.t("models.status"),
            ]
        )
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self.update_buttons)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.refresh_button = QPushButton(self.t("models.refresh"))
        self.download_button = QPushButton(self.t("models.download"))
        self.delete_button = QPushButton(self.t("models.delete"))
        self.close_button = QPushButton(self.t("common.close"))
        buttons = QHBoxLayout()
        buttons.addWidget(self.refresh_button)
        buttons.addWidget(self.download_button)
        buttons.addWidget(self.delete_button)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.addWidget(self.table, 1)
        body_layout.addWidget(self.progress)
        body_layout.addWidget(self.status)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        layout = QVBoxLayout(self)
        layout.addWidget(scroll, 1)
        layout.addLayout(buttons)
        self.refresh_button.clicked.connect(self.refresh)
        self.download_button.clicked.connect(lambda: self.start("pull"))
        self.delete_button.clicked.connect(self.remove)
        self.close_button.clicked.connect(self.reject)
        self.refresh()

    def refresh(self) -> None:
        installed = self._list_models()
        self.entries = catalog.catalog_entries(installed)
        self.table.setRowCount(len(self.entries))
        for row, entry in enumerate(self.entries):
            role_key = "models.role_ocr" if entry["role"] == "ocr" else "models.role_editor"
            values = [
                entry["label"],
                self.t(role_key),
                entry["size"],
                self.t("models.installed") if entry["installed"] else self.t("models.missing"),
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.UserRole, entry["reference"])
                    item.setToolTip(entry["reference"])
                self.table.setItem(row, column, item)
        self.update_buttons()

    def selected(self) -> dict | None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self.entries):
            return None
        return self.entries[row]

    def update_buttons(self) -> None:
        busy = self.worker is not None and self.worker.isRunning()
        choice = self.selected()
        self.download_button.setEnabled(bool(choice) and not busy and not choice["installed"])
        self.delete_button.setEnabled(bool(choice) and not busy and choice["installed"])
        self.refresh_button.setEnabled(not busy)

    def start(self, action: str) -> None:
        choice = self.selected()
        if choice is None or (self.worker is not None and self.worker.isRunning()):
            return
        if choice.get("license_required") and action == "pull" and not choice["installed"]:
            reply = QMessageBox.question(
                self,
                self.t(choice["license_title"]),
                self.t(choice["license_text"]),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        self.worker = ModelWorker(action, choice["reference"])
        self.progress.show()
        self.status.setText(
            self.t("models.downloading", model=choice["reference"])
            if action == "pull"
            else self.t("models.deleting", model=choice["reference"])
        )
        self.worker.line.connect(self.on_line)
        self.worker.done.connect(self.on_done)
        self.worker.finished.connect(self.update_buttons)
        self.update_buttons()
        self.worker.start()

    def on_line(self, text: str) -> None:
        self.status.setText(text[:240] or self.t("models.working"))

    def on_done(self, ok: bool, error: str) -> None:
        self.progress.hide()
        self.worker = None
        self.status.setText(self.t("models.done") if ok else error)
        self.refresh()
        if not ok:
            QMessageBox.critical(self, self.t("models.title"), error)
        self.update_buttons()

    def remove(self) -> None:
        choice = self.selected()
        if choice is None:
            return
        reply = QMessageBox.question(
            self,
            self.t("models.delete"),
            self.t("models.delete_question", model=choice["reference"]),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.start("rm")

    def reject(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            return
        super().reject()


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, translator: Translator, parent: QWidget | None = None):
        super().__init__(parent)
        self.t = translator
        self.setWindowTitle(self.t("settings.title"))
        self.setMinimumWidth(560)
        self.resize(640, 720)
        self.settings = settings
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        layout.setSpacing(10)

        def label(key: str) -> QLabel:
            widget = QLabel(self.t(key))
            widget.setWordWrap(True)
            widget.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            return widget

        def add_group(title_key: str) -> tuple[QGroupBox, QFormLayout]:
            group = QGroupBox(self.t(title_key))
            group_form = QFormLayout(group)
            group_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            group_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
            group_form.setHorizontalSpacing(12)
            group_form.setVerticalSpacing(8)
            layout.addWidget(group)
            return group, group_form

        self.engine = QComboBox()
        for engine in engines.all():
            self.engine.addItem(engine.settings_label or engine.label, engine.key)
        self.engine.setCurrentIndex(max(0, self.engine.findData(settings.engine)))
        self.language = QComboBox()
        self.language.addItem(self.t("settings.language_system"), "system")
        for language in available_languages():
            self.language.addItem(language.name, language.code)
        self.language.setCurrentIndex(max(0, self.language.findData(settings.language)))
        self.parallel = QSpinBox()
        self.parallel.setRange(1, 32)
        self.parallel.setValue(settings.parallel)
        self.dpi = QSpinBox()
        self.dpi.setRange(72, 600)
        self.dpi.setValue(settings.dpi)
        self.pandoc = QSpinBox()
        self.pandoc.setRange(1, 1000)
        self.pandoc.setValue(settings.pandoc_chunk_pages)
        self.grounding = QCheckBox(self.t("settings.grounding"))
        self.grounding.setChecked(settings.grounding)
        self.fix_flow = QCheckBox(self.t("settings.fix_flow"))
        self.fix_flow.setChecked(settings.fix_flow)
        self.export_ocr = QCheckBox(self.t("settings.export_ocr"))
        self.export_ocr.setChecked(settings.export_ocr_formats)
        self.export_ocr.setToolTip(self.t("settings.export_ocr_help"))
        self.repair_empty = QCheckBox(self.t("settings.repair_empty"))
        self.repair_empty.setChecked(settings.repair_empty)
        self.notifications = QCheckBox(self.t("settings.notifications"))
        self.notifications.setChecked(settings.notifications)
        self.notifications.setToolTip(self.t("settings.notifications_help"))
        self.fixes = settings.fixes
        self.editor_active = QCheckBox(self.t("settings.editor_active"))
        self.editor_active.setChecked(settings.flow_qwen)
        self.editor_thinking = QCheckBox(self.t("settings.editor_thinking"))
        self.editor_thinking.setChecked(settings.flow_thinking)
        self.editor_thinking.setToolTip(self.t("settings.editor_thinking_help"))
        self.editor_model = QComboBox()
        for key, model in EDITOR_MODELS.items():
            self.editor_model.addItem(model.label, key)
        self.editor_model.setCurrentIndex(max(0, self.editor_model.findData(settings.flow_model)))
        self.models_button = QPushButton(self.t("settings.models"))
        self.models_button.clicked.connect(self.manage_models)

        self.engine.setToolTip(self.t("settings.note"))
        ocr_group, ocr_form = add_group("settings.group_ocr")
        ocr_form.addRow(label("settings.engine"), self.engine)
        ocr_form.addRow(label("settings.parallel"), self.parallel)
        ocr_form.addRow(label("settings.dpi"), self.dpi)
        ocr_form.addRow(self.grounding)
        ocr_form.addRow(self.repair_empty)
        ramalama_link = QLabel(f'<a href="https://ramalama.ai/">{self.t("settings.ramalama_setup")}</a>')
        ramalama_link.setOpenExternalLinks(True)
        ramalama_link.setWordWrap(True)
        ocr_form.addRow(ramalama_link)

        editor_group, editor_form = add_group("settings.group_editor")
        editor_form.addRow(self.fix_flow)
        editor_form.addRow(self.editor_active)
        editor_form.addRow(label("settings.editor_model"), self.editor_model)
        editor_form.addRow(self.editor_thinking)
        self.fixes_button = QPushButton(self.t("settings.fixes"))
        self.fixes_button.setToolTip(self.t("settings.fixes_help"))
        self.fixes_button.clicked.connect(self.edit_fixes)
        editor_form.addRow(self.fixes_button)
        self.editor_model.setToolTip(self.t("settings.editor_help"))
        self.editor_active.setToolTip(self.t("settings.editor_help"))

        output_group, output_form = add_group("settings.group_output")
        output_form.addRow(label("settings.language"), self.language)
        output_form.addRow(label("settings.pandoc_pages"), self.pandoc)
        output_form.addRow(self.export_ocr)
        output_form.addRow(self.notifications)

        self.restore_defaults = QPushButton(self.t("settings.restore_defaults"))
        tools_row = QHBoxLayout()
        tools_row.addWidget(self.models_button)
        tools_row.addStretch(1)
        tools_row.addWidget(self.restore_defaults)
        layout.addLayout(tools_row)
        buttons = QHBoxLayout()
        self.save_button = QPushButton(self.t("common.save"))
        self.save_button.setObjectName("primary-action")
        self.close_button = QPushButton(self.t("common.close"))
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)
        buttons.addWidget(self.save_button)
        outer.addLayout(buttons)
        self.engine.currentIndexChanged.connect(self.update_fields)
        self.fix_flow.toggled.connect(self.update_fields)
        self.editor_active.toggled.connect(self.update_fields)
        self.restore_defaults.clicked.connect(self.restore_default_values)
        self.save_button.clicked.connect(self.save)
        self.close_button.clicked.connect(self.reject)
        self.update_fields()

    def restore_default_values(self) -> None:
        defaults = Settings()
        self.parallel.setValue(defaults.parallel)
        self.dpi.setValue(defaults.dpi)
        self.pandoc.setValue(defaults.pandoc_chunk_pages)
        self.update_fields()

    def manage_models(self) -> None:
        ModelManagerDialog(self.t, self).exec()

    def edit_fixes(self) -> None:
        dialog = FixesDialog(self.fixes, self.t, self)
        if dialog.exec():
            self.fixes = dialog.values()

    def values(self) -> Settings:
        engine = self.engine.currentData()
        return Settings(
            engine=engine,
            model=default_model(engine, self.settings.model),
            url=self.settings.url,
            parallel=self.parallel.value(),
            dpi=self.dpi.value(),
            pandoc_chunk_pages=self.pandoc.value(),
            grounding=self.grounding.isChecked(),
            fix_flow=self.fix_flow.isChecked(),
            flow_qwen=self.fix_flow.isChecked() and self.editor_active.isChecked(),
            flow_thinking=self.editor_thinking.isChecked(),
            flow_model=self.editor_model.currentData(),
            webp_images=True,
            export_ocr_formats=self.export_ocr.isChecked(),
            repair_empty=self.repair_empty.isChecked(),
            notifications=self.notifications.isChecked(),
            language=self.language.currentData(),
            fixes=self.fixes,
        )

    def update_fields(self) -> None:
        adapter = engines.get(self.engine.currentData())
        self.parallel.setEnabled(adapter.uses_parallel)
        self.dpi.setEnabled(adapter.uses_dpi)
        self.grounding.setEnabled(adapter.supports_grounding)
        self.editor_active.setEnabled(self.fix_flow.isChecked())
        self.editor_thinking.setEnabled(self.fix_flow.isChecked() and self.editor_active.isChecked())
        self.editor_model.setEnabled(self.fix_flow.isChecked() and self.editor_active.isChecked())

    def save(self) -> None:
        self.settings = self.values()
        self.parent().apply_settings(self.settings)
        self.accept()


class FirstRunDialog(QDialog):
    """First-start wizard: hardware summary, model recommendation and choices."""

    def __init__(
        self,
        settings: Settings,
        translator: Translator,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.t = translator
        self.settings = settings
        self.hardware = detect_hardware()
        self.recommendation = recommend_models(self.hardware)
        self.setWindowTitle(self.t("setup.title"))
        self.resize(680, 660)
        content, layout, buttons = _scroll_body(self, 640)
        intro = QLabel(self.t("setup.intro"))
        intro.setWordWrap(True)
        layout.addWidget(intro)

        hardware_group = QGroupBox(self.t("setup.hardware"))
        hardware_form = QFormLayout(hardware_group)
        hardware_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        hardware_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        for key, text in (
            ("setup.cpu", self._cpu_text()),
            ("setup.ram", self._ram_text()),
            ("setup.gpu", self._gpu_text()),
        ):
            value = QLabel(text)
            value.setWordWrap(True)
            hardware_form.addRow(self.t(key), value)
        layout.addWidget(hardware_group)

        ocr_group = QGroupBox(self.t("setup.ocr"))
        ocr_layout = QVBoxLayout(ocr_group)
        self.engine = QComboBox()
        for engine in engines.all():
            self.engine.addItem(engine.settings_label or engine.label, engine.key)
        self.engine.setCurrentIndex(max(0, self.engine.findData(self.recommendation.engine)))
        ocr_layout.addWidget(self.engine)
        recommended_engine = engines.get(self.recommendation.engine)
        self.ocr_recommendation = QLabel(
            self.t("setup.recommended", model=recommended_engine.settings_label or recommended_engine.label)
            + "\n"
            + self.t(self.recommendation.ocr_reason)
        )
        self.ocr_recommendation.setObjectName("recommendation")
        self.ocr_recommendation.setWordWrap(True)
        ocr_layout.addWidget(self.ocr_recommendation)
        layout.addWidget(ocr_group)

        editor_group = QGroupBox(self.t("setup.editor"))
        editor_layout = QVBoxLayout(editor_group)
        self.editor_active = QCheckBox(self.t("settings.editor_active"))
        self.editor_active.setChecked(self.recommendation.editor_enabled)
        editor_layout.addWidget(self.editor_active)
        self.editor_model = QComboBox()
        for key, model in EDITOR_MODELS.items():
            self.editor_model.addItem(model.label, key)
        self.editor_model.setCurrentIndex(max(0, self.editor_model.findData(self.recommendation.editor_model)))
        editor_form = QFormLayout()
        editor_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        editor_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        editor_form.addRow(self.t("settings.editor_model"), self.editor_model)
        editor_layout.addLayout(editor_form)
        recommended_editor = EDITOR_MODELS.get(self.recommendation.editor_model, EDITOR_MODELS[DEFAULT_EDITOR_MODEL])
        self.editor_recommendation = QLabel(
            self.t("setup.recommended", model=recommended_editor.label)
            + "\n"
            + self.t(self.recommendation.editor_reason)
        )
        self.editor_recommendation.setObjectName("recommendation")
        self.editor_recommendation.setWordWrap(True)
        editor_layout.addWidget(self.editor_recommendation)
        layout.addWidget(editor_group)

        models_row = QHBoxLayout()
        self.models_button = QPushButton(self.t("settings.models"))
        self.models_button.clicked.connect(self.manage_models)
        models_row.addWidget(self.models_button)
        models_row.addStretch(1)
        layout.addLayout(models_row)
        models_hint = QLabel(self.t("setup.models_hint"))
        models_hint.setWordWrap(True)
        models_hint.setObjectName("hint-label")
        layout.addWidget(models_hint)

        self.skip_button = QPushButton(self.t("setup.skip"))
        self.save_button = QPushButton(self.t("setup.finish"))
        self.save_button.setObjectName("primary-action")
        self.save_button.setDefault(True)
        buttons.addStretch(1)
        buttons.addWidget(self.skip_button)
        buttons.addWidget(self.save_button)
        self.skip_button.clicked.connect(self.reject)
        self.save_button.clicked.connect(self.accept)
        self.editor_active.toggled.connect(self.update_fields)
        self.update_fields()
        _fit_dialog(self, content)

    def _cpu_text(self) -> str:
        if not self.hardware.cpu:
            return self.t("setup.unknown")
        return self.t("setup.cpu_value", model=self.hardware.cpu, cores=self.hardware.cores)

    def _ram_text(self) -> str:
        if self.hardware.ram_gb is None:
            return self.t("setup.unknown")
        return f"{self.hardware.ram_gb:.1f} GB"

    def _gpu_text(self) -> str:
        if not self.hardware.gpus:
            return self.t("setup.no_gpu")
        parts = []
        for gpu in self.hardware.gpus:
            if gpu.vram_gb is not None:
                parts.append(f"{gpu.name} ({gpu.vram_gb:.1f} GB)")
            else:
                parts.append(gpu.name)
        return " · ".join(parts)

    def update_fields(self) -> None:
        self.editor_model.setEnabled(self.editor_active.isChecked())

    def manage_models(self) -> None:
        ModelManagerDialog(self.t, self).exec()

    def values(self) -> Settings:
        engine_key = self.engine.currentData()
        return replace(
            self.settings,
            engine=engine_key,
            model=default_model(engine_key, self.settings.model),
            flow_qwen=self.editor_active.isChecked(),
            flow_model=self.editor_model.currentData(),
        )


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        install_ux_style()
        self.setWindowTitle(f"skanLLM {__version__}")
        self.setWindowIcon(QIcon.fromTheme("skanllm"))
        self.resize(1440, 900)
        self.setMinimumSize(980, 680)
        self.setAcceptDrops(True)
        self.settings = load_settings()
        self.t = Translator(self.settings.language)
        self.files: list[Path] = []
        self.ready_files: list[Path] = []
        self.base_dir: Path | None = None
        self.ocr_worker: OcrWorker | HtmlWorker | None = None
        self.full_worker: FullWorker | None = None
        self.task_worker: TaskWorker | None = None
        self.output_paths: list[Path] = []
        self.last_markdown = ""
        self.last_export_documents: list[ExportDocument] = []
        self.last_names: list[str] = []
        self.metadata = DocumentMetadata()
        self.auto_title: str | None = None
        self.auto_filename: str | None = None
        self.queue_done = 0
        self.queue_total = 0
        self.paused = False
        self.paused_mode = "ocr"
        self.pause_requested = False
        self.edit_worker: EditWorker | None = None
        self.edited = False
        self.stage_success = False
        self.raw_documents: list[ExportDocument] = []
        self.closing = False
        self.build_ui()
        self.apply_settings(self.settings, save=False)

    def build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(10)

        header = QHBoxLayout()
        self.brand = QLabel("skanllm")
        self.brand.setObjectName("brand")
        self.status_label = QLabel("")
        self.status_label.setObjectName("server-state")
        self.status_label.setWordWrap(True)
        self.status_label.setMinimumWidth(220)
        self.status_label.setMaximumWidth(420)
        self.settings_button = QPushButton(self.t("common.settings"))
        header.addWidget(self.brand)
        header.addSpacing(12)
        self.workflow_steps: list[QLabel] = []
        for key in ("main.step_ocr", "main.step_edit", "main.step_export"):
            step = QLabel(self.t(key))
            step.setObjectName("workflow-step")
            step.setProperty("state", "idle")
            self.workflow_steps.append(step)
            header.addWidget(step)
        header.addSpacing(4)
        header.addStretch(1)
        header.addWidget(self.status_label)
        header.addWidget(self.settings_button)
        root.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(12)
        root.addLayout(body, 1)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(10)
        left.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self.inputs_group = QGroupBox(self.t("main.inputs"))
        self.inputs_group.setObjectName("inputs-group")
        input_layout = QVBoxLayout(self.inputs_group)
        self.file_list = HintListWidget(self.t("main.drop_empty"))
        self.file_list.setSelectionMode(QListWidget.ExtendedSelection)
        self.file_list.setWordWrap(True)
        self.file_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.file_list.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.file_list.setAlternatingRowColors(True)
        self.file_list.setMinimumHeight(100)
        self.file_list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        ocr_tab = QWidget()
        ocr_layout = QVBoxLayout(ocr_tab)
        ocr_layout.setContentsMargins(0, 6, 0, 0)
        ocr_layout.addWidget(self.file_list, 1)
        file_buttons = QGridLayout()
        self.files_button = QPushButton(self.t("main.choose_files"))
        self.folder_button = QPushButton(self.t("main.choose_folder"))
        self.remove_button = QPushButton(self.t("main.remove"))
        self.clear_button = QPushButton(self.t("main.clear"))
        file_buttons.addWidget(self.files_button, 0, 0)
        file_buttons.addWidget(self.folder_button, 0, 1)
        file_buttons.addWidget(self.remove_button, 1, 0)
        file_buttons.addWidget(self.clear_button, 1, 1)
        ocr_layout.addLayout(file_buttons)

        ready_tab = QWidget()
        ready_layout = QVBoxLayout(ready_tab)
        ready_layout.setContentsMargins(0, 6, 0, 0)
        self.ready_list = HintListWidget(self.t("main.ready_empty"))
        self.ready_list.setSelectionMode(QListWidget.ExtendedSelection)
        self.ready_list.setWordWrap(True)
        self.ready_list.setAlternatingRowColors(True)
        self.ready_list.setMinimumHeight(90)
        ready_layout.addWidget(self.ready_list, 1)
        ready_buttons = QGridLayout()
        self.ready_add_button = QPushButton(self.t("main.ready_add"))
        self.ready_remove_button = QPushButton(self.t("main.remove"))
        self.ready_clear_button = QPushButton(self.t("main.clear"))
        ready_buttons.addWidget(self.ready_add_button, 0, 0, 1, 2)
        ready_buttons.addWidget(self.ready_remove_button, 1, 0)
        ready_buttons.addWidget(self.ready_clear_button, 1, 1)
        ready_layout.addLayout(ready_buttons)

        session_tab = QWidget()
        session_layout = QVBoxLayout(session_tab)
        session_layout.setContentsMargins(0, 6, 0, 0)
        self.session_hint = QLabel(self.t("main.session_hint"))
        self.session_hint.setWordWrap(True)
        self.session_status = QLabel(self.t("main.session_none"))
        self.session_status.setWordWrap(True)
        self.session_choose_button = QPushButton(self.t("main.session_choose"))
        self.session_resume_button = QPushButton(self.t("main.session_resume"))
        self.session_ready_button = QPushButton(self.t("main.session_ready"))
        self.session_resume_button.setEnabled(False)
        self.session_ready_button.setEnabled(False)
        session_layout.addWidget(self.session_hint)
        session_layout.addWidget(self.session_status)
        session_layout.addWidget(self.session_choose_button)
        session_layout.addWidget(self.session_resume_button)
        session_layout.addWidget(self.session_ready_button)
        session_layout.addStretch(1)
        self.session = None

        self.input_tabs = QTabWidget()
        self.input_tabs.tabBar().setElideMode(Qt.ElideRight)
        self.input_tabs.tabBar().setExpanding(False)
        self.input_tabs.addTab(ocr_tab, self.t("main.tab_ocr"))
        self.input_tabs.addTab(ready_tab, self.t("main.tab_ready"))
        self.input_tabs.addTab(session_tab, self.t("main.tab_session"))
        input_layout.addWidget(self.input_tabs, 1)
        self.inputs_help = QLabel(self.t("main.inputs_help"))
        self.inputs_help.setWordWrap(True)
        input_layout.addWidget(self.inputs_help)
        left_layout.addWidget(self.inputs_group, 3)

        self.export_group = QGroupBox(self.t("main.export"))
        export_layout = QVBoxLayout(self.export_group)
        self.export_form = QFormLayout()
        self.export_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.export_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.format = QComboBox()
        for key, label in (
            ("markdown", "Markdown"),
            ("html", self.t("main.format_html")),
            ("pdf", self.t("main.format_pdf")),
            ("docx", "DOCX"),
            ("odt", "ODT"),
            ("epub", "EPUB"),
            ("doclang", "DocLang (XML)"),
        ):
            self.format.addItem(label, key)
        self.batch = QCheckBox(self.t("main.batch"))
        self.filename = QLineEdit()
        self.filename.textEdited.connect(lambda _value: setattr(self, "auto_filename", None))
        self.metadata_type = QComboBox()
        for key, label_key in METADATA_TYPES:
            self.metadata_type.addItem(self.t(label_key), key)
        self.metadata_button = QPushButton(self.t("main.metadata_edit"))
        metadata_widget = QWidget()
        metadata_row = QHBoxLayout(metadata_widget)
        metadata_row.setContentsMargins(0, 0, 0, 0)
        metadata_row.addWidget(self.metadata_type, 1)
        metadata_row.addWidget(self.metadata_button)
        self.output_dir = QLineEdit()
        self.output_dir.setReadOnly(True)
        self.output_dir.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.output_button = QPushButton(self.t("common.change"))
        output_widget = QWidget()
        output_row = QHBoxLayout(output_widget)
        output_row.setContentsMargins(0, 0, 0, 0)
        output_row.addWidget(self.output_dir, 1)
        output_row.addWidget(self.output_button)
        self.format_label = QLabel(self.t("main.format"))
        self.mode_label = QLabel(self.t("main.mode"))
        self.name_label = QLabel(self.t("main.name"))
        self.metadata_label = QLabel(self.t("main.metadata"))
        self.output_label = QLabel(self.t("main.output_folder"))
        self.export_form.addRow(self.format_label, self.format)
        self.export_form.addRow(self.mode_label, self.batch)
        self.export_form.addRow(self.name_label, self.filename)
        self.export_form.addRow(self.metadata_label, metadata_widget)
        self.export_form.addRow(self.output_label, output_widget)
        export_layout.addLayout(self.export_form)
        self.metadata_summary = QLabel(self.t("metadata.none"))
        self.metadata_summary.setWordWrap(True)
        export_layout.addWidget(self.metadata_summary)
        self.export_help = QLabel(self.t("main.export_help"))
        self.export_help.setWordWrap(True)
        export_layout.addWidget(self.export_help)
        left_layout.addWidget(self.export_group)

        self.workflow_hint = QLabel(self.t("main.workflow_hint"))
        self.workflow_hint.setWordWrap(True)
        left_layout.addWidget(self.workflow_hint)
        action_row = QHBoxLayout()
        self.run_all_button = QPushButton(self.t("main.run_all"))
        self.run_all_button.setObjectName("primary-action")
        self.run_all_button.setToolTip(self.t("main.run_all_help"))
        self.run_all_button.setEnabled(False)
        self.edit_button = QPushButton(self.t("main.run_edit"))
        self.edit_button.setEnabled(False)
        self.reexport_button = QPushButton(self.t("main.export_action"))
        self.reexport_button.setEnabled(False)
        self.run_button = QPushButton(self.t("main.run"))
        self.files_button.setShortcut(QKeySequence("Ctrl+O"))
        self.files_button.setToolTip(self.t("main.choose_files_help"))
        self.run_all_button.setShortcut(QKeySequence("Ctrl+Return"))
        self.settings_button.setShortcut(QKeySequence("Ctrl+,"))
        self.settings_button.setToolTip(self.t("common.settings_help"))
        self.run_button.setToolTip(self.t("main.run_help"))
        action_row.addWidget(self.run_all_button)
        action_row.addStretch(1)
        action_row.addWidget(self.edit_button)
        action_row.addWidget(self.reexport_button)
        action_row.addWidget(self.run_button)
        self.stage_status = QLabel(self.t("main.stage_empty"))
        self.stage_status.setObjectName("stage-status")
        self.stage_status.setWordWrap(True)
        left_layout.addWidget(self.stage_status)
        self.inputs_help.setObjectName("hint-label")
        self.export_help.setObjectName("hint-label")
        self.workflow_hint.setObjectName("hint-label")

        self.progress_group = QGroupBox(self.t("main.progress"))
        progress_layout = QVBoxLayout(self.progress_group)
        self.progress_bar = QProgressBar()
        self.progress_label = QLabel(self.t("common.ready"))
        self.progress_label.setWordWrap(True)
        self.metrics_label = QLabel("")
        self.metrics_label.setWordWrap(True)
        self.queue_bar = QProgressBar()
        self.queue_bar.setObjectName("queue-bar")
        self.queue_label = QLabel(self.t("main.queue", current=0, total=0))
        self.queue_eta = QLabel("")
        queue_row = QHBoxLayout()
        queue_row.addWidget(self.queue_label)
        queue_row.addStretch(1)
        queue_row.addWidget(self.queue_eta)
        progress_layout.addWidget(self.progress_label)
        progress_layout.addWidget(self.progress_bar)
        progress_layout.addWidget(self.metrics_label)
        progress_layout.addLayout(queue_row)
        progress_layout.addWidget(self.queue_bar)
        self.pause_button = QPushButton(self.t("main.pause"))
        self.pause_button.setEnabled(False)
        self.pause_button.setToolTip(self.t("main.pause_help"))
        pause_row = QHBoxLayout()
        pause_row.addStretch(1)
        pause_row.addWidget(self.pause_button)
        progress_layout.addLayout(pause_row)
        after_row = QHBoxLayout()
        self.after_finish_label = QLabel(self.t("main.after_finish"))
        self.after_finish = QComboBox()
        for key in AFTER_FINISH_OPTIONS:
            self.after_finish.addItem(self.t(f"main.after_{key}"), key)
        self.after_finish.setCurrentIndex(max(0, self.after_finish.findData(load_after_finish())))
        self.after_finish.setToolTip(self.t("main.after_finish_help"))
        self.after_finish.currentIndexChanged.connect(
            lambda _index: save_after_finish(str(self.after_finish.currentData()))
        )
        after_row.addWidget(self.after_finish_label)
        after_row.addWidget(self.after_finish, 1)
        progress_layout.addLayout(after_row)
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left_scroll.setWidget(left)
        left_outer = QWidget()
        left_outer_layout = QVBoxLayout(left_outer)
        left_outer_layout.setContentsMargins(0, 0, 0, 0)
        left_outer_layout.setSpacing(10)
        left_outer_layout.addWidget(left_scroll, 1)
        left_outer_layout.addLayout(action_row)
        body.addWidget(left_outer, 3)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        right_layout.addWidget(self.progress_group)
        self.result_group = QGroupBox(self.t("main.result"))
        result_layout = QVBoxLayout(self.result_group)
        self.result = QTextEdit()
        self.result.setReadOnly(True)
        self.result.setLineWrapMode(QTextEdit.WidgetWidth)
        self.result.setPlaceholderText(self.t("main.result_placeholder"))
        self.result.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        result_layout.addWidget(self.result, 1)
        result_buttons = QHBoxLayout()
        self.copy_button = QPushButton(self.t("common.copy"))
        self.open_file_button = QPushButton(self.t("main.open_file"))
        self.open_folder_button = QPushButton(self.t("main.open_folder"))
        for button in (self.copy_button, self.open_file_button, self.open_folder_button):
            result_buttons.addWidget(button)
        result_buttons.addStretch(1)
        result_layout.addLayout(result_buttons)
        right_layout.addWidget(self.result_group, 1)
        # Progress and result carry no critical controls, so they get at most ~40% width.
        right.setMaximumWidth(820)
        body.addWidget(right, 2)
        self.set_workflow_step(0)

        self.files_button.clicked.connect(self.choose_files)
        self.folder_button.clicked.connect(self.choose_folder)
        self.ready_add_button.clicked.connect(self.choose_ready_files)
        self.session_choose_button.clicked.connect(self.choose_session)
        self.session_resume_button.clicked.connect(self.resume_session)
        self.session_ready_button.clicked.connect(self.load_session_as_ready)
        self.ready_remove_button.clicked.connect(self.remove_ready_selected)
        self.ready_clear_button.clicked.connect(self.clear_ready)
        self.remove_button.clicked.connect(self.remove_selected)
        self.clear_button.clicked.connect(lambda: self.set_files([]))
        self.output_button.clicked.connect(self.choose_output)
        self.batch.toggled.connect(lambda checked: self.filename.setEnabled(not checked))
        self.metadata_type.currentIndexChanged.connect(self.update_metadata_kind)
        self.format.currentIndexChanged.connect(self.update_export_help)
        self.metadata_button.clicked.connect(self.edit_metadata)
        self.run_all_button.clicked.connect(self.run_all)
        self.edit_button.clicked.connect(self.run_edit)
        self.reexport_button.clicked.connect(self.reexport)
        self.run_button.clicked.connect(self.run_ocr)
        self.pause_button.clicked.connect(self.toggle_pause)
        self.settings_button.clicked.connect(self.open_settings)
        self.copy_button.clicked.connect(self.copy_result)
        self.open_file_button.clicked.connect(self.open_last_file)
        self.open_folder_button.clicked.connect(self.open_output_folder)
        default_output = QStandardPaths.writableLocation(QStandardPaths.DownloadLocation)
        remembered = load_output_dir()
        if remembered and Path(remembered).expanduser().is_dir():
            default_output = remembered
        self.output_dir.setText(default_output or str(Path.home()))
        QTimer.singleShot(0, self._offer_recovery_on_start)

    def _offer_recovery_on_start(self) -> None:
        """Skip the startup prompt in tests and headless sessions."""

        if os.environ.get("SKANLLM_NO_RECOVERY"):
            return
        if QApplication.platformName() == "offscreen":
            return
        if self.offer_workflow_recovery():
            return
        self.offer_session_recovery()

    def offer_workflow_recovery(self) -> bool:
        output = Path(self.output_dir.text()).expanduser()
        if not output.is_dir():
            return False
        manifest = workflow.read_manifest(output)
        if manifest is None or self.is_working():
            return False
        reply = QMessageBox.question(
            self,
            self.t("main.workflow_resume_title"),
            self.t(
                "main.workflow_resume_question",
                stage=manifest.get("stage", "?"),
                files=len(manifest.get("documents", [])),
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.run_all(resume=True)
        else:
            workflow.clear(output)
        return True

    def offer_session_recovery(self) -> None:
        """Offer raw OCR pages left in the output folder by a crashed run."""

        from skanllm_core.session import OcrSession

        session = OcrSession.find(Path(self.output_dir.text()).expanduser())
        if session is None or self.is_working():
            return
        summary = session.summary()
        question = self.t(
            "main.recover_question",
            files=summary["files"],
            pages=summary["pages"],
            log=session.log_path(),
        )
        choice = self._ask_recovery(question)
        if choice == "resume":
            self.input_tabs.setCurrentIndex(0)
            if session.source:
                self.filename.setText(safe_stem(Path(session.source).stem))
            self.run_ocr(resume=True)
        elif choice == "restore":
            paths = session.html_paths()
            if not paths:
                return
            self.input_tabs.setCurrentIndex(1)
            self.set_ready_files(paths)
            if session.source:
                stem = safe_stem(Path(session.source).stem)
                if not self.filename.text().strip():
                    self.filename.setText(stem)
            session.archive()
        elif choice == "discard":
            session.stop()

    def _ask_recovery(self, question: str) -> str:
        box = QMessageBox(self)
        box.setWindowTitle(self.t("main.recover_title"))
        box.setText(question)
        resume_button = box.addButton(self.t("main.recover_resume"), QMessageBox.AcceptRole)
        restore_button = box.addButton(self.t("main.recover_restore"), QMessageBox.ActionRole)
        discard_button = box.addButton(self.t("main.recover_discard"), QMessageBox.DestructiveRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is resume_button:
            return "resume"
        if clicked is restore_button:
            return "restore"
        if clicked is discard_button:
            return "discard"
        return ""

    def retranslate_ui(self) -> None:
        self.t = Translator(self.settings.language)
        self.settings_button.setText(self.t("common.settings"))
        self.inputs_group.setTitle(self.t("main.inputs"))
        self.files_button.setText(self.t("main.choose_files"))
        self.files_button.setToolTip(self.t("main.choose_files_help"))
        self.folder_button.setText(self.t("main.choose_folder"))
        self.remove_button.setText(self.t("main.remove"))
        self.clear_button.setText(self.t("main.clear"))
        self.ready_add_button.setText(self.t("main.ready_add"))
        self.session_hint.setText(self.t("main.session_hint"))
        self.session_choose_button.setText(self.t("main.session_choose"))
        self.session_resume_button.setText(self.t("main.session_resume"))
        self.session_ready_button.setText(self.t("main.session_ready"))
        self.inputs_help.setText(self.t("main.inputs_help"))
        self.file_list.set_hint_text(self.t("main.drop_empty"))
        self.ready_list.set_hint_text(self.t("main.ready_empty"))
        for index, key in enumerate(("main.step_ocr", "main.step_edit", "main.step_export")):
            self.workflow_steps[index].setText(self.t(key))
        self.input_tabs.setTabText(0, self.t("main.tab_ocr"))
        self.input_tabs.setTabText(1, self.t("main.tab_ready"))
        self.input_tabs.setTabText(2, self.t("main.tab_session"))
        self.export_group.setTitle(self.t("main.export"))
        self.batch.setText(self.t("main.batch"))
        self.metadata_button.setText(self.t("main.metadata_edit"))
        self.output_button.setText(self.t("common.change"))
        self.format_label.setText(self.t("main.format"))
        html_index = self.format.findData("html")
        if html_index >= 0:
            self.format.setItemText(html_index, self.t("main.format_html"))
        pdf_index = self.format.findData("pdf")
        if pdf_index >= 0:
            self.format.setItemText(pdf_index, self.t("main.format_pdf"))
        self.mode_label.setText(self.t("main.mode"))
        self.name_label.setText(self.t("main.name"))
        self.metadata_label.setText(self.t("main.metadata"))
        self.output_label.setText(self.t("main.output_folder"))
        self.update_export_help()
        self.run_all_button.setText(self.t("main.run_all"))
        self.run_all_button.setToolTip(self.t("main.run_all_help"))
        self.run_button.setToolTip(self.t("main.run_help"))
        self.settings_button.setToolTip(self.t("common.settings_help"))
        self.workflow_hint.setText(self.t("main.workflow_hint"))
        self.edit_button.setText(self.t("main.run_edit"))
        self.reexport_button.setText(self.t("main.export_action"))
        self.run_button.setText(self.t("main.run"))
        self.pause_button.setText(self.t("main.resume") if self.paused else self.t("main.pause"))
        self.pause_button.setToolTip(self.t("main.pause_help"))
        self.progress_group.setTitle(self.t("main.progress"))
        self.progress_label.setText(self.t("common.ready"))
        self.queue_label.setText(self.t("main.queue", current=self.queue_done, total=self.queue_total))
        self.metadata_summary.setText(self.t("metadata.none"))
        self.result_group.setTitle(self.t("main.result"))
        self.result.setPlaceholderText(self.t("main.result_placeholder"))
        self.copy_button.setText(self.t("common.copy"))
        self.open_file_button.setText(self.t("main.open_file"))
        self.open_folder_button.setText(self.t("main.open_folder"))
        kind = self.metadata_type.currentData()
        for index, (key, label_key) in enumerate(METADATA_TYPES):
            self.metadata_type.setItemText(index, self.t(label_key))
            if key == kind:
                self.metadata_type.setCurrentIndex(index)
        self.refresh_metadata_summary()
        self.update_status()

    def run_first_time_setup(self) -> bool:
        if os.environ.get("SKANLLM_NO_SETUP"):
            return False
        dialog = FirstRunDialog(self.settings, self.t, self)
        accepted = bool(dialog.exec())
        if accepted:
            self.apply_settings(dialog.values())
            self.set_stage_status(self.t("main.setup_complete"), "ok")
        mark_setup_done()
        return accepted

    def apply_settings(self, settings: Settings, save: bool = True) -> None:
        language_changed = settings.language != self.settings.language
        self.settings = settings
        if save:
            save_settings(settings)
        self.update_run_label()
        if hasattr(self, "edit_button"):
            self.update_stage_controls()
        if language_changed:
            self.retranslate_ui()
        else:
            self.update_status()

    def update_run_label(self) -> None:
        self.run_button.setText(
            self.t("main.load_ready") if self.ready_files else self.t("main.run")
        )
        self.run_all_button.setEnabled(bool(self.files or self.ready_files) and not self.is_working())

    def update_status(self) -> None:
        self.status_label.setText(model_label(self.settings))
        self.status_label.setToolTip(settings_summary(self.settings))

    def set_stage_status(self, text: str, tone: str = "") -> None:
        self.stage_status.setText(text)
        if self.stage_status.property("tone") == tone:
            return
        self.stage_status.setProperty("tone", tone)
        self.stage_status.style().unpolish(self.stage_status)
        self.stage_status.style().polish(self.stage_status)

    def set_workflow_step(self, active: int, done: set[int] | tuple[int, ...] = ()) -> None:
        for index, step in enumerate(self.workflow_steps):
            if index in done or (active >= 0 and index < active):
                state = "done"
            elif index == active:
                state = "active"
            else:
                state = "idle"
            if step.property("state") == state:
                continue
            step.setProperty("state", state)
            step.style().unpolish(step)
            step.style().polish(step)

    def _set_drop_active(self, active: bool) -> None:
        if self.inputs_group.property("dropActive") is active:
            return
        self.inputs_group.setProperty("dropActive", active)
        self.inputs_group.style().unpolish(self.inputs_group)
        self.inputs_group.style().polish(self.inputs_group)

    def set_files(self, paths: list[Path]) -> None:
        self.files, self.base_dir = collect_files(paths)
        self.file_list.clear()
        for path in self.files:
            name = path.relative_to(self.base_dir).as_posix() if self.base_dir else path.name
            self.file_list.addItem(name)
        self.update_auto_title()
        first_input = next((path for path in paths if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES), None)
        folder = next((path for path in paths if path.is_dir()), None)
        auto_source = first_input or (self.files[0] if self.files else None)
        if folder is not None:
            auto_filename = safe_stem(folder.name)
        else:
            auto_filename = safe_stem(auto_source.stem) if auto_source is not None else ""
        current = self.filename.text().strip()
        if not current or current == self.auto_filename:
            self.filename.setText(auto_filename)
            self.auto_filename = auto_filename or None
        self.run_button.setEnabled(bool(self.files) and not (self.ocr_worker and self.ocr_worker.isRunning()))
        self.set_workflow_step(0)
        self.update_run_label()

    def is_working(self) -> bool:
        return bool(
            (self.ocr_worker and self.ocr_worker.isRunning())
            or (self.full_worker and self.full_worker.isRunning())
            or (self.task_worker and self.task_worker.isRunning())
            or (self.edit_worker and self.edit_worker.isRunning())
        )

    def set_work_controls(self, enabled: bool) -> None:
        for widget in (
            self.files_button,
            self.folder_button,
            self.remove_button,
            self.clear_button,
            self.file_list,
            self.ready_list,
            self.ready_add_button,
            self.ready_remove_button,
            self.ready_clear_button,
            self.input_tabs,
            self.metadata_type,
            self.metadata_button,
            self.settings_button,
            self.run_all_button,
        ):
            widget.setEnabled(enabled)

    def choose_files(self) -> None:
        if self.is_working():
            return
        paths = pick_files(self, str(Path.home()), self.t)
        if paths:
            self.set_files([Path(path) for path in paths])

    def choose_folder(self) -> None:
        if self.is_working():
            return
        paths = pick_directory(self, str(Path.home()), self.t("dialogs.choose_folder"))
        if paths:
            self.set_files([Path(path) for path in paths])

    def choose_session(self) -> None:
        from skanllm_core.session import ARCHIVE_DIR, MANIFEST, SESSION_DIR, OcrSession

        paths = pick_directory(self, str(Path.home()), self.t("dialogs.choose_session"))
        if not paths:
            return
        target = Path(paths[0])
        session = OcrSession.open(target)
        if session is None:
            base = target if target.is_dir() else target.parent
            candidates = (
                sorted((path for path in base.glob("*") if (path / MANIFEST).is_file()), reverse=True)
                if base.name == ARCHIVE_DIR
                else OcrSession.archives(base)
            )
            for candidate in candidates:
                session = OcrSession.open_archive(candidate)
                if session is not None:
                    break
        if session is None:
            QMessageBox.warning(
                self,
                self.t("main.session_none_title"),
                self.t("main.session_none_detail"),
            )
            return
        self.session = session
        summary = session.summary()
        archive = session.root.parent.name == ARCHIVE_DIR or session.root.name.startswith(SESSION_DIR + "-")
        output_root = session.root.parent.parent if session.root.parent.name == ARCHIVE_DIR else session.root.parent
        if archive:
            self.session_status.setText(
                self.t(
                    "main.session_archive_summary",
                    date=session.root.name,
                    files=summary["files"],
                    pages=summary["pages"],
                    complete=summary["complete"],
                    log=session.log_path(),
                )
            )
        else:
            self.session_status.setText(
                self.t(
                    "main.session_summary",
                    files=summary["files"],
                    pages=summary["pages"],
                    complete=summary["complete"],
                    log=session.log_path(),
                )
            )
        self.session_resume_button.setEnabled(not archive)
        self.session_ready_button.setEnabled(bool(session.html_paths()))
        self.output_dir.setText(str(output_root))
        save_output_dir(str(output_root))

    def resume_session(self) -> None:
        if self.session is None:
            return
        self.output_dir.setText(str(self.session.output_dir))
        save_output_dir(str(self.session.output_dir))
        self.run_ocr(resume=True)

    def load_session_as_ready(self) -> None:
        if self.session is None:
            return
        paths = self.session.html_paths()
        if not paths:
            return
        self.input_tabs.setCurrentIndex(1)
        self.set_ready_files(paths)
        archived = self.session.archive()
        self.session = None
        self.session_status.setText(
            self.t("main.session_archived", folder=archived) if archived else self.t("main.session_none")
        )
        self.session_resume_button.setEnabled(False)
        self.session_ready_button.setEnabled(False)

    def choose_output(self) -> None:
        if self.is_working():
            return
        paths = pick_directory(self, self.output_dir.text(), self.t("dialogs.output_folder"))
        if paths:
            self.output_dir.setText(paths[0])
            save_output_dir(paths[0])

    def remove_selected(self) -> None:
        if self.is_working():
            return
        selected = {item.text() for item in self.file_list.selectedItems()}
        remaining = []
        for path in self.files:
            name = path.relative_to(self.base_dir).as_posix() if self.base_dir else path.name
            if name not in selected:
                remaining.append(path)
        self.set_files(remaining)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls() and not self.is_working():
            self._set_drop_active(True)
            event.acceptProposedAction()

    def dragLeaveEvent(self, event) -> None:
        self._set_drop_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self._set_drop_active(False)
        if self.is_working():
            QMessageBox.warning(self, self.t("messages.server_busy"), self.t("messages.server_busy_detail"))
            event.ignore()
            return
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.set_files(paths)
            event.acceptProposedAction()

    def open_settings(self) -> None:
        if self.is_working():
            QMessageBox.warning(self, self.t("messages.server_busy"), self.t("messages.server_busy_detail"))
            return
        SettingsDialog(self.settings, self.t, self).exec()

    def update_export_help(self) -> None:
        key = "main.export_pdf_help" if self.format.currentData() == "pdf" else "main.export_help"
        self.export_help.setText(self.t(key))

    def update_metadata_kind(self) -> None:
        kind = self.metadata_type.currentData()
        self.metadata = DocumentMetadata(
            kind=kind,
            title=self.metadata.title,
            author=self.metadata.author,
            publisher=self.metadata.publisher,
            year=self.metadata.year,
            identifier=self.metadata.identifier,
            language=self.metadata.language,
        )
        self.refresh_metadata_summary()

    def _with_metadata_title(self, title: str) -> DocumentMetadata:
        return DocumentMetadata(
            kind=self.metadata.kind,
            title=title,
            author=self.metadata.author,
            publisher=self.metadata.publisher,
            year=self.metadata.year,
            identifier=self.metadata.identifier,
            language=self.metadata.language,
        )

    def update_auto_title(self) -> None:
        single = self.ready_files if self.ready_files else self.files
        auto_title = single[0].stem if len(single) == 1 else None
        if auto_title and (not self.metadata.title or self.metadata.title == self.auto_title):
            self.metadata = self._with_metadata_title(auto_title)
            self.auto_title = auto_title
        elif self.auto_title and self.metadata.title == self.auto_title:
            self.metadata = self._with_metadata_title("")
            self.auto_title = None
        self.refresh_metadata_summary()

    def edit_metadata(self) -> None:
        default_title = self.files[0].stem if len(self.files) == 1 else ""
        dialog = MetadataDialog(self.metadata, self.t, self, default_title)
        if dialog.exec():
            self.metadata = dialog.metadata()
            self.auto_title = self.metadata.title if self.metadata.title == self.auto_title else None
            self.metadata_type.setCurrentIndex(max(0, self.metadata_type.findData(self.metadata.kind)))
            self.refresh_metadata_summary()

    def refresh_metadata_summary(self) -> None:
        type_label = metadata_type_label(self.t, self.metadata.kind)
        details = " · ".join(
            value
            for value in (
                self.metadata.title,
                self.metadata.author,
                self.metadata.publisher,
                self.metadata.year,
            )
            if value
        )
        self.metadata_summary.setText(details or type_label)

    def closeEvent(self, event) -> None:
        if (
            (self.ocr_worker and self.ocr_worker.isRunning())
            or (self.full_worker and self.full_worker.isRunning())
            or (self.task_worker and self.task_worker.isRunning())
            or (self.edit_worker and self.edit_worker.isRunning())
        ):
            reply = QMessageBox.question(
                self,
                self.t("messages.close_working"),
                self.t("messages.close_working_detail"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.closing = True
            if self.ocr_worker and self.ocr_worker.isRunning():
                self.ocr_worker.cancel()
                if not self.ocr_worker.wait(8000):
                    self.ocr_worker.terminate()
                    self.ocr_worker.wait(2000)
            if self.full_worker and self.full_worker.isRunning():
                self.full_worker.cancel()
                if not self.full_worker.wait(8000):
                    self.full_worker.terminate()
                    self.full_worker.wait(2000)
            if self.edit_worker and self.edit_worker.isRunning():
                self.edit_worker.terminate()
                self.edit_worker.wait(2000)
            if self.task_worker and self.task_worker.isRunning():
                self.task_worker.terminate()
                self.task_worker.wait(2000)
            event.accept()
            return
        if self.last_export_documents and not self.output_paths:
            reply = QMessageBox.question(
                self,
                self.t("messages.unsaved_result"),
                self.t("messages.unsaved_result_detail"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        event.accept()

    def run_task(self, function: Callable, button: QPushButton | None = None, on_result: Callable | None = None) -> None:
        if self.task_worker and self.task_worker.isRunning():
            return
        if button:
            button.setEnabled(False)
        self.reexport_button.setEnabled(False)
        self.run_all_button.setEnabled(False)
        self.task_worker = TaskWorker(function)
        self.task_worker.result.connect(on_result or (lambda _result: None))
        self.task_worker.failed.connect(self.task_failed)
        self.task_worker.finished.connect(lambda: self.task_finished(button))
        self.task_worker.start()

    def task_finished(self, button: QPushButton | None) -> None:
        if button:
            button.setEnabled(True)
        ocr_running = bool(self.ocr_worker and self.ocr_worker.isRunning())
        self.set_export_controls(not ocr_running)
        self.reexport_button.setEnabled(not ocr_running and bool(self.last_export_documents))
        self.update_run_label()

    def set_export_controls(self, enabled: bool) -> None:
        self.format.setEnabled(enabled)
        self.batch.setEnabled(enabled)
        self.filename.setEnabled(enabled and not self.batch.isChecked())
        self.output_button.setEnabled(enabled)

    def task_failed(self, message: str) -> None:
        self.stage_success = False
        if self.closing:
            return
        self.progress_label.setText(self.t("messages.error"))
        QMessageBox.critical(self, self.t("messages.error"), message)

    def run_all(self, resume: bool = False) -> None:
        if self.is_working():
            return
        if not resume and not (self.files or self.ready_files):
            return
        output = Path(self.output_dir.text()).expanduser()
        if not output.is_dir():
            QMessageBox.warning(self, self.t("messages.no_output_folder"), self.t("messages.no_output_folder_detail"))
            return
        if not resume and workflow.exists(output):
            manifest = workflow.read_manifest(output) or {}
            reply = QMessageBox.question(
                self,
                self.t("main.workflow_resume_title"),
                self.t(
                    "main.workflow_resume_question",
                    stage=manifest.get("stage", "?"),
                    files=len(manifest.get("documents", [])),
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if reply == QMessageBox.StandardButton.Yes:
                resume = True
            else:
                workflow.clear(output)
        self.output_paths = []
        self.last_markdown = ""
        self.last_export_documents = []
        self.raw_documents = []
        self.edited = False
        self.paused = False
        self.paused_mode = "full"
        self.pause_requested = False
        self.last_names = []
        self.result.clear()
        self.queue_done = 0
        self.queue_total = max(1, len(self.ready_files) if self.ready_files else len(self.files))
        self.queue_bar.setRange(0, self.queue_total)
        self.queue_bar.setValue(0)
        self.queue_label.setText(self.t("main.queue", current=0, total=self.queue_total))
        self.queue_eta.setText("")
        self.progress_bar.setRange(0, 0)
        self.progress_label.setText(self.t("progress.workflow_start"))
        self.metrics_label.clear()
        self.set_work_controls(False)
        self.set_export_controls(False)
        self.run_button.setEnabled(False)
        self.run_all_button.setEnabled(False)
        self.edit_button.setEnabled(False)
        self.reexport_button.setEnabled(False)
        self.pause_button.setText(self.t("main.pause"))
        self.pause_button.setEnabled(True)
        self.stage_success = False
        self.set_workflow_step(0)
        self.set_stage_status(self.t("main.stage_full"), "working")
        filename = self.filename.text().strip() or self.t("main.untitled")
        self.full_worker = FullWorker(
            list(self.files),
            list(self.ready_files),
            self.base_dir,
            output,
            self.settings,
            self.format.currentData(),
            filename,
            self.batch.isChecked(),
            self.metadata,
            resume=resume,
        )
        self.full_worker.progress.connect(self.on_progress)
        self.full_worker.result.connect(self.on_full_result)
        self.full_worker.failed.connect(self.on_full_failed)
        self.full_worker.paused.connect(self.on_full_paused)
        self.full_worker.finished.connect(self.full_finished)
        self.full_worker.start()

    def on_full_result(self, payload: dict) -> None:
        self.stage_success = bool(payload.get("ok"))
        self.edited = True
        self.last_export_documents = list(self.full_worker.documents) if self.full_worker else []
        self.output_paths = [Path(path) for path in payload.get("paths", [])]
        self.last_names = [safe_stem(document.name) for document in self.last_export_documents]
        if self.last_export_documents:
            self.last_markdown = combine_markdown(
                document_markdown(document) for document in self.last_export_documents
            )
            self.result.setPlainText(self.last_markdown[:200000])
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.queue_bar.setRange(0, max(1, self.queue_bar.maximum()))
        self.queue_bar.setValue(self.queue_bar.maximum())
        self.queue_label.setText(
            self.t("main.edit_queue", current=self.queue_bar.value(), total=self.queue_bar.maximum())
        )
        self.queue_eta.setText("")
        self.progress_label.setText(self.t("messages.stage_full_done"))
        self.set_stage_status(
            self.t("messages.stage_exported", count=len(self.output_paths), paths=", ".join(str(path) for path in self.output_paths[:3]))
            if self.output_paths
            else self.t("messages.stage_full_done"),
            "error" if payload.get("errors") else "ok",
        )
        self.set_workflow_step(2 if payload.get("errors") else -1, {0, 1})
        if payload.get("errors"):
            QMessageBox.warning(self, self.t("messages.partial_result"), "\n".join(payload["errors"]))
        self.update_stage_controls()

    def on_full_paused(self, payload: dict) -> None:
        self.paused = True
        self.paused_mode = "full"
        self.pause_requested = False
        self.pause_button.setText(self.t("main.resume"))
        self.pause_button.setEnabled(True)
        stage = str(payload.get("stage", ""))
        stage_label = {
            "ocr": self.t("main.stage_ocr"),
            "edit": self.t("main.run_edit"),
            "export": self.t("main.export_action"),
        }.get(stage, stage)
        self.progress_label.setText(self.t("messages.paused_full", stage=stage_label))
        self.set_stage_status(self.t("messages.paused_full", stage=stage_label), "working")
        self.set_workflow_step({"ocr": 0, "edit": 1, "export": 2}.get(stage, 0))

    def on_full_failed(self, message: str) -> None:
        self.stage_success = False
        if self.closing:
            return
        self.progress_label.setText(self.t("messages.error"))
        QMessageBox.critical(self, self.t("messages.full_failed"), message)

    def full_finished(self) -> None:
        self.full_worker = None
        self.set_work_controls(True)
        self.settings_button.setEnabled(True)
        self.set_export_controls(True)
        self.run_button.setEnabled(bool(self.files or self.ready_files))
        self.update_run_label()
        self.update_stage_controls()
        if not self.paused:
            self.pause_button.setText(self.t("main.pause"))
            self.pause_button.setEnabled(False)
        if self.stage_success and not self.paused:
            self.notify(self.t("notifications.export_title"), self.t("notifications.export_body", count=len(self.output_paths)))
            self._maybe_after_finish()

    def run_ocr(self, resume: bool = False) -> None:
        if (
            (not resume and not (self.files or self.ready_files))
            or (self.ocr_worker and self.ocr_worker.isRunning())
            or (self.task_worker and self.task_worker.isRunning())
        ):
            return
        output = Path(self.output_dir.text()).expanduser()
        if not output.is_dir():
            QMessageBox.warning(self, self.t("messages.no_output_folder"), self.t("messages.no_output_folder_detail"))
            return
        if self.last_export_documents and not self.output_paths:
            reply = QMessageBox.question(
                self,
                self.t("messages.replace_result"),
                self.t("messages.replace_result_detail"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        if not self.batch.isChecked() and len(self.files) > AUTO_BATCH_FILES:
            self.batch.setChecked(True)
        self.output_paths = []
        self.last_markdown = ""
        self.last_export_documents = []
        self.raw_documents = []
        self.edited = False
        self.paused = False
        self.paused_mode = "ocr"
        self.pause_requested = False
        self.last_names = []
        self.result.clear()
        total_items = len(self.ready_files) if self.ready_files else len(self.files)
        self.queue_done = 0
        self.queue_total = total_items
        self.queue_bar.setRange(0, total_items)
        self.queue_bar.setValue(0)
        self.queue_label.setText(self.t("main.queue", current=0, total=total_items))
        self.queue_eta.setText("")
        self.progress_bar.setRange(0, 0)
        self.progress_label.setText(self.t("progress.prepare"))
        self.metrics_label.clear()
        self.run_button.setEnabled(False)
        self.settings_button.setEnabled(False)
        self.set_work_controls(False)
        self.set_export_controls(False)
        self.reexport_button.setEnabled(False)
        filename = self.filename.text().strip() or self.t("main.untitled")
        self.pause_button.setText(self.t("main.pause"))
        self.pause_button.setEnabled(not self.ready_files)
        self.edit_button.setEnabled(False)
        self.reexport_button.setEnabled(False)
        self.set_workflow_step(0)
        self.set_stage_status(
            self.t("main.stage_importing") if self.ready_files else self.t("main.stage_ocr"),
            "working",
        )
        if self.ready_files:
            self.ocr_worker = ReadyWorker(
                list(self.ready_files),
                output,
                self.settings,
                self.format.currentData(),
                filename,
                self.metadata,
            )
        else:
            self.ocr_worker = OcrWorker(
                self.files,
                self.base_dir,
                output,
                self.settings,
                self.format.currentData(),
                filename,
                self.batch.isChecked(),
                self.metadata,
                resume=resume,
            )
        self.ocr_worker.progress.connect(self.on_progress)
        self.ocr_worker.result.connect(self.on_ocr_result)
        self.ocr_worker.failed.connect(self.on_ocr_failed)
        self.ocr_worker.finished.connect(self.ocr_finished)
        self.ocr_worker.start()

    def set_ready_files(self, paths: list[Path]) -> None:
        known = {str(path.resolve()) for path in self.ready_files}
        for path in paths:
            if path.suffix.lower() not in {".html", ".htm", ".dclg"} or not path.is_file():
                continue
            if str(path.resolve()) in known:
                continue
            self.ready_files.append(path)
            known.add(str(path.resolve()))
        self.refresh_ready_list()
        if len(self.ready_files) == 1:
            self.apply_ready_metadata(self.ready_files[0])
        self.run_button.setEnabled(bool(self.files or self.ready_files) and not self.is_working())
        if self.ready_files:
            self.set_workflow_step(1, {0})

    def refresh_ready_list(self) -> None:
        self.ready_list.clear()
        for path in self.ready_files:
            self.ready_list.addItem(path.name)
        self.update_run_label()

    def choose_ready_files(self) -> None:
        if self.is_working():
            return
        paths = pick_ready_files(self, str(Path.home()), self.t)
        if paths:
            self.set_ready_files([Path(path) for path in paths])

    def remove_ready_selected(self) -> None:
        if self.is_working():
            return
        selected = {item.text() for item in self.ready_list.selectedItems()}
        self.ready_files = [path for path in self.ready_files if path.name not in selected]
        self.refresh_ready_list()
        self.run_button.setEnabled(bool(self.files or self.ready_files))

    def clear_ready(self) -> None:
        if self.is_working():
            return
        self.ready_files = []
        self.refresh_ready_list()
        self.run_button.setEnabled(bool(self.files))
        self.set_workflow_step(0)

    def apply_ready_metadata(self, path: Path) -> None:
        """Fill filename, document type and metadata from a single ready artifact."""

        from skanllm_core.export import import_html_document
        from skanllm_core.doclang import doclang_to_export

        try:
            if path.suffix.lower() == ".dclg":
                metadata = doclang_to_export(path.read_text(encoding="utf-8"), path.name).metadata
            else:
                metadata = import_html_document(path.name, path.read_bytes()).metadata
        except Exception:
            return
        if metadata is None:
            return
        self.metadata = metadata
        self.auto_title = metadata.title or None
        self.metadata_type.setCurrentIndex(max(0, self.metadata_type.findData(metadata.kind)))
        filename = safe_stem(metadata.title or path.stem)
        current = self.filename.text().strip()
        if not current or current == self.auto_filename:
            self.filename.setText(filename)
            self.auto_filename = filename
        self.refresh_metadata_summary()

    def on_import_failed(self, message: str) -> None:
        self.progress_label.setText(self.t("messages.error"))
        QMessageBox.critical(self, self.t("messages.import_failed"), message)

    def reexport(self) -> None:
        if self.task_worker and self.task_worker.isRunning():
            return
        self.set_export_controls(False)
        self.progress_bar.setRange(0, 0)
        self.progress_label.setText(self.t("messages.export_progress"))
        self.run_task(self.export_again, self.reexport_button, self.export_finished)

    def export_again(self) -> list[Path]:
        if not self.last_export_documents:
            raise ValueError(self.t("messages.no_result"))
        output = Path(self.output_dir.text()).expanduser()
        if not output.is_dir():
            raise ValueError(self.t("messages.no_output_folder_detail"))
        output_format = self.format.currentData()
        options = {
            "chunk_pages": self.settings.pandoc_chunk_pages,
            "webp_images": self.settings.webp_images,
            "include_images": self.settings.grounding,
            "toc": self.settings.fixes.toc,
            "keep_ocr_formats": self.settings.export_ocr_formats,
        }
        if not self.batch.isChecked():
            stem = safe_stem(self.filename.text().strip() or self.t("main.untitled"))
            return [
                export_bundle(
                    self.last_export_documents,
                    output,
                    output_format,
                    stem,
                    metadata=self.metadata,
                    **options,
                )
            ]

        paths = []
        used = set()
        for index, document in enumerate(self.last_export_documents):
            base = self.last_names[index] if index < len(self.last_names) else safe_stem(document.name)
            stem = base
            serial = 2
            while stem.casefold() in used:
                stem = f"{base}-{serial}"
                serial += 1
            used.add(stem.casefold())
            paths.append(
                export_bundle(
                    [document],
                    output,
                    output_format,
                    stem,
                    metadata=self.metadata,
                    **options,
                )
            )
        return paths

    def export_finished(self, paths: list[Path]) -> None:
        self.stage_success = True
        self.output_paths = paths
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.progress_label.setText(self.t("common.ready"))
        self.metrics_label.setText(self.t("messages.export_saved", count=len(paths)))
        self.set_stage_status(
            self.t("messages.stage_exported", count=len(paths), paths=", ".join(str(path) for path in paths[:3])),
            "ok",
        )
        self.set_workflow_step(-1, {0, 1, 2})
        self.notify(self.t("notifications.export_title"), self.t("notifications.export_body", count=len(paths)))
        self.update_stage_controls()
        self._maybe_after_finish()

    def update_queue_eta(self, seconds) -> None:
        if seconds is None or float(seconds) <= 0:
            self.queue_eta.setText("")
            return
        self.queue_eta.setText(self.t("main.queue_eta", time=format_eta(seconds)))

    def on_progress(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "start":
            self.progress_bar.setRange(0, event.get("total", 1))
            self.progress_bar.setValue(0)
            total = int(event.get("total", 0) or 0)
            if total > 0:
                self.queue_total = total
                self.queue_done = 0
                self.queue_bar.setRange(0, total)
                self.queue_bar.setValue(0)
                self.queue_label.setText(self.t("main.queue", current=0, total=total))
            total_pages = int(event.get("total_pages", 0) or 0)
            self.queue_label.setToolTip(
                self.t("main.queue_pages", pages=total_pages) if total_pages > 0 else ""
            )
            self.progress_label.setText(self.t("progress.preparing"))
        elif kind == "file-loading":
            self.progress_label.setText(
                self.t("messages.loading_pages", name=event.get("name", self.t("status.processing")))
            )
        elif kind == "file-repair":
            self.progress_label.setText(
                self.t(
                    "messages.repairing_pages",
                    name=event.get("name", self.t("status.processing")),
                    current=event.get("current", 0),
                    total=event.get("total", 0),
                )
            )
        elif kind in {"file-start", "file-pages"}:
            self.progress_label.setText(event.get("name", self.t("status.processing")))
        elif kind in {"file-done", "file-error"}:
            self.queue_done += 1
            self.queue_bar.setValue(self.queue_done)
            total = self.queue_total or len(self.files)
            self.queue_label.setText(self.t("main.queue", current=self.queue_done, total=total))
            self.update_queue_eta(event.get("queue_eta_seconds"))
        elif kind == "page-progress":
            total = event.get("total_pages", 1)
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(event.get("processed_pages", 0))
            self.progress_label.setText(f"{event.get('name', '')}: {event.get('processed_pages', 0)}/{total}")
            value, unit = format_speed(event.get("pages_per_second", 0))
            speed = f"{value:.1f}"
            if self.t.language == "pl":
                speed = speed.replace(".", ",")
            unit_key = "browser.speed_unit_min" if unit == "min" else "browser.speed_unit"
            self.metrics_label.setText(
                self.t(
                    "browser.page_metrics",
                    speed=f"{speed} {self.t(unit_key)}",
                    eta=format_eta(event.get("eta_seconds", 0)),
                )
            )
            self.update_queue_eta(event.get("queue_eta_seconds"))
        elif kind == "pdf-progress":
            total = max(1, int(event.get("total", 1) or 1))
            current = max(0, int(event.get("current", 0) or 0))
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(current)
            self.progress_label.setText(
                self.t("progress.pdf_layer", name=event.get("name", ""), current=current, total=total)
            )
        elif kind in {"flow-stage", "output-stage"}:
            stage_key = event.get("stage_key")
            if stage_key:
                self.progress_label.setText(self.t(stage_key, model=event.get("model", "")))
            else:
                self.progress_label.setText(event.get("stage", self.t("status.finishing")))
        elif kind == "model-stage":
            self.progress_bar.setRange(0, 0)
            stage_key = event.get("stage_key")
            if stage_key:
                self.progress_label.setText(self.t(stage_key, model=event.get("model", "")))
            else:
                self.progress_label.setText(event.get("stage", self.t("status.model")))
        elif kind == "model-warning":
            self.metrics_label.setText(event.get("message", ""))
        elif kind == "flow-warning":
            self.metrics_label.setText(event.get("message", ""))
            self.progress_label.setText(event.get("message", ""))
        elif kind == "workflow-stage":
            stage_key = event.get("stage_key")
            self.progress_label.setText(self.t(stage_key) if stage_key else event.get("stage", ""))
        elif kind == "edit-start":
            total = max(1, int(event.get("documents", 0) or 0))
            pages = max(1, int(event.get("pages", 0) or 0))
            self.queue_bar.setRange(0, total)
            self.queue_bar.setValue(0)
            self.queue_label.setText(self.t("main.edit_queue", current=0, total=total))
            self.queue_eta.setText("")
            self.progress_bar.setRange(0, pages)
            self.progress_bar.setValue(0)
            self.progress_label.setText(self.t("progress.fix_flow"))
        elif kind == "edit-document":
            total = max(1, int(event.get("total", 0) or 0))
            index = max(0, int(event.get("index", 0) or 0))
            pages = max(1, int(event.get("pages", 0) or 0))
            name = event.get("name", "")
            self.queue_bar.setRange(0, total)
            self.queue_bar.setValue(index)
            self.queue_label.setText(
                self.t("main.edit_document", current=index + 1, total=total, name=name, pages=pages)
            )
            self.queue_eta.setText("")
            self.progress_bar.setRange(0, pages)
            self.progress_bar.setValue(0)
            self.progress_label.setText(name)
        elif kind == "flow-progress":
            self.progress_bar.setRange(0, max(1, event.get("total", 1)))
            self.progress_bar.setValue(event.get("current", 0))
            stage = event.get("stage", self.t("progress.fix_flow"))
            stage_keys = {
                "Porządkuję kolejność bloków": "progress.ordering",
                "Łączę fragmenty zdań": "progress.merging",
                "Redaguję nagłówki": "progress.headings",
                "Redaguję listy": "progress.lists",
                "Łączę zdania rozdzielone obrazem": "progress.image_breaks",
                "Przenoszę krótki tekst przed obraz": "progress.image_breaks",
            }
            self.progress_label.setText(self.t(stage_keys[stage]) if stage in stage_keys else stage)
        elif kind == "flow-done":
            self.progress_label.setText(
                self.t(
                    "main.fix_flow_summary",
                    repeated=event.get("repeated_removed", 0),
                    merged=event.get("blocks_merged", 0),
                )
            )

    def toggle_pause(self) -> None:
        if self.full_worker and self.full_worker.isRunning():
            self.pause_requested = True
            self.full_worker.pause()
            self.pause_button.setEnabled(False)
            self.progress_label.setText(self.t("messages.pausing"))
            return
        if self.ocr_worker and self.ocr_worker.isRunning() and hasattr(self.ocr_worker, "pause"):
            self.pause_requested = True
            self.paused_mode = "ocr"
            self.ocr_worker.pause()
            self.pause_button.setEnabled(False)
            self.progress_label.setText(self.t("messages.pausing"))
            return
        if self.paused:
            self.paused = False
            self.pause_button.setText(self.t("main.pause"))
            if self.paused_mode == "full":
                self.run_all(resume=True)
            else:
                self.run_ocr(resume=True)

    def on_ocr_result(self, payload: dict) -> None:
        if payload.get("paused"):
            self.paused = True
            self.paused_mode = "ocr"
            self.pause_requested = False
            self.progress_label.setText(self.t("messages.paused"))
            self.pause_button.setText(self.t("main.resume"))
            self.pause_button.setEnabled(True)
            return
        if payload.get("stage") in {"ocr", "import"}:
            self.last_export_documents = list(self.ocr_worker.exports or []) if self.ocr_worker else []
            self.raw_documents = list(self.last_export_documents)
            self.edited = False
            self.last_markdown = ""
            self.last_names = [safe_stem(document.name) for document in self.last_export_documents]
            self.output_paths = []
            self.result.clear()
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(100)
            count = len(self.last_export_documents)
            message = self.t(
                "messages.stage_loaded_ready" if payload["stage"] == "import" else "messages.stage_loaded_ocr",
                count=count,
            )
            self.progress_label.setText(message)
            self.stage_success = bool(payload.get("ok")) and not payload.get("errors")
            self.set_stage_status(message, "ok" if self.stage_success else "error")
            if self.stage_success:
                self.set_workflow_step(1, {0})
            if payload.get("errors"):
                QMessageBox.warning(self, self.t("messages.partial_result"), "\n".join(payload["errors"]))
            self.update_stage_controls()
            return
        self.last_markdown = payload.get("markdown", "")
        self.last_export_documents = (self.ocr_worker.exports or []) if self.ocr_worker else []
        result_names = {
            item["name"]: Path(item["filename"]).stem
            for item in payload.get("results", [])
            if item.get("name") and item.get("filename")
        }
        self.last_names = [result_names.get(document.name, safe_stem(document.name)) for document in self.last_export_documents]
        if self.last_markdown:
            self.result.setPlainText(self.last_markdown[:200000])
        elif payload.get("results"):
            self.result.setPlainText("\n\n".join(item.get("markdown", "") for item in payload["results"])[:200000])
        if payload.get("saved_path"):
            self.output_paths = [Path(payload["saved_path"])]
        else:
            self.output_paths = [Path(item["saved_path"]) for item in payload.get("results", []) if item.get("saved_path")]
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.progress_label.setText(self.t("common.ready"))
        self.metrics_label.setText(self.t("main.saved_files", count=len(self.output_paths)))
        if payload.get("errors"):
            QMessageBox.warning(self, self.t("messages.partial_result"), "\n".join(payload["errors"]))

    def notify(self, title: str, body: str) -> None:
        if not self.settings.notifications:
            return
        executable = shutil.which("notify-send")
        if not executable:
            return
        try:
            subprocess.Popen(
                [executable, "-a", "skanLLM", title, body],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass

    def _maybe_after_finish(self) -> None:
        action = str(self.after_finish.currentData())
        if action == "nothing":
            return
        self.after_finish.setCurrentIndex(0)
        save_after_finish("nothing")
        QTimer.singleShot(400, lambda: self._apply_after_finish(action))

    def _apply_after_finish(self, action: str) -> None:
        if action == "quit":
            QApplication.instance().quit()
        elif action in {"suspend", "shutdown"}:
            command = ["systemctl", "suspend" if action == "suspend" else "poweroff"]
            try:
                result = subprocess.run(command, check=False)
            except OSError as error:
                self.notify(self.t("notifications.after_failed"), str(error))
                return
            if result.returncode != 0:
                self.notify(self.t("notifications.after_failed"), " ".join(command))

    def update_stage_controls(self) -> None:
        has_documents = bool(self.last_export_documents)
        busy = self.is_working()
        self.edit_button.setEnabled(
            has_documents and not self.edited and self.settings.fix_flow and not busy
        )
        self.reexport_button.setEnabled(has_documents and not busy)
        if not has_documents:
            self.edit_button.setToolTip(self.t("messages.stage_need_documents"))
        elif self.edited:
            self.edit_button.setToolTip(self.t("messages.stage_already_edited"))
        elif not self.settings.fix_flow:
            self.edit_button.setToolTip(self.t("messages.stage_edit_off"))
        else:
            self.edit_button.setToolTip(self.t("messages.stage_edit_help"))
        self.reexport_button.setToolTip(self.t("messages.stage_export_help"))

    def run_edit(self) -> None:
        if (
            not self.last_export_documents
            or self.edited
            or not self.settings.fix_flow
            or self.is_working()
        ):
            return
        self.edit_button.setEnabled(False)
        self.reexport_button.setEnabled(False)
        self.run_all_button.setEnabled(False)
        self.set_export_controls(False)
        self.progress_bar.setRange(0, 0)
        self.progress_label.setText(self.t("messages.stage_edit_running"))
        self.set_stage_status(self.t("messages.stage_edit_running"), "working")
        self.stage_success = False
        self.set_workflow_step(1, {0})
        self.edit_worker = EditWorker(list(self.last_export_documents), self.settings)
        self.edit_worker.progress.connect(self.on_progress)
        self.edit_worker.result.connect(self.on_edit_result)
        self.edit_worker.failed.connect(self.on_edit_failed)
        self.edit_worker.finished.connect(self.edit_finished)
        self.edit_worker.start()

    def on_edit_result(self, payload: dict) -> None:
        self.edited = True
        self.stage_success = True
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.queue_bar.setRange(0, max(1, self.queue_bar.maximum()))
        self.queue_bar.setValue(self.queue_bar.maximum())
        self.queue_label.setText(
            self.t("main.edit_queue", current=self.queue_bar.value(), total=self.queue_bar.maximum())
        )
        self.queue_eta.setText("")
        self.progress_label.setText(self.t("messages.stage_edit_done"))
        self.set_stage_status(self.t("messages.stage_edit_done"), "ok")
        self.set_workflow_step(2, {0, 1})

    def on_edit_failed(self, message: str) -> None:
        self.stage_success = False
        self.progress_label.setText(self.t("messages.error"))
        self.set_stage_status(self.t("messages.stage_edit_failed"), "error")
        self.set_workflow_step(1, {0})
        QMessageBox.critical(self, self.t("messages.edit_failed"), message)

    def edit_finished(self) -> None:
        self.edit_worker = None
        self.set_work_controls(True)
        self.settings_button.setEnabled(True)
        self.set_export_controls(True)
        self.run_button.setEnabled(bool(self.files or self.ready_files))
        self.update_run_label()
        self.update_stage_controls()
        if self.stage_success:
            self.notify(self.t("notifications.edit_title"), self.t("notifications.edit_body"))
            self._maybe_after_finish()

    def on_ocr_failed(self, message: str) -> None:
        self.stage_success = False
        if self.closing:
            return
        self.progress_label.setText(self.t("messages.error"))
        QMessageBox.critical(self, self.t("messages.ocr_failed"), message)

    def ocr_finished(self) -> None:
        if self.ocr_worker and self.ocr_worker.exports:
            self.last_export_documents = self.ocr_worker.exports
        self.run_button.setEnabled(bool(self.files or self.ready_files))
        self.settings_button.setEnabled(True)
        self.set_work_controls(True)
        self.set_export_controls(True)
        self.update_run_label()
        self.update_stage_controls()
        if self.paused:
            self.pause_button.setText(self.t("main.resume"))
            self.pause_button.setEnabled(True)
        else:
            self.pause_button.setText(self.t("main.pause"))
            self.pause_button.setEnabled(False)
            if self.stage_success:
                self.notify(
                    self.t("notifications.ocr_title"),
                    self.t("notifications.ocr_body", count=len(self.last_export_documents)),
                )
                self._maybe_after_finish()

    def copy_result(self) -> None:
        QApplication.clipboard().setText(self.last_markdown or self.result.toPlainText())

    def open_last_file(self) -> None:
        if self.output_paths:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output_paths[-1])))

    def open_output_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.output_dir.text()))


def main() -> int:
    app = QApplication.instance() or QApplication([])
    app.setApplicationName("skanllm")
    app.setOrganizationName("skanllm")
    window = MainWindow()
    window.show()
    if needs_first_time_setup():
        window.run_first_time_setup()
    return app.exec()

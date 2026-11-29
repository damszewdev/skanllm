from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QSettings, QStandardPaths, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QDragEnterEvent, QDropEvent, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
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
    QSpinBox,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .export import ExportDocument, export_document, export_documents, safe_stem
from .flow import document_markdown
from .markdown import combine_markdown
from .ocr import LIGHTON_MODEL, SURYA_MODEL
from .webui import MAX_UPLOAD_BYTES, _engine_status, _ocr_uploads, _start_local_server, _stop_local_server

SUPPORTED_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".tif", ".tiff", ".bmp"}
FORMATS = {"markdown": "md", "html": "html", "docx": "docx", "odt": "odt", "epub": "epub"}
MODEL_LABELS = {
    SURYA_MODEL: "Surya 2.5 Q8_0",
    LIGHTON_MODEL: "LightOnOCR 3 Q4_K_M",
    "hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q8_0": "LightOnOCR 3 Q8_0",
}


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
    flow_qwen: bool = False
    webp_images: bool = False


def as_bool(value) -> bool:
    return value is True or str(value).strip().lower() in {"1", "true", "yes", "on"}


def load_settings() -> Settings:
    store = QSettings("skanllm", "desktop")
    values = asdict(Settings())
    for key in values:
        stored = store.value(key)
        if stored is not None:
            values[key] = stored
    if store.value("flow_qwen") is None and store.contains("flow_gemma"):
        values["flow_qwen"] = store.value("flow_gemma")
    settings = Settings(**values)
    if settings.engine == "lighton" and "LightOnOCR" not in settings.model:
        settings.model = LIGHTON_MODEL
    elif settings.engine == "surya" and "surya-ocr" not in settings.model:
        settings.model = SURYA_MODEL
    settings.parallel = max(1, min(32, int(settings.parallel)))
    settings.dpi = max(72, min(600, int(settings.dpi)))
    settings.pandoc_chunk_pages = max(1, min(1000, int(settings.pandoc_chunk_pages)))
    settings.grounding = as_bool(settings.grounding)
    settings.fix_flow = as_bool(settings.fix_flow)
    settings.flow_qwen = as_bool(settings.flow_qwen)
    settings.webp_images = as_bool(settings.webp_images)
    return settings


def save_settings(settings: Settings) -> None:
    store = QSettings("skanllm", "desktop")
    for key, value in asdict(settings).items():
        store.setValue(key, value)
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


def _native_picker(arguments: list[str], fallback: Callable[[], list[str]]) -> list[str]:
    executable = shutil.which("zenity")
    if executable:
        result = subprocess.run([executable, *arguments], capture_output=True, text=True)
        if result.returncode == 0:
            return [line for line in result.stdout.splitlines() if line]
        if result.returncode == 1:
            return []
    return fallback()


def pick_files(parent: QWidget | None, start: str) -> list[str]:
    return _native_picker(
        [
            "--file-selection",
            "--title=Wybierz dokumenty",
            "--multiple",
            "--separator",
            "\n",
            f"--filename={start}/",
            "--file-filter=PDF | *.pdf",
            "--file-filter=Obrazy | *.png *.jpg *.jpeg *.gif *.webp *.tif *.tiff *.bmp",
            "--file-filter=Wszystkie pliki | *",
        ],
        lambda: QFileDialog.getOpenFileNames(
            parent,
            "Wybierz dokumenty",
            start,
            "Dokumenty (*.pdf *.png *.jpg *.jpeg *.gif *.webp *.tif *.tiff *.bmp);;Wszystkie pliki (*)",
        )[0],
    )


def pick_directory(parent: QWidget | None, start: str, title: str) -> list[str]:
    def fallback() -> list[str]:
        path = QFileDialog.getExistingDirectory(parent, title, start)
        return [path] if path else []

    return _native_picker(
        ["--file-selection", "--directory", f"--title={title}", f"--filename={start}/"],
        fallback,
    )


def model_label(settings: Settings) -> str:
    if settings.engine == "chrome-lens":
        return "Chrome Lens"
    return MODEL_LABELS.get(settings.model, settings.model.removeprefix("hf://").split(":", 1)[0])


def settings_summary(settings: Settings) -> str:
    flags = []
    if settings.engine == "chrome-lens":
        flags.append("chmura")
    elif settings.grounding:
        flags.append("grounding")
    if settings.engine == "lighton":
        flags.append("MTP")
    if settings.fix_flow:
        flags.append("fix-flow")
    if settings.fix_flow and settings.flow_qwen:
        flags.append("Qwen3.5-9B")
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

    def __init__(self, paths: list[Path], base: Path | None, output_dir: Path, settings: Settings, output_format: str, filename: str, batch: bool):
        super().__init__()
        self.paths = paths
        self.base = base
        self.output_dir = output_dir
        self.settings = settings
        self.output_format = output_format
        self.filename = filename
        self.batch = batch
        self.exports: list[ExportDocument] | None = None

    def run(self) -> None:
        try:
            uploads = []
            for path in self.paths:
                name = path.relative_to(self.base).as_posix() if self.base else path.name
                uploads.append((name, path.read_bytes()))
            payload = _ocr_uploads(
                uploads,
                self.settings.url,
                self.settings.parallel,
                self.settings.dpi,
                self.output_format,
                self.output_dir,
                self.filename,
                batch=self.batch,
                engine=self.settings.engine,
                model=self.settings.model,
                pandoc_chunk_pages=self.settings.pandoc_chunk_pages,
                webp_images=self.settings.webp_images,
                grounding=self.settings.grounding,
                fix_flow=self.settings.fix_flow,
                flow_qwen=self.settings.flow_qwen,
                retain_exports=lambda documents: setattr(self, "exports", documents),
                progress=self.progress.emit,
            )
        except Exception as error:
            self.failed.emit(str(error))
        else:
            self.result.emit(payload)


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Ustawienia skanllm")
        self.setMinimumWidth(700)
        self.settings = settings
        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.engine = QComboBox()
        self.engine.addItem("Surya 2.5", "surya")
        self.engine.addItem("LightOnOCR 3", "lighton")
        self.engine.addItem("Chrome Lens", "chrome-lens")
        self.engine.setCurrentIndex(max(0, self.engine.findData(settings.engine)))
        self.model = QComboBox()
        for model, label in MODEL_LABELS.items():
            self.model.addItem(label, model)
        self.model.setCurrentIndex(max(0, self.model.findData(settings.model)))
        self.url = QLineEdit(settings.url)
        self.parallel = QSpinBox()
        self.parallel.setRange(1, 32)
        self.parallel.setValue(settings.parallel)
        self.dpi = QSpinBox()
        self.dpi.setRange(72, 600)
        self.dpi.setValue(settings.dpi)
        self.pandoc = QSpinBox()
        self.pandoc.setRange(1, 1000)
        self.pandoc.setValue(settings.pandoc_chunk_pages)
        self.grounding = QCheckBox("Grounding — obrazy i opisy")
        self.grounding.setChecked(settings.grounding)
        self.fix_flow = QCheckBox("Fix flow — porządek tekstu i spis treści")
        self.fix_flow.setChecked(settings.fix_flow)
        self.flow_qwen = QCheckBox("Qwen3.5-9B — walidacja niejednoznacznych fragmentów")
        self.flow_qwen.setChecked(settings.flow_qwen)
        self.webp = QCheckBox("WebP — mniejsze obrazy")
        self.webp.setChecked(settings.webp_images)
        form.addRow("Silnik", self.engine)
        form.addRow("Model", self.model)
        form.addRow("Adres serwera", self.url)
        form.addRow("Równoległość", self.parallel)
        form.addRow("DPI", self.dpi)
        form.addRow("Stron na partię Pandoc", self.pandoc)
        form.addRow(self.grounding)
        form.addRow(self.fix_flow)
        form.addRow(self.flow_qwen)
        form.addRow(self.webp)
        layout.addLayout(form)
        note = QLabel("Qwen3.5-9B jest opcjonalny i wymaga około 6,6 GB wolnej pamięci. Chrome Lens wysyła obrazy do Google.")
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QHBoxLayout()
        self.check_button = QPushButton("Sprawdź połączenie")
        self.start_button = QPushButton("Uruchom model")
        self.stop_button = QPushButton("Zatrzymaj model")
        self.save_button = QPushButton("Zapisz")
        self.close_button = QPushButton("Zamknij")
        for button in (self.check_button, self.start_button, self.stop_button, self.save_button, self.close_button):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.status = QLabel("Wybierz silnik i sprawdź połączenie.")
        layout.addWidget(self.status)
        self.engine.currentIndexChanged.connect(self.update_fields)
        self.fix_flow.toggled.connect(lambda checked: self.flow_qwen.setEnabled(checked))
        self.check_button.clicked.connect(lambda: self.parent().run_task(self.check, self.check_button, self.check_result))
        self.start_button.clicked.connect(lambda: self.parent().run_task(self.start, self.start_button, lambda _result: self.parent().check_health()))
        self.stop_button.clicked.connect(lambda: self.parent().run_task(self.stop, self.stop_button, lambda _result: self.parent().check_health()))
        self.save_button.clicked.connect(self.save)
        self.close_button.clicked.connect(self.reject)
        self.update_fields()

    def values(self) -> Settings:
        return Settings(
            engine=self.engine.currentData(),
            model=self.model.currentData(),
            url=self.url.text().strip(),
            parallel=self.parallel.value(),
            dpi=self.dpi.value(),
            pandoc_chunk_pages=self.pandoc.value(),
            grounding=self.grounding.isChecked(),
            fix_flow=self.fix_flow.isChecked(),
            flow_qwen=self.fix_flow.isChecked() and self.flow_qwen.isChecked(),
            webp_images=self.webp.isChecked(),
        )

    def update_fields(self) -> None:
        engine = self.engine.currentData()
        lens = engine == "chrome-lens"
        if engine == "lighton" and "LightOnOCR" not in self.model.currentData():
            self.model.setCurrentIndex(self.model.findData(LIGHTON_MODEL))
        elif engine == "surya" and "surya-ocr" not in self.model.currentData():
            self.model.setCurrentIndex(self.model.findData(SURYA_MODEL))
        self.model.setVisible(not lens)
        self.url.setVisible(not lens)
        self.parallel.setEnabled(not lens)
        self.dpi.setEnabled(not lens)
        self.grounding.setEnabled(not lens)
        self.flow_qwen.setEnabled(self.fix_flow.isChecked())
        self.start_button.setVisible(not lens)
        self.stop_button.setVisible(not lens)

    def save(self) -> None:
        self.settings = self.values()
        self.parent().apply_settings(self.settings)
        self.status.setText("Ustawienia zapisane.")
        self.accept()

    def check(self) -> dict:
        settings = self.values()
        self.status.setText("Sprawdzam połączenie...")
        return _engine_status(settings.engine, settings.model, settings.url)

    def check_result(self, result: dict) -> None:
        ok = bool(result.get("ok"))
        self.status.setText(result.get("message") or ("Silnik gotowy." if ok else "Silnik niedostępny."))
        self.parent().update_status(ok)

    def start(self) -> None:
        settings = self.values()
        self.status.setText("Uruchamianie modelu...")
        _start_local_server(settings.model, settings.url)

    def stop(self) -> None:
        self.status.setText("Zatrzymywanie modelu...")
        _stop_local_server()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("skanllm")
        self.setWindowIcon(QIcon.fromTheme("skanllm"))
        self.resize(1440, 900)
        self.setMinimumSize(980, 680)
        self.setAcceptDrops(True)
        self.settings = load_settings()
        self.files: list[Path] = []
        self.base_dir: Path | None = None
        self.ocr_worker: OcrWorker | None = None
        self.task_worker: TaskWorker | None = None
        self.output_paths: list[Path] = []
        self.last_markdown = ""
        self.last_export_documents: list[ExportDocument] = []
        self.last_names: list[str] = []
        self.queue_done = 0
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
        self.status_label = QLabel("Sprawdzanie silnika OCR")
        self.status_label.setObjectName("server-state")
        self.status_label.setWordWrap(True)
        self.status_label.setMinimumWidth(220)
        self.status_label.setMaximumWidth(420)
        self.settings_button = QPushButton("Ustawienia")
        self.stop_button = QPushButton("Zatrzymaj serwer")
        header.addWidget(self.brand)
        header.addStretch(1)
        header.addWidget(self.status_label)
        header.addWidget(self.settings_button)
        header.addWidget(self.stop_button)
        root.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(12)
        root.addLayout(body, 1)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(10)
        left.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        inputs = QGroupBox("Dokumenty wejściowe")
        input_layout = QVBoxLayout(inputs)
        self.file_list = QListWidget()
        self.file_list.setSelectionMode(QListWidget.ExtendedSelection)
        self.file_list.setWordWrap(True)
        self.file_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.file_list.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.file_list.setAlternatingRowColors(True)
        self.file_list.setMinimumHeight(150)
        self.file_list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        input_layout.addWidget(self.file_list, 1)
        file_buttons = QGridLayout()
        self.files_button = QPushButton("Wybierz pliki")
        self.folder_button = QPushButton("Wybierz folder")
        self.remove_button = QPushButton("Usuń")
        self.clear_button = QPushButton("Wyczyść")
        file_buttons.addWidget(self.files_button, 0, 0)
        file_buttons.addWidget(self.folder_button, 0, 1)
        file_buttons.addWidget(self.remove_button, 1, 0)
        file_buttons.addWidget(self.clear_button, 1, 1)
        input_layout.addLayout(file_buttons)
        left_layout.addWidget(inputs, 3)

        export = QGroupBox("Eksport")
        export_layout = QVBoxLayout(export)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.format = QComboBox()
        for key, label in (("markdown", "Markdown"), ("html", "HTML"), ("docx", "DOCX"), ("odt", "ODT"), ("epub", "EPUB")):
            self.format.addItem(label, key)
        self.batch = QCheckBox("Osobne pliki dla każdego dokumentu")
        self.filename = QLineEdit("scany")
        output_row = QHBoxLayout()
        self.output_dir = QLineEdit()
        self.output_dir.setReadOnly(True)
        self.output_dir.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.output_button = QPushButton("Zmień")
        output_row.addWidget(self.output_dir, 1)
        output_row.addWidget(self.output_button)
        form.addRow("Format", self.format)
        form.addRow("Tryb", self.batch)
        form.addRow("Nazwa", self.filename)
        form.addRow("Folder wyników", output_row)
        export_layout.addLayout(form)
        self.export_help = QLabel("Ten sam wynik możesz wyeksportować w innym formacie bez ponownego OCR.")
        self.export_help.setWordWrap(True)
        export_layout.addWidget(self.export_help)
        left_layout.addWidget(export)

        action_row = QHBoxLayout()
        self.reexport_button = QPushButton("Eksportuj ponownie")
        self.reexport_button.setEnabled(False)
        self.run_button = QPushButton("Uruchom OCR")
        action_row.addStretch(1)
        action_row.addWidget(self.reexport_button)
        action_row.addWidget(self.run_button)
        left_layout.addLayout(action_row)

        progress_group = QGroupBox("Postęp")
        progress_layout = QVBoxLayout(progress_group)
        self.progress_bar = QProgressBar()
        self.progress_label = QLabel("Gotowy")
        self.progress_label.setWordWrap(True)
        self.metrics_label = QLabel("")
        self.metrics_label.setWordWrap(True)
        self.queue_bar = QProgressBar()
        self.queue_label = QLabel("Kolejka: 0/0")
        progress_layout.addWidget(self.progress_label)
        progress_layout.addWidget(self.progress_bar)
        progress_layout.addWidget(self.metrics_label)
        progress_layout.addWidget(self.queue_label)
        progress_layout.addWidget(self.queue_bar)
        left_layout.addWidget(progress_group)
        body.addWidget(left, 3)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        result_group = QGroupBox("Wynik")
        result_layout = QVBoxLayout(result_group)
        self.result = QTextEdit()
        self.result.setReadOnly(True)
        self.result.setPlaceholderText("Tutaj pojawi się rozpoznany tekst.")
        self.result.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        result_layout.addWidget(self.result, 1)
        result_buttons = QHBoxLayout()
        self.copy_button = QPushButton("Kopiuj")
        self.open_file_button = QPushButton("Otwórz plik")
        self.open_folder_button = QPushButton("Otwórz folder")
        for button in (self.copy_button, self.open_file_button, self.open_folder_button):
            result_buttons.addWidget(button)
        result_buttons.addStretch(1)
        result_layout.addLayout(result_buttons)
        right_layout.addWidget(result_group, 1)
        body.addWidget(right, 4)

        self.files_button.clicked.connect(self.choose_files)
        self.folder_button.clicked.connect(self.choose_folder)
        self.remove_button.clicked.connect(self.remove_selected)
        self.clear_button.clicked.connect(lambda: self.set_files([]))
        self.output_button.clicked.connect(self.choose_output)
        self.batch.toggled.connect(lambda checked: self.filename.setEnabled(not checked))
        self.reexport_button.clicked.connect(self.reexport)
        self.run_button.clicked.connect(self.run_ocr)
        self.settings_button.clicked.connect(self.open_settings)
        self.stop_button.clicked.connect(self.stop_server)
        self.copy_button.clicked.connect(self.copy_result)
        self.open_file_button.clicked.connect(self.open_last_file)
        self.open_folder_button.clicked.connect(self.open_output_folder)
        default_output = QStandardPaths.writableLocation(QStandardPaths.DownloadLocation)
        self.output_dir.setText(default_output or str(Path.home()))

    def apply_settings(self, settings: Settings, save: bool = True) -> None:
        self.settings = settings
        if save:
            save_settings(settings)
        self.update_status(False)
        self.check_health()

    def update_status(self, ok: bool) -> None:
        label = model_label(self.settings) if ok else f"{model_label(self.settings)} · niedostępny"
        self.status_label.setText(label)
        self.status_label.setToolTip(settings_summary(self.settings))
        self.stop_button.setVisible(ok and self.settings.engine != "chrome-lens")

    def set_files(self, paths: list[Path]) -> None:
        self.files, self.base_dir = collect_files(paths)
        self.file_list.clear()
        for path in self.files:
            name = path.relative_to(self.base_dir).as_posix() if self.base_dir else path.name
            self.file_list.addItem(name)
        self.run_button.setEnabled(bool(self.files) and not (self.ocr_worker and self.ocr_worker.isRunning()))

    def choose_files(self) -> None:
        paths = pick_files(self, str(Path.home()))
        if paths:
            self.set_files([Path(path) for path in paths])

    def choose_folder(self) -> None:
        paths = pick_directory(self, str(Path.home()), "Wybierz folder")
        if paths:
            self.set_files([Path(path) for path in paths])

    def choose_output(self) -> None:
        paths = pick_directory(self, self.output_dir.text(), "Wybierz folder wyników")
        if paths:
            self.output_dir.setText(paths[0])

    def remove_selected(self) -> None:
        selected = {item.text() for item in self.file_list.selectedItems()}
        remaining = []
        for path in self.files:
            name = path.relative_to(self.base_dir).as_posix() if self.base_dir else path.name
            if name not in selected:
                remaining.append(path)
        self.set_files(remaining)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.set_files(paths)
            event.acceptProposedAction()

    def open_settings(self) -> None:
        SettingsDialog(self.settings, self).exec()

    def closeEvent(self, event) -> None:
        if self.ocr_worker and self.ocr_worker.isRunning():
            QMessageBox.warning(self, "OCR w toku", "Poczekaj na zakończenie przetwarzania lub zamknij aplikację po jego zakończeniu.")
            event.ignore()
            return
        if self.task_worker and self.task_worker.isRunning():
            QMessageBox.warning(self, "Operacja w toku", "Poczekaj na zakończenie operacji serwera.")
            event.ignore()
            return
        event.accept()

    def run_task(self, function: Callable, button: QPushButton | None = None, on_result: Callable | None = None) -> None:
        if self.task_worker and self.task_worker.isRunning():
            return
        if button:
            button.setEnabled(False)
        self.reexport_button.setEnabled(False)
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

    def set_export_controls(self, enabled: bool) -> None:
        self.format.setEnabled(enabled)
        self.batch.setEnabled(enabled)
        self.filename.setEnabled(enabled and not self.batch.isChecked())
        self.output_button.setEnabled(enabled)

    def task_failed(self, message: str) -> None:
        self.progress_label.setText("Błąd")
        QMessageBox.critical(self, "Błąd", message)

    def check_health(self, _result: dict | None = None) -> None:
        if _result is None:
            self.run_task(lambda: _engine_status(self.settings.engine, self.settings.model, self.settings.url), on_result=self.check_health)
            return
        ok = bool(_result.get("ok"))
        self.update_status(ok)

    def stop_server(self) -> None:
        self.run_task(_stop_local_server, self.stop_button, lambda _result: self.check_health())

    def run_ocr(self) -> None:
        if (
            not self.files
            or (self.ocr_worker and self.ocr_worker.isRunning())
            or (self.task_worker and self.task_worker.isRunning())
        ):
            return
        output = Path(self.output_dir.text()).expanduser()
        if not output.is_dir():
            QMessageBox.warning(self, "Brak folderu", "Wybierz istniejący folder wyników.")
            return
        total_size = sum(path.stat().st_size for path in self.files)
        if total_size > MAX_UPLOAD_BYTES:
            QMessageBox.warning(self, "Za duże dokumenty", "Wybierz mniej niż 200 MB danych wejściowych.")
            return
        self.output_paths = []
        self.last_markdown = ""
        self.last_export_documents = []
        self.last_names = []
        self.result.clear()
        self.queue_done = 0
        self.queue_bar.setRange(0, len(self.files))
        self.queue_bar.setValue(0)
        self.queue_label.setText(f"Kolejka: 0/{len(self.files)}")
        self.progress_bar.setRange(0, 0)
        self.progress_label.setText("Przygotowuję dokumenty...")
        self.metrics_label.clear()
        self.run_button.setEnabled(False)
        self.settings_button.setEnabled(False)
        self.set_export_controls(False)
        self.reexport_button.setEnabled(False)
        self.ocr_worker = OcrWorker(
            self.files,
            self.base_dir,
            output,
            self.settings,
            self.format.currentData(),
            self.filename.text().strip() or "scany",
            self.batch.isChecked(),
        )
        self.ocr_worker.progress.connect(self.on_progress)
        self.ocr_worker.result.connect(self.on_ocr_result)
        self.ocr_worker.failed.connect(self.on_ocr_failed)
        self.ocr_worker.finished.connect(self.ocr_finished)
        self.ocr_worker.start()

    def reexport(self) -> None:
        if self.task_worker and self.task_worker.isRunning():
            return
        self.set_export_controls(False)
        self.progress_bar.setRange(0, 0)
        self.progress_label.setText("Eksportuję wynik...")
        self.run_task(self.export_again, self.reexport_button, self.export_finished)

    def export_again(self) -> list[Path]:
        if not self.last_export_documents:
            raise ValueError("Brak wyniku do ponownego eksportu.")
        output = Path(self.output_dir.text()).expanduser()
        if not output.is_dir():
            raise ValueError("Wybierz istniejący folder wyników.")
        output_format = self.format.currentData()
        options = {
            "chunk_pages": self.settings.pandoc_chunk_pages,
            "webp_images": self.settings.webp_images,
            "include_images": self.settings.grounding,
        }
        if not self.batch.isChecked():
            stem = safe_stem(self.filename.text().strip() or "scany")
            if output_format == "markdown":
                target = output / f"{stem}.md"
                content = combine_markdown(document_markdown(document) for document in self.last_export_documents)
                target.write_text(content, encoding="utf-8")
                return [target]
            return [
                export_documents(
                    self.last_export_documents,
                    output,
                    output_format,
                    stem,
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
            if output_format == "markdown":
                target = output / f"{stem}.md"
                target.write_text(document_markdown(document), encoding="utf-8")
            else:
                target = export_document(document, output, output_format, stem=stem, **options)
            paths.append(target)
        return paths

    def export_finished(self, paths: list[Path]) -> None:
        self.output_paths = paths
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.progress_label.setText("Gotowe")
        self.metrics_label.setText(f"Zapisano {len(paths)} plików.")

    def on_progress(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "start":
            self.progress_bar.setRange(0, event.get("total", 1))
            self.progress_bar.setValue(0)
        elif kind in {"file-start", "file-pages"}:
            self.progress_label.setText(event.get("name", "Przetwarzanie"))
        elif kind in {"file-done", "file-error"}:
            self.queue_done += 1
            self.queue_bar.setValue(self.queue_done)
            self.queue_label.setText(f"Kolejka: {self.queue_done}/{len(self.files)}")
        elif kind == "page-progress":
            total = event.get("total_pages", 1)
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(event.get("processed_pages", 0))
            self.progress_label.setText(f"{event.get('name', '')} — {event.get('processed_pages', 0)}/{total}")
            self.metrics_label.setText(
                f"{event.get('pages_per_second', 0):.2f} str./s · ETA {event.get('eta_seconds', 0):.0f} s"
            )
        elif kind in {"flow-stage", "output-stage"}:
            self.progress_label.setText(event.get("stage", "Kończenie"))
        elif kind == "flow-progress":
            self.progress_bar.setRange(0, max(1, event.get("total", 1)))
            self.progress_bar.setValue(event.get("current", 0))
            self.progress_label.setText(event.get("stage", "Fix flow"))
        elif kind == "flow-done":
            self.progress_label.setText(
                f"Fix flow: {event.get('repeated_removed', 0)} powtórzeń, {event.get('blocks_merged', 0)} połączeń"
            )

    def on_ocr_result(self, payload: dict) -> None:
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
        self.progress_label.setText("Gotowe")
        self.metrics_label.setText(f"Zapisano {len(self.output_paths)} plików.")
        if payload.get("errors"):
            QMessageBox.warning(self, "Częściowy wynik", "\n".join(payload["errors"]))

    def on_ocr_failed(self, message: str) -> None:
        self.progress_label.setText("Błąd")
        QMessageBox.critical(self, "OCR nie powiódł się", message)

    def ocr_finished(self) -> None:
        if self.ocr_worker and self.ocr_worker.exports:
            self.last_export_documents = self.ocr_worker.exports
        self.run_button.setEnabled(bool(self.files))
        self.settings_button.setEnabled(True)
        self.set_export_controls(True)
        self.reexport_button.setEnabled(bool(self.last_export_documents))
        self.check_health()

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
    return app.exec()

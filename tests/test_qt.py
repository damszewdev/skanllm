import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

# Keep QSettings out of the developer's real profile, so defaults stay defaults.
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="skanllm-test-config-")

try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from skanllm_app.qt import MainWindow, Settings, collect_files, load_settings, pick_directory, pick_files, pick_html, save_settings, settings_summary
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class QtTests(unittest.TestCase):
    def test_collect_files_recurses_and_sorts_naturally(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "page10.pdf").write_bytes(b"10")
            (root / "page2.pdf").write_bytes(b"2")
            (root / "nested").mkdir()
            (root / "nested" / "scan.png").write_bytes(b"png")
            (root / "ignored.txt").write_text("x")

            files, base = collect_files([root])

            self.assertEqual(base, root)
            self.assertEqual([path.name for path in files], ["page2.pdf", "page10.pdf", "scan.png"])

    def test_settings_roundtrip_and_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            store = QSettings(
                os.path.join(directory, "settings.ini"),
                QSettings.Format.IniFormat,
            )
            settings = Settings(
                engine="lighton",
                model="hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M",
                grounding=True,
                fix_flow=True,
                flow_qwen=True,
                webp_images=True,
            )
            with patch("skanllm_app.qt.QSettings", return_value=store):
                save_settings(settings)
                loaded = load_settings()

            self.assertEqual(loaded, settings)
            summary = settings_summary(settings)
            self.assertIn("LightOnOCR 3 Q4_K_M", summary)
            self.assertIn("grounding", summary)
            self.assertIn("MTP", summary)
            self.assertIn("fix-flow", summary)
            self.assertIn("LFM3 1.7B Q4_K_M", summary)
            self.assertIn("WebP", summary)

    def test_first_time_setup_dialog_uses_hardware_recommendations(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", LANGUAGE="pl")
        code = """
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from skanllm_app.qt import FirstRunDialog, Settings, default_model
from skanllm_core.hardware import GpuInfo, HardwareProfile
from skanllm_core.i18n import Translator
app = QApplication([])
gpu = HardwareProfile(cpu="AMD Ryzen 7 7700", cores=16, ram_gb=32.0, gpus=(GpuInfo("Radeon RX 9060 XT", 16.0),))
with patch("skanllm_app.qt.detect_hardware", return_value=gpu):
    dialog = FirstRunDialog(Settings(), Translator("pl"))
assert dialog.engine.currentData() == "surya"
assert dialog.editor_model.currentData() == "nanbeige-4.3-3b"
assert dialog.editor_active.isChecked()
assert "Radeon RX 9060 XT" in dialog._gpu_text()
assert "do 9060" not in dialog._gpu_text()
values = dialog.values()
assert values.engine == "surya"
assert values.model == default_model("surya", values.model)
assert values.flow_qwen is True
assert values.flow_model == "nanbeige-4.3-3b"
dialog.engine.setCurrentIndex(dialog.engine.findData("pleias"))
dialog.editor_model.setCurrentIndex(dialog.editor_model.findData("lfm3-1.7b"))
values = dialog.values()
assert values.engine == "pleias" and values.model == default_model("pleias", values.model)
assert values.flow_model == "lfm3-1.7b"
dialog.close()
low = HardwareProfile(cpu="CPU", cores=4, ram_gb=4.0)
with patch("skanllm_app.qt.detect_hardware", return_value=low):
    dialog = FirstRunDialog(Settings(), Translator("en"))
assert dialog.engine.currentData() == "pleias"
assert not dialog.editor_active.isChecked()
assert not dialog.editor_model.isEnabled()
dialog.editor_active.setChecked(True)
assert dialog.editor_model.isEnabled()
dialog.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_first_time_setup_flag_and_window_hook(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", LANGUAGE="pl")
        code = """
import os
import tempfile
from unittest.mock import patch
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from skanllm_app.qt import MainWindow, Settings, mark_setup_done, needs_first_time_setup
app = QApplication([])
with tempfile.TemporaryDirectory() as directory:
    store = QSettings(os.path.join(directory, "settings.ini"), QSettings.Format.IniFormat)
    with patch("skanllm_app.qt.QSettings", return_value=store):
        assert needs_first_time_setup()
        mark_setup_done()
        assert not needs_first_time_setup()
        store.clear()
        store.setValue("engine", "surya")
        store.sync()
        assert not needs_first_time_setup()
window = MainWindow()
class FakeDialog:
    def __init__(self, *args, **kwargs):
        pass
    def exec(self):
        return 1
    def values(self):
        return Settings(engine="pleias", flow_qwen=False, flow_model="lfm3-1.7b")
with (
    patch("skanllm_app.qt.FirstRunDialog", FakeDialog),
    patch("skanllm_app.qt.mark_setup_done") as mark,
    patch("skanllm_app.qt.save_settings"),
):
    assert window.run_first_time_setup() is True
    mark.assert_called_once()
assert window.settings.engine == "pleias"
assert window.settings.flow_qwen is False
window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_native_picker_uses_zenity_and_preserves_paths(self):
        result = SimpleNamespace(returncode=0, stdout="/tmp/a.pdf\n/tmp/b.png\n", stderr="")
        with (
            patch("skanllm_app.qt.shutil.which", return_value="/usr/bin/zenity"),
            patch("skanllm_app.qt.subprocess.run", return_value=result) as run,
        ):
            paths = pick_files(None, "/home/test")

        self.assertEqual(paths, ["/tmp/a.pdf", "/tmp/b.png"])
        command = run.call_args.args[0]
        self.assertIn("--multiple", command)
        self.assertIn("--separator", command)
        self.assertIn("--file-selection", command)

    def test_native_html_picker_uses_zenity_filter(self):
        result = SimpleNamespace(returncode=0, stdout="/tmp/book.html\n", stderr="")
        with (
            patch("skanllm_app.qt.shutil.which", return_value="/usr/bin/zenity"),
            patch("skanllm_app.qt.subprocess.run", return_value=result) as run,
        ):
            paths = pick_html(None, "/home/test")

        self.assertEqual(paths, ["/tmp/book.html"])
        command = run.call_args.args[0]
        self.assertIn("--file-selection", command)
        self.assertIn("--file-filter=DocLang/HTML | *.dclg *.html *.htm", command)

    def test_close_during_work_asks_and_cancels_the_worker(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", LANGUAGE="pl")
        code = """
from types import SimpleNamespace
from unittest.mock import patch
from PySide6.QtWidgets import QApplication, QMessageBox
from skanllm_app.qt import MainWindow
app = QApplication([])
window = MainWindow()

class Worker:
    def __init__(self):
        self.cancelled = False

    def isRunning(self):
        return True

    def cancel(self):
        self.cancelled = True

    def wait(self, timeout):
        return True

    def terminate(self):
        pass

worker = Worker()
window.ocr_worker = worker
event = SimpleNamespace(accepted=False, ignored=False)
event.accept = lambda: setattr(event, "accepted", True)
event.ignore = lambda: setattr(event, "ignored", True)
with patch("skanllm_app.qt.QMessageBox.question", return_value=QMessageBox.No):
    window.closeEvent(event)
assert event.ignored and not worker.cancelled

event = SimpleNamespace(accepted=False, ignored=False)
event.accept = lambda: setattr(event, "accepted", True)
event.ignore = lambda: setattr(event, "ignored", True)
with patch("skanllm_app.qt.QMessageBox.question", return_value=QMessageBox.Yes):
    window.closeEvent(event)
assert event.accepted and worker.cancelled and window.closing
window.ocr_worker = None
window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_pause_button_switches_to_resume(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", LANGUAGE="pl")
        code = """
from PySide6.QtWidgets import QApplication
from skanllm_app.qt import MainWindow
app = QApplication([])
window = MainWindow()
assert window.pause_button.text() == "Pauza"
assert not window.pause_button.isEnabled()
window.on_ocr_result({"paused": True, "ok": True, "results": [], "errors": []})
assert window.paused
assert window.pause_button.text() == "Wznów"
assert window.pause_button.isEnabled()
calls = []
window.run_ocr = lambda resume=False: calls.append(resume)
window.toggle_pause()
assert calls == [True], calls
window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_resume_start_event_sets_the_queue_total(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", LANGUAGE="pl")
        code = """
from PySide6.QtWidgets import QApplication
from skanllm_app.qt import MainWindow
app = QApplication([])
window = MainWindow()
assert window.files == []
window.on_progress({"type": "start", "total": 6, "files": ["a", "b", "c", "d", "e", "f"]})
window.on_progress({"type": "file-done", "index": 0, "name": "a"})
window.on_progress({"type": "file-done", "index": 1, "name": "b"})
text = window.queue_label.text()
assert "2" in text and "6" in text, text
assert "0" not in text.replace("6", ""), text
window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_staged_workflow_exposes_edit_and_export(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", LANGUAGE="pl")
        code = """
from types import SimpleNamespace
from PySide6.QtWidgets import QApplication
from skanllm_app.qt import MainWindow
from skanllm_core.export import ExportDocument
app = QApplication([])
window = MainWindow()
document = ExportDocument("ksiazka.html", [(None, [])], layout=False)
window.ocr_worker = SimpleNamespace(exports=[document], isRunning=lambda: False)
window.on_ocr_result({"ok": True, "stage": "import", "errors": []})
assert len(window.last_export_documents) == 1
assert window.edit_button.isEnabled()
assert window.reexport_button.isEnabled()
assert "Gotowy OCR" in window.stage_status.text() or "wczytany" in window.stage_status.text()
window.on_edit_result({"ok": True, "stage": "edit"})
assert window.edited
window.update_stage_controls()
assert not window.edit_button.isEnabled()
assert window.reexport_button.isEnabled()
window.hide()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_after_finish_options_and_notifications(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", LANGUAGE="pl")
        code = """
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from skanllm_app.qt import MainWindow
app = QApplication([])
window = MainWindow()
keys = [window.after_finish.itemData(i) for i in range(window.after_finish.count())]
assert keys == ["nothing", "quit", "suspend", "shutdown"], keys
assert window.after_finish.currentData() == "nothing"
window.settings.notifications = True
with patch("skanllm_app.qt.shutil.which", return_value="/usr/bin/notify-send"), \
     patch("skanllm_app.qt.subprocess.Popen") as popen:
    window.notify("Tytuł", "Treść")
    assert popen.called
window.settings.notifications = False
with patch("skanllm_app.qt.shutil.which", return_value="/usr/bin/notify-send"), \
     patch("skanllm_app.qt.subprocess.Popen") as popen:
    window.notify("Tytuł", "Treść")
    assert not popen.called
window.hide()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_slow_speed_is_shown_per_minute(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", LANGUAGE="pl")
        code = """
from PySide6.QtWidgets import QApplication
from skanllm_app.qt import MainWindow
app = QApplication([])
window = MainWindow()
window.on_progress({"type": "page-progress", "name": "skan.pdf", "processed_pages": 2, "total_pages": 10,
                    "pages_per_second": 0.2, "eta_seconds": 40, "queue_eta_seconds": 90000})
text = window.metrics_label.text()
assert "str./min" in text, text
assert "0,2" in text or "12,0" in text, text
window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_queue_eta_label_shows_and_clears_the_estimated_time(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", LANGUAGE="pl")
        code = """
from PySide6.QtWidgets import QApplication
from skanllm_app.qt import MainWindow
app = QApplication([])
window = MainWindow()
window.update_queue_eta(125)
assert "ETA kolejki" in window.queue_eta.text(), window.queue_eta.text()
window.update_queue_eta(None)
assert window.queue_eta.text() == "", window.queue_eta.text()
assert window.format.findData("pdf") >= 0
window.format.setCurrentIndex(window.format.findData("pdf"))
assert window.export_help.text() == window.t("main.export_pdf_help"), window.export_help.text()
window.on_progress({"type": "pdf-progress", "name": "wynik", "current": 2, "total": 5})
assert "2/5" in window.progress_label.text(), window.progress_label.text()
window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_crashed_session_offers_resume_without_deleting_checkpoints(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        code = """
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from skanllm_app.qt import MainWindow
from skanllm_core.export import ExportDocument
from skanllm_core.session import OcrSession, raw_html
app = QApplication([])
with TemporaryDirectory() as directory:
    block = SimpleNamespace(label="Text", html="<p>Surowy OCR</p>", reading_order=0, bbox=[0, 0, 10, 10])
    document = ExportDocument("ksiazka.pdf", [(None, [block])])
    session = OcrSession(Path(directory), source="ksiazka.pdf")
    session.start()
    session.save(0, "ksiazka.pdf", raw_html(document), pages=1, complete=True)

    window = MainWindow()
    window.output_dir.setText(directory)
    calls = []
    window.run_ocr = lambda resume=False: calls.append(resume)
    with patch.object(window, "_ask_recovery", return_value="resume"):
        window.offer_session_recovery()

    assert calls == [True], calls
    assert (Path(directory) / ".skanllm-session").exists()
    window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_third_tab_resumes_a_session_from_any_folder(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", LANGUAGE="pl")
        code = """
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from skanllm_app import qt
from skanllm_app.qt import MainWindow
from skanllm_core.session import OcrSession
app = QApplication([])
with TemporaryDirectory() as directory:
    output = Path(directory) / "wyniki"
    output.mkdir()
    session = OcrSession(output, source="ksiazka.pdf")
    session.start()
    session.save(0, "ksiazka.pdf", "<html>strona</html>", pages=1, complete=True)
    session_dir = output / ".skanllm-session"

    window = MainWindow()
    assert window.input_tabs.count() == 3
    with patch.object(qt, "pick_directory", return_value=[str(session_dir)]):
        window.choose_session()

    assert str(window.output_dir.text()) == str(output)
    assert "1" in window.session_status.text()
    assert window.session_resume_button.isEnabled()
    assert window.session_ready_button.isEnabled()

    calls = []
    window.run_ocr = lambda resume=False: calls.append(resume)
    window.resume_session()
    assert calls == [True]

    window.load_session_as_ready()
    assert len(window.ready_files) == 1
    assert window.input_tabs.currentIndex() == 1
    window.ocr_worker = None
    window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_archived_session_opens_from_the_choose_session_tab(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", LANGUAGE="pl")
        code = """
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from skanllm_app import qt
from skanllm_app.qt import MainWindow
from skanllm_core.session import OcrSession
app = QApplication([])
with TemporaryDirectory() as directory:
    output = Path(directory) / "wyniki"
    output.mkdir()
    session = OcrSession(output, source="gazeta.pdf")
    session.start()
    session.save(0, "gazeta.pdf", "<html>strona</html>", pages=1, complete=True)
    session.finish()
    archives = list((output / ".skanllm-archive").glob("*"))
    assert archives, "brak archiwum"

    window = MainWindow()
    with patch.object(qt, "pick_directory", return_value=[str(archives[0])]):
        window.choose_session()

    assert str(window.output_dir.text()) == str(output)
    assert window.session_ready_button.isEnabled()
    assert not window.session_resume_button.isEnabled()
    assert archives[0].name in window.session_status.text()
    window.load_session_as_ready()
    assert len(window.ready_files) == 1
    assert archives[0].is_dir(), "wczytanie archiwum nie może go usuwać"
    window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_crashed_session_can_be_restored_as_ready_ocr(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        code = """
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from PySide6.QtWidgets import QApplication, QMessageBox
from skanllm_app.qt import MainWindow
from skanllm_core.export import ExportDocument
from skanllm_core.session import OcrSession, raw_html
app = QApplication([])
with TemporaryDirectory() as directory:
    block = SimpleNamespace(label="Text", html="<p>Surowy OCR</p>", reading_order=0, bbox=[0, 0, 10, 10])
    document = ExportDocument("ksiazka.pdf", [(None, [block])])
    session = OcrSession(Path(directory), source="ksiazka.pdf")
    session.start()
    session.save(0, "ksiazka.pdf", raw_html(document), pages=1, complete=True)

    window = MainWindow()
    window.output_dir.setText(directory)
    with patch.object(window, "_ask_recovery", return_value="restore"):
        window.offer_session_recovery()

    assert len(window.ready_files) == 1, window.ready_files
    assert window.input_tabs.currentIndex() == 1
    assert window.filename.text() == "ksiazka", window.filename.text()
    assert not (Path(directory) / ".skanllm-session").exists()
    archived = list((Path(directory) / ".skanllm-archive").glob("*"))
    assert archived, "session checkpoint was deleted instead of archived"
    assert (archived[0] / "ocr-0000.html").is_file()
    window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_output_folder_is_remembered_between_sessions(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        code = """
from tempfile import TemporaryDirectory
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from skanllm_app import qt
from skanllm_app.qt import MainWindow, load_output_dir, save_output_dir
app = QApplication([])
previous = load_output_dir()
try:
    with TemporaryDirectory() as directory:
        window = MainWindow()
        with patch.object(qt, "pick_directory", return_value=[directory]):
            window.choose_output()
        assert window.output_dir.text() == directory, window.output_dir.text()
        assert load_output_dir() == directory, load_output_dir()
        window.close()
        app.processEvents()

        second = MainWindow()
        assert second.output_dir.text() == directory, second.output_dir.text()
        second.close()
        app.processEvents()
finally:
    save_output_dir(previous)
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_ready_and_cover_pickers_use_native_dialogs(self):
        from skanllm_app.qt import pick_cover, pick_ready_files
        from skanllm_core.i18n import Translator

        result = SimpleNamespace(returncode=0, stdout="/tmp/a.html\n/tmp/b.dclg\n", stderr="")
        with (
            patch("skanllm_app.qt.shutil.which", return_value="/usr/bin/zenity"),
            patch("skanllm_app.qt.subprocess.run", return_value=result) as run,
        ):
            paths = pick_ready_files(None, "/home/test", Translator("pl"))

        self.assertEqual(paths, ["/tmp/a.html", "/tmp/b.dclg"])
        command = run.call_args.args[0]
        self.assertIn("--multiple", command)
        self.assertIn("--file-filter=DocLang/HTML | *.dclg *.html *.htm", command)

        cover = SimpleNamespace(returncode=0, stdout="/tmp/cover.jpg\n", stderr="")
        with (
            patch("skanllm_app.qt.shutil.which", return_value="/usr/bin/zenity"),
            patch("skanllm_app.qt.subprocess.run", return_value=cover) as run,
        ):
            picked = pick_cover(None, "/home/test", Translator("pl"))

        self.assertEqual(picked, ["/tmp/cover.jpg"])
        self.assertIn("--file-filter=Obrazy (*.png *.jpg *.jpeg *.webp *.gif *.bmp)", run.call_args.args[0])

    def test_kdialog_is_used_when_zenity_is_missing(self):
        from skanllm_app.qt import pick_directory

        def which(name):
            return "/usr/bin/kdialog" if name == "kdialog" else None

        result = SimpleNamespace(returncode=0, stdout="/tmp/out\n", stderr="")
        with (
            patch("skanllm_app.qt.shutil.which", side_effect=which),
            patch("skanllm_app.qt.subprocess.run", return_value=result) as run,
        ):
            paths = pick_directory(None, "/home/test", "Wybierz folder")

        self.assertEqual(paths, ["/tmp/out"])
        self.assertEqual(run.call_args.args[0][0], "/usr/bin/kdialog")
        self.assertIn("--getexistingdirectory", run.call_args.args[0])

    def test_native_directory_cancel_does_not_open_qt_fallback(self):
        result = SimpleNamespace(returncode=1, stdout="", stderr="")
        with (
            patch("skanllm_app.qt.shutil.which", return_value="/usr/bin/zenity"),
            patch("skanllm_app.qt.subprocess.run", return_value=result),
            patch("skanllm_app.qt.QFileDialog.getExistingDirectory") as fallback,
        ):
            paths = pick_directory(None, "/home/test", "Wybierz folder")

        self.assertEqual(paths, [])
        fallback.assert_not_called()

    def test_main_window_builds_offscreen(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        code = """
from PySide6.QtWidgets import QApplication
from skanllm_app.qt import MainWindow
app = QApplication([])
window = MainWindow()
window.show()
app.processEvents()
from skanllm_core import __version__ as core_version
assert window.windowTitle() == f"skanLLM {core_version}"
assert window.minimumWidth() >= 760
assert window.minimumHeight() >= 680
assert app.styleSheet() != ""
assert app.property("skanllm_ux_style") is True
assert window.run_button.objectName() == ""
assert not hasattr(window, "theme_button")
assert window.format.isEnabled()
assert not window.reexport_button.isEnabled()
assert window.metadata_type.currentData() == ""
assert window.settings.flow_qwen is True
assert window.settings.webp_images is True
window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_metadata_and_simplified_settings_dialogs(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        code = """
from PySide6.QtWidgets import QApplication
from skanllm_core.export import DocumentMetadata
from skanllm_app.qt import MainWindow, MetadataDialog, SettingsDialog
app = QApplication([])
window = MainWindow()
dialog = MetadataDialog(DocumentMetadata(), window.t, window, "Domyślny tytuł")
dialog.kind.setCurrentIndex(dialog.kind.findData("book"))
dialog.title.setText("Rumo")
dialog.author.setText("Walter Moers")
dialog.year.setText("2008")
dialog.cover_file.setChecked(True)
dialog.cover_path.setText("/tmp/okladka.jpg")
metadata = dialog.metadata()
assert metadata.kind == "book"
assert metadata.title == "Rumo"
assert metadata.author == "Walter Moers"
assert metadata.cover == "file:/tmp/okladka.jpg"
dialog.cover_url.setChecked(True)
dialog.cover_link.setText("https://example.com/cover.jpg")
assert dialog.metadata().cover == "url:https://example.com/cover.jpg"
dialog.cover_page.setChecked(True)
assert dialog.metadata().cover == ""

settings = SettingsDialog(window.settings, window.t, window)
settings.engine.setCurrentIndex(settings.engine.findData("lighton"))
assert not hasattr(settings, "model")
assert not hasattr(settings, "flow_qwen")
values = settings.values()
assert values.engine == "lighton"
assert "LightOnOCR" in values.model
assert values.flow_qwen is True
assert values.flow_model == "lfm3-1.7b"
assert values.webp_images is True
assert values.export_ocr_formats is True
assert settings.export_ocr.isChecked() is True
settings.export_ocr.setChecked(False)
assert settings.values().export_ocr_formats is False
settings.export_ocr.setChecked(True)
assert values.language == "system"
settings.parallel.setValue(12)
settings.dpi.setValue(300)
settings.pandoc.setValue(200)
settings.restore_default_values()
assert settings.parallel.value() == 4
assert settings.dpi.value() == 192
assert settings.pandoc.value() == 50
window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_language_switch_translates_main_window_and_settings(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        code = """
from PySide6.QtWidgets import QApplication
from skanllm_app.qt import MainWindow, Settings, SettingsDialog
app = QApplication([])
window = MainWindow()
window.apply_settings(Settings(language="en"), save=False)
assert window.run_button.text() == "Run OCR"
assert window.inputs_group.title() == "Input documents"
dialog = SettingsDialog(window.settings, window.t, window)
assert dialog.language.currentData() == "en"
window.apply_settings(Settings(language="pl"), save=False)
assert window.run_button.text() == "Uruchom OCR"
assert window.inputs_group.title() == "Dokumenty wejściowe"
window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_single_file_auto_fills_metadata_title(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        code = """
from pathlib import Path
from tempfile import TemporaryDirectory
from PySide6.QtWidgets import QApplication
from skanllm_app.qt import MainWindow
app = QApplication([])
window = MainWindow()
with TemporaryDirectory() as directory:
    root = Path(directory)
    first = root / "Rumo i cuda w ciemnosciach.pdf"
    second = root / "Dodatek.pdf"
    first.write_bytes(b"pdf")
    second.write_bytes(b"pdf")
    window.set_files([first])
    assert window.metadata.title == "Rumo i cuda w ciemnosciach"
    assert window.filename.text() == "Rumo_i_cuda_w_ciemnosciach"
    window.set_files([first, second])
    assert window.metadata.title == ""
    assert window.filename.text() == "Rumo_i_cuda_w_ciemnosciach"
    window.set_files([second])
    assert window.metadata.title == "Dodatek"
    assert window.filename.text() == "Dodatek"
    window.filename.setText("moj-wynik")
    window.set_files([first])
    assert window.filename.text() == "moj-wynik"
window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_ready_tab_autofills_from_single_html(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", LANGUAGE="pl")
        code = """
from pathlib import Path
from tempfile import TemporaryDirectory
from PySide6.QtWidgets import QApplication
from skanllm_app.qt import MainWindow
app = QApplication([])
window = MainWindow()
assert window.input_tabs.count() == 3
assert window.inputs_help.wordWrap() is True
assert window.input_tabs.tabBar().elideMode().name == "ElideRight"
assert window.minimumSizeHint().width() < 900
window.resize(1440, 900)
window.show()
app.processEvents()
right = window.result_group.parentWidget()
assert right.width() <= int(1440 * 0.42), right.width()
assert window.run_button.isVisible() and window.reexport_button.isVisible()
window.hide()
assert window.input_tabs.tabText(0) == "Import do OCR"
assert window.input_tabs.tabText(1) == "Gotowy OCR (HTML/DocLang)"
assert window.input_tabs.tabText(2) == "Wybierz sesję"
with TemporaryDirectory() as directory:
    root = Path(directory)
    source = root / "rumo.html"
    source.write_text(
        '<!doctype html><html lang="pl"><head><title>Rumo</title>'
        '<meta name="author" content="Walter Moers">'
        '<meta name="document-type" content="book">'
        '<meta name="dcterms.issued" content="2008"></head><body>'
        '<section class="ocr-page reflow"><article class="ocr-block" data-label="Text" '
        'data-bbox="10 10 200 40"><p>Treść.</p></article></section></body></html>',
        encoding="utf-8",
    )
    window.set_ready_files([source])
    assert window.ready_list.count() == 1
    assert window.filename.text() == "Rumo"
    assert window.metadata.author == "Walter Moers"
    assert window.metadata.kind == "book"
    assert window.metadata.year == "2008"
    window.clear_ready()
    assert window.ready_list.count() == 0
window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_html_import_worker_exports_without_ocr(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        code = """
from pathlib import Path
from tempfile import TemporaryDirectory
from PySide6.QtWidgets import QApplication
from skanllm_core.export import DocumentMetadata
from skanllm_app.qt import HtmlWorker, Settings
app = QApplication([])
with TemporaryDirectory() as directory:
    root = Path(directory)
    source = root / "import.html"
    source.write_text(
        '<!doctype html><html><head><title>Import</title></head><body>'
        '<section class="ocr-page reflow"><article class="ocr-block" data-label="Text" '
        'data-bbox="10 10 200 40"><p>Treść z importu.</p></article></section></body></html>',
        encoding="utf-8",
    )
    worker = HtmlWorker(source, root, Settings(flow_qwen=False), "html", "result")
    worker.run()
    assert worker.exports
    assert (root / "export" / "result.html").exists()
    assert "Treść z importu." in (root / "export" / "result.html").read_text(encoding="utf-8")
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_doclang_import_worker_exports_without_ocr(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        code = """
from pathlib import Path
from tempfile import TemporaryDirectory
from PySide6.QtWidgets import QApplication
from skanllm_app.qt import HtmlWorker, Settings
app = QApplication([])
with TemporaryDirectory() as directory:
    root = Path(directory)
    source = root / "import.dclg"
    source.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<doclang xmlns="https://www.doclang.ai/ns/v0" version="0.8">'
        '<head><default_resolution width="1200" height="1700"/></head>'
        '<heading level="1">Part</heading>'
        '<text>Treść z DocLang.</text>'
        '</doclang>',
        encoding="utf-8",
    )
    worker = HtmlWorker(source, root, Settings(flow_qwen=False), "html", "result")
    worker.run()
    assert worker.exports
    assert (root / "export" / "result.html").exists()
    assert "Treść z DocLang." in (root / "export" / "result.html").read_text(encoding="utf-8")
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_full_worker_runs_the_shared_runner(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        code = """
from pathlib import Path
from tempfile import TemporaryDirectory
from PySide6.QtWidgets import QApplication
from skanllm_core.export import DocumentMetadata
from skanllm_app.qt import FullWorker, Settings
app = QApplication([])
with TemporaryDirectory() as directory:
    root = Path(directory)
    source = root / "import.html"
    source.write_text(
        '<!doctype html><html><head><title>Import</title></head><body>'
        '<section class="ocr-page reflow"><article class="ocr-block" data-label="Text" '
        'data-bbox="10 10 200 40"><p>Treść przez runner.</p></article></section></body></html>',
        encoding="utf-8",
    )
    worker = FullWorker(
        [], [source], None, root, Settings(flow_qwen=False, fix_flow=False),
        "html", "result", False, DocumentMetadata(title="Import"),
    )
    worker.run()
    assert worker.documents, "runner did not keep the imported document"
    assert (root / "export" / "result.html").exists()
    assert "Treść przez runner." in (root / "export" / "result.html").read_text(encoding="utf-8")
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_close_warns_when_result_is_not_saved(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        code = """
from unittest.mock import patch
from PySide6.QtWidgets import QApplication, QMessageBox
from skanllm_core.export import ExportDocument
from skanllm_app.qt import MainWindow
app = QApplication([])
window = MainWindow()
window.last_export_documents = [ExportDocument("scan.pdf", [], markdown_pages=["text"])]
window.output_paths = []
class Event:
    def __init__(self): self.rejected = False
    def ignore(self): self.rejected = True
    def accept(self): pass
event = Event()
with patch("skanllm_app.qt.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
    window.closeEvent(event)
assert event.rejected
window.last_export_documents = []
window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_reexport_uses_retained_result_and_current_format(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        code = """
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from skanllm_core.export import ExportDocument
from skanllm_app.qt import MainWindow
app = QApplication([])
window = MainWindow()
with TemporaryDirectory() as directory:
    root = Path(directory)
    documents = [ExportDocument("scan.pdf", [], markdown_pages=["Rozpoznany tekst."])]
    window.last_export_documents = documents
    window.last_names = ["scan"]
    window.reexport_button.setEnabled(True)
    window.run_task(lambda: None)
    assert not window.reexport_button.isEnabled()
    assert window.task_worker.wait(1000)
    app.processEvents()
    assert window.reexport_button.isEnabled()
    window.output_dir.setText(directory)
    window.filename.setText("polaczony")
    window.format.setCurrentIndex(window.format.findData("markdown"))
    paths = window.export_again()
    assert paths == [root / "export" / "polaczony.md"]
    assert "Rozpoznany tekst." in paths[0].read_text(encoding="utf-8")

    window.format.setCurrentIndex(window.format.findData("html"))
    target = root / "export" / "polaczony.html"
    with patch("skanllm_app.qt.export_bundle", return_value=target) as export:
        assert window.export_again() == [target]
    assert export.call_args.args[0] is documents
    assert export.call_args.args[1:4] == (root, "html", "polaczony")

    window.batch.setChecked(True)
    window.format.setCurrentIndex(window.format.findData("markdown"))
    assert window.export_again() == [root / "export" / "scan.md"]
    window.output_paths = [root / "export" / "scan.md"]

    window.batch.setChecked(False)
    window.format.setCurrentIndex(window.format.findData("pdf"))
    assert window.export_help.text() == window.t("main.export_pdf_help")
    pdf_target = root / "export" / "polaczony.pdf"
    with patch("skanllm_app.qt.export_bundle", return_value=pdf_target) as export:
        assert window.export_again() == [pdf_target]
    assert export.call_args.args[1:4] == (root, "pdf", "polaczony")
    from skanllm_core.i18n import Translator
    window.t = Translator("en")
    window.retranslate_ui()
    assert window.format.itemText(window.format.findData("pdf")) == window.t("main.format_pdf")
    assert window.export_help.text() == window.t("main.export_pdf_help")
window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()

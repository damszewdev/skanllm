import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from skanllm.qt import MainWindow, Settings, collect_files, load_settings, pick_directory, pick_files, save_settings, settings_summary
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
            with patch("skanllm.qt.QSettings", return_value=store):
                save_settings(settings)
                loaded = load_settings()

            self.assertEqual(loaded, settings)
            summary = settings_summary(settings)
            self.assertIn("LightOnOCR 3 Q4_K_M", summary)
            self.assertIn("grounding", summary)
            self.assertIn("MTP", summary)
            self.assertIn("fix-flow", summary)
            self.assertIn("Qwen3.5-9B", summary)
            self.assertIn("WebP", summary)

    def test_native_picker_uses_zenity_and_preserves_paths(self):
        result = SimpleNamespace(returncode=0, stdout="/tmp/a.pdf\n/tmp/b.png\n", stderr="")
        with (
            patch("skanllm.qt.shutil.which", return_value="/usr/bin/zenity"),
            patch("skanllm.qt.subprocess.run", return_value=result) as run,
        ):
            paths = pick_files(None, "/home/test")

        self.assertEqual(paths, ["/tmp/a.pdf", "/tmp/b.png"])
        command = run.call_args.args[0]
        self.assertIn("--multiple", command)
        self.assertIn("--separator", command)
        self.assertIn("--file-selection", command)

    def test_native_directory_cancel_does_not_open_qt_fallback(self):
        result = SimpleNamespace(returncode=1, stdout="", stderr="")
        with (
            patch("skanllm.qt.shutil.which", return_value="/usr/bin/zenity"),
            patch("skanllm.qt.subprocess.run", return_value=result),
            patch("skanllm.qt.QFileDialog.getExistingDirectory") as fallback,
        ):
            paths = pick_directory(None, "/home/test", "Wybierz folder")

        self.assertEqual(paths, [])
        fallback.assert_not_called()

    def test_main_window_builds_offscreen(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        code = """
from PySide6.QtWidgets import QApplication
from skanllm.qt import MainWindow
from unittest.mock import patch
app = QApplication([])
with patch.object(MainWindow, "check_health", lambda self, *args: None):
    window = MainWindow()
window.show()
app.processEvents()
assert window.windowTitle() == "skanllm"
assert window.minimumWidth() >= 760
assert window.minimumHeight() >= 680
assert app.styleSheet() == ""
assert window.run_button.objectName() == ""
assert not hasattr(window, "theme_button")
assert window.format.isEnabled()
assert not window.reexport_button.isEnabled()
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
from skanllm.export import ExportDocument
from skanllm.qt import MainWindow
app = QApplication([])
with patch.object(MainWindow, "check_health", lambda self, *args: None):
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
    assert paths == [root / "polaczony.md"]
    assert "Rozpoznany tekst." in paths[0].read_text(encoding="utf-8")

    window.format.setCurrentIndex(window.format.findData("html"))
    target = root / "polaczony.html"
    with patch("skanllm.qt.export_documents", return_value=target) as export:
        assert window.export_again() == [target]
    assert export.call_args.args[0] is documents
    assert export.call_args.args[1:4] == (root, "html", "polaczony")

    window.batch.setChecked(True)
    window.format.setCurrentIndex(window.format.findData("markdown"))
    assert window.export_again() == [root / "scan.md"]
window.close()
app.processEvents()
"""
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()

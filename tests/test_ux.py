import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
UX_DOC = ROOT / "docs" / "UX.md"


class UxGuardTests(unittest.TestCase):
    def test_laws_of_ux_are_documented(self):
        text = UX_DOC.read_text(encoding="utf-8")
        for law in (
            "Aesthetic-Usability Effect",
            "Hick's Law",
            "Chunking",
            "Law of Common Region",
            "Von Restorff Effect",
            "Fitts's Law",
            "Goal-Gradient Effect",
            "Jakob's Law",
            "Paradox of the Active User",
            "Doherty Threshold",
            "Tesler's Law",
        ):
            self.assertIn(law, text)
        self.assertIn("https://lawsofux.com/", text)

    def test_desktop_ux_contract_is_applied(self):
        with tempfile.TemporaryDirectory() as config:
            environment = dict(
                os.environ,
                QT_QPA_PLATFORM="offscreen",
                XDG_CONFIG_HOME=config,
                SKANLLM_NO_RECOVERY="1",
                SKANLLM_NO_SETUP="1",
            )
            code = """
from PySide6.QtWidgets import QApplication, QGroupBox
from skanllm_app.qt import (
    FirstRunDialog,
    MainWindow,
    SettingsDialog,
    UX_STYLESHEET,
    install_ux_style,
)
app = QApplication([])
window = MainWindow()
install_ux_style(app)
assert app.styleSheet() == UX_STYLESHEET
assert app.property("skanllm_ux_style") is True
assert window.run_all_button.objectName() == "primary-action"
assert window.files_button.shortcut().toString() == "Ctrl+O"
assert window.run_all_button.shortcut().toString() == "Ctrl+Return"
assert window.settings_button.shortcut().toString() == "Ctrl+,"
assert "primary-action" in UX_STYLESHEET
assert "stage-status" in UX_STYLESHEET
window.set_stage_status("Gotowe", "ok")
assert window.stage_status.property("tone") == "ok"

settings = SettingsDialog(window.settings, window.t, window)
titles = [group.title() for group in settings.findChildren(QGroupBox)]
for expected in (
    window.t("settings.group_ocr"),
    window.t("settings.group_editor"),
    window.t("settings.group_output"),
):
    assert expected in titles, titles
assert settings.save_button.objectName() == "primary-action"
assert settings.engine.toolTip() == window.t("settings.note")
assert settings.editor_model.toolTip() == window.t("settings.editor_help")

setup = FirstRunDialog(window.settings, window.t, window)
assert setup.save_button.objectName() == "primary-action"
assert setup.ocr_recommendation.objectName() == "recommendation"
assert setup.editor_recommendation.objectName() == "recommendation"
window.close()
app.processEvents()
"""
            result = subprocess.run(
                [sys.executable, "-c", code], env=environment, capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()

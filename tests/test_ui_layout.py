"""Layout guards: nothing clipped, and every file picker goes through the native dialog.

These tests are cheap and exist because the cover dialog and a tabbed panel both
shipped with clipped controls. Dialog bodies now scroll, so the geometry probe
checks two things: at the size a dialog opens with, no control may be clipped, and
at a cramped size nothing may overflow horizontally. The source probe keeps new
pickers on the zenity/kdialog/Qt helper instead of calling QFileDialog directly.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QT_SOURCE = ROOT / "packages/skanllm-app/src/skanllm_app/qt.py"

LAYOUT_PROBE = """
from PySide6.QtWidgets import QApplication, QAbstractButton, QComboBox, QLabel, QLineEdit, QScrollArea, QWidget
from skanllm_app.qt import FirstRunDialog, Fixes, FixesDialog, MainWindow, MetadataDialog, ModelManagerDialog, SettingsDialog
from skanllm_core.export import DocumentMetadata
from skanllm_core.i18n import Translator

app = QApplication([])

LONG_COVER = "file:/home/user/" + "bardzo-dluga-sciezka-do-okladki/" * 6 + "okladka-finalna.png"


def clipped(widget):
    if not widget.isVisible():
        return False
    region = widget.visibleRegion().boundingRect()
    return not region.isEmpty() and (
        region.width() + 1 < widget.width() or region.height() + 1 < widget.height()
    )


def overflows_horizontally(widget, window):
    if not widget.isVisible():
        return False
    left = widget.mapTo(window, widget.rect().topLeft()).x()
    return left < -1 or left + widget.width() > window.width() + 1


def audit(name, window, sizes, check_vertical=True):
    problems = []
    for width, height in sizes:
        window.resize(width, height)
        window.show()
        app.processEvents()
        for widget in window.findChildren(QWidget):
            label = getattr(widget, "text", lambda: "")() or ""
            if overflows_horizontally(widget, window):
                problems.append(f"{name} {width}x{height}: {type(widget).__name__} {label[:30]!r} overflows")
            if not isinstance(widget, (QAbstractButton, QComboBox, QLineEdit)):
                if isinstance(widget, QLabel) and not widget.wordWrap():
                    if widget.isVisible() and widget.minimumSizeHint().width() > widget.width() + 1:
                        problems.append(f"{name} {width}x{height}: label overflows {widget.text()[:30]!r}")
                continue
            if check_vertical and clipped(widget):
                problems.append(f"{name} {width}x{height}: clipped {type(widget).__name__} {label[:30]!r}")
        window.hide()
    return problems


translator = Translator("pl")
window = MainWindow()
problems = audit("main-pl", window, [(980, 680), (1440, 900)])
window.t = Translator("en")
window.retranslate_ui()
problems += audit("main-en", window, [(980, 680), (1440, 900)])

dialogs = [
    ("metadata", MetadataDialog(DocumentMetadata(cover=LONG_COVER), translator, window)),
    ("settings", SettingsDialog(window.settings, translator, window)),
    ("setup", FirstRunDialog(window.settings, translator, window)),
    ("fixes", FixesDialog(Fixes(), translator, window)),
    ("models", ModelManagerDialog(translator, window)),
]
for name, dialog in dialogs:
    dialog.show()
    app.processEvents()
    problems += audit(name, dialog, [(dialog.width(), dialog.height())])
    problems += audit(name + "-cramped", dialog, [(dialog.minimumWidth(), 360)], check_vertical=False)
    if dialog.findChild(QScrollArea) is None:
        problems.append(f"{name}: missing scroll body")
    dialog.close()

window.close()
app.processEvents()
if problems:
    raise SystemExit("\\n".join(problems))
"""


class LayoutGuardTests(unittest.TestCase):
    def test_no_control_is_clipped_at_supported_sizes(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        result = subprocess.run(
            [sys.executable, "-c", LAYOUT_PROBE],
            env=environment,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class PickerGuardTests(unittest.TestCase):
    def test_qt_dialogs_are_only_used_inside_picker_helpers(self):
        tree = ast.parse(QT_SOURCE.read_text(encoding="utf-8"))
        parents: dict[ast.AST, ast.AST] = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                parents[child] = node
        offenders = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if not isinstance(node.func.value, ast.Name) or node.func.value.id != "QFileDialog":
                continue
            if not node.func.attr.startswith("get"):
                continue
            scope = node
            outermost = None
            while scope in parents:
                scope = parents[scope]
                if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    outermost = scope
            name = getattr(outermost, "name", "")
            if not name.startswith("pick_"):
                offenders.append(f"{name or '<module>'}:{node.lineno} {node.func.attr}")
        self.assertEqual(offenders, [])

    def test_every_picker_uses_the_native_helper(self):
        tree = ast.parse(QT_SOURCE.read_text(encoding="utf-8"))
        helpers = [
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name.startswith("pick_")
        ]
        self.assertTrue(helpers)
        for helper in helpers:
            called = {
                node.func.id
                for node in ast.walk(helper)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            }
            self.assertIn("_native_picker", called, helper.name)


if __name__ == "__main__":
    unittest.main()

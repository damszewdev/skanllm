import json
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class SplitPackagingTests(unittest.TestCase):
    def test_backend_manifest_is_minimal_and_owns_the_cli(self):
        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        project = data["project"]
        self.assertEqual(project["name"], "skanllm")
        self.assertNotIn("desktop", project.get("optional-dependencies", {}))
        self.assertNotIn("PySide6_Essentials", " ".join(project.get("dependencies", [])))
        self.assertEqual(project["scripts"]["skanllm"], "skanllm_cli.cli:main")
        self.assertNotIn("skanllm-desktop", project["scripts"])
        self.assertIn("skanllm_cli", data["tool"]["setuptools"]["packages"])
        self.assertNotIn("skanllm_app", data["tool"]["setuptools"]["packages"])

    def test_qt_frontend_is_a_separate_package(self):
        backend = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        qt = tomllib.loads((ROOT / "packages/skanllm-qt/pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(qt["project"]["name"], "skanllm-qt")
        self.assertEqual(qt["project"]["version"], backend["project"]["version"])
        self.assertEqual(qt["project"]["scripts"]["skanllm-qt"], "skanllm_qt.qt:main")
        self.assertTrue(any(item.startswith("skanllm") for item in qt["project"]["dependencies"]))
        self.assertTrue(any(item.startswith("PySide6") for item in qt["project"]["dependencies"]))
        self.assertTrue((ROOT / "packages/skanllm-qt/src/skanllm_qt/qt.py").is_file())

    def test_nativeshell_frontend_drives_backend_and_keeps_display_name(self):
        app = ROOT / "packages/skanllm-nativeshell"
        manifest = json.loads((app / "nsh.json").read_text(encoding="utf-8"))
        source = (app / "App.tsx").read_text(encoding="utf-8")
        desktop = (ROOT / "desktop/skanllm.desktop").read_text(encoding="utf-8")
        self.assertEqual(manifest["name"], "skanLLM")
        self.assertIn('process.spawn("skanllm"', source)
        self.assertIn("PDF z warstwą OCR", source)
        self.assertIn("Name=skanLLM", desktop)
        self.assertIn("Exec=skanllm-qt", desktop)
        self.assertTrue((app / "skanllm-nativeshell").is_file())
        self.assertTrue((ROOT / "scripts/package_nativeshell.sh").is_file())


if __name__ == "__main__":
    unittest.main()

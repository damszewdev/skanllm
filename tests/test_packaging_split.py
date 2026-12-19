import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class BackendPackagingTests(unittest.TestCase):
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

    def test_backend_repo_does_not_bundle_frontends(self):
        self.assertFalse((ROOT / "packages/skanllm-qt").exists())
        self.assertFalse((ROOT / "packages/skanllm-nativeshell").exists())
        self.assertFalse((ROOT / "desktop").exists())
        self.assertFalse((ROOT / "packaging").exists())


if __name__ == "__main__":
    unittest.main()

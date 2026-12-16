import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import skanllm_core.pipeline as pipeline
from skanllm_core import catalog, engines
from skanllm_core.config import RunConfig
from skanllm_core.engines import pleias
from skanllm_core.engines.base import FileContext
from skanllm_core.errors import PipelinePaused


class FakePleiasOCR:
    def __init__(self):
        self.calls = []

    def predict_image(self, gray, page_id):
        self.calls.append((gray.shape, str(gray.dtype), int(gray.min()), page_id))
        return {"markdown": f"# Strona {len(self.calls)}\n\nTreść {len(self.calls)}.", "json": {}}


def make_context(runtime, *, suffix=".pdf", path=None, dpi=192, should_pause=None):
    events = []
    reports = []
    ctx = FileContext(
        name="skan.pdf" if suffix == ".pdf" else "skan.png",
        path=path or Path("skan.pdf"),
        index=0,
        config=RunConfig(engine="pleias", parallel=2, dpi=dpi, auto_edit=False, auto_export=False),
        runtime=runtime,
        session=None,
        progress=events.append,
        report=lambda *args: reports.append(args),
        check_cancel=lambda: None,
        should_pause=should_pause or (lambda: False),
        ensure_server=lambda **_kwargs: False,
        pages_dir=None,
        render_dpi=dpi,
    )
    return ctx, events, reports


class PleiasAdapterTests(unittest.TestCase):
    def test_capabilities_and_registry(self):
        for name, label, repo, size_mb in (
            ("pleias", "Pleias-OCR", pleias.PLEIAS_REPO, 110),
            ("pleias-extended", "Pleias-OCR-Extended", pleias.PLEIAS_EXTENDED_REPO, 233),
        ):
            adapter = engines.get(name)
            self.assertEqual(adapter.label, label)
            self.assertEqual(adapter.default_model, repo)
            self.assertEqual(adapter.reference, repo)
            self.assertEqual(adapter.size_mb, size_mb)
            self.assertEqual(adapter.mode, "local")
            self.assertFalse(adapter.needs_server)
            self.assertFalse(adapter.supports_grounding)
            self.assertTrue(adapter.catalog)
            self.assertTrue(adapter.manageable)

    def test_extended_downloads_music_files_but_not_engram_or_torch(self):
        base = engines.get("pleias")
        extended = engines.get("pleias-extended")
        self.assertIn("pleias_ocr/*", base.patterns)
        self.assertIn("onnx/*", base.patterns)
        self.assertNotIn("onnx_music/*", base.patterns)
        self.assertIn("onnx_music/*", extended.patterns)
        for patterns in (base.patterns, extended.patterns):
            self.assertFalse(any("torch" in pattern or "engram" in pattern for pattern in patterns))
        self.assertEqual(base.ignored_patterns, ())
        self.assertTrue(any("engram" in pattern for pattern in extended.ignored_patterns))
        self.assertNotEqual(base.revision, extended.revision)
        self.assertNotEqual(base.dir_name, extended.dir_name)

    def test_catalog_includes_both_repos_and_resolves_names(self):
        with patch.object(pleias, "_models_installed", return_value=False):
            entries = {entry["reference"]: entry for entry in catalog.catalog_entries({})}
        for repo in (pleias.PLEIAS_REPO, pleias.PLEIAS_EXTENDED_REPO):
            self.assertIn(repo, entries)
            self.assertEqual(entries[repo]["role"], "ocr")
            self.assertFalse(entries[repo]["installed"])
        self.assertIs(catalog.resolve_model("pleias"), engines.get("pleias"))
        self.assertIs(catalog.resolve_model("pleias-ocr"), engines.get("pleias"))
        self.assertIs(catalog.resolve_model("pleias-extended"), engines.get("pleias-extended"))
        self.assertIs(catalog.resolve_model(pleias.PLEIAS_EXTENDED_REPO), engines.get("pleias-extended"))


class PleiasModelManagementTests(unittest.TestCase):
    def test_install_downloads_pinned_bundle_marks_it_complete_and_removes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = engines.get("pleias-extended")
            messages = []
            downloads = []

            def fake_download(repo_id, revision, target, patterns, ignore_patterns=()):
                downloads.append((repo_id, revision, target, patterns, ignore_patterns))
                (target / "onnx").mkdir(parents=True, exist_ok=True)
                (target / "onnx" / "manifest.json").write_text("{}", encoding="utf-8")
                (target / "pleias_ocr").mkdir(parents=True, exist_ok=True)
                (target / "pleias_ocr" / "__init__.py").write_text("", encoding="utf-8")

            with (
                patch.object(pleias, "PLEIAS_MODELS_DIR", root),
                patch.object(pleias, "_runtime_available", return_value=True),
                patch.object(pleias, "_download_bundle", side_effect=fake_download),
            ):
                adapter.install(messages.append)
                state = adapter.status()
                self.assertTrue(state["installed"])
                self.assertTrue(state["models"])
                self.assertEqual((root / adapter.dir_name / ".complete").read_text(encoding="utf-8"), adapter.revision)
                self.assertEqual(downloads[0][0], pleias.PLEIAS_EXTENDED_REPO)
                self.assertEqual(downloads[0][1], pleias.PLEIAS_EXTENDED_REVISION)
                self.assertIn("onnx_music/*", downloads[0][3])
                self.assertIn("onnx/engram_v2_31lang/*", downloads[0][4])
                self.assertEqual(len(messages), 2)
                self.assertIn("Pleias-OCR-Extended", messages[0])

                adapter.install(messages.append)
                self.assertEqual(len(downloads), 1)

                adapter.remove()
                self.assertFalse((root / adapter.dir_name).exists())
                self.assertFalse(adapter.status()["installed"])

    def test_install_requires_onnx_runtime_and_checks_download_result(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = engines.get("pleias")
            with (
                patch.object(pleias, "PLEIAS_MODELS_DIR", Path(directory)),
                patch.object(pleias, "_runtime_available", return_value=False),
            ):
                with self.assertRaisesRegex(RuntimeError, "ONNX Runtime"):
                    adapter.install()
            with (
                patch.object(pleias, "PLEIAS_MODELS_DIR", Path(directory)),
                patch.object(pleias, "_runtime_available", return_value=True),
                patch.object(pleias, "_download_bundle"),
            ):
                with self.assertRaisesRegex(RuntimeError, "Nie znaleziono plików modelu"):
                    adapter.install()

    def test_download_uses_huggingface_hub_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("huggingface_hub.snapshot_download") as download:
                pleias._download_bundle(
                    pleias.PLEIAS_EXTENDED_REPO,
                    pleias.PLEIAS_EXTENDED_REVISION,
                    Path(directory),
                    pleias._EXTENDED_PATTERNS,
                    pleias._EXTENDED_IGNORE,
                )
            kwargs = download.call_args.kwargs
            self.assertEqual(kwargs["repo_id"], pleias.PLEIAS_EXTENDED_REPO)
            self.assertEqual(kwargs["revision"], pleias.PLEIAS_EXTENDED_REVISION)
            self.assertEqual(kwargs["local_dir"], directory)
            self.assertEqual(kwargs["allow_patterns"], list(pleias._EXTENDED_PATTERNS))
            self.assertEqual(kwargs["ignore_patterns"], list(pleias._EXTENDED_IGNORE))

    def test_doctor_line_explains_missing_runtime_or_models(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = engines.get("pleias")
            with (
                patch.object(pleias, "PLEIAS_MODELS_DIR", Path(directory)),
                patch.object(pleias, "_runtime_available", return_value=False),
            ):
                self.assertIn("brak ONNX Runtime", adapter.doctor_line())
            with (
                patch.object(pleias, "PLEIAS_MODELS_DIR", Path(directory)),
                patch.object(pleias, "_runtime_available", return_value=True),
            ):
                self.assertIn("brak modeli", adapter.doctor_line())


class PleiasRecognitionTests(unittest.TestCase):
    def test_pdf_pages_are_loaded_in_chunks_reported_and_joined(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fake = FakePleiasOCR()
            runtime = pleias.PleiasRuntime(root, 2)
            runtime._ocr = fake
            ctx, events, reports = make_context(runtime, path=root / "skan.pdf")
            page_loads = []

            def fake_load(path, dpi, page_range=None):
                page_loads.append(list(page_range or []))
                return [Image.new("RGB", (80, 120), "white") for _ in page_range]

            with (
                patch.object(pleias, "page_count", return_value=5),
                patch.object(pleias, "load_pages", side_effect=fake_load),
            ):
                markdown, export_doc = pleias.PleiasEngine().recognize_file(ctx)

            self.assertEqual(page_loads, [[0, 1], [2, 3], [4]])
            self.assertEqual(len(fake.calls), 5)
            self.assertTrue(all(call[1] == "uint8" and call[2] == 255 for call in fake.calls))
            self.assertEqual(fake.calls[0][3], "skan-0001")
            self.assertEqual(export_doc.markdown_pages, [f"# Strona {n}\n\nTreść {n}." for n in range(1, 6)])
            self.assertIn("Treść 1.", markdown)
            self.assertIn("Treść 5.", markdown)
            self.assertIsNotNone(export_doc.cover)
            self.assertEqual(export_doc.source, root / "skan.pdf")
            self.assertEqual(events, [{"type": "file-pages", "index": 0, "name": "skan.pdf", "pages": 5}])
            self.assertEqual([report[0] for report in reports], [1, 2, 3, 4, 5])
            self.assertTrue(all(report[1] == 5 for report in reports))

    def test_image_uses_single_page_and_pause_is_honored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fake = FakePleiasOCR()
            runtime = pleias.PleiasRuntime(root, 1)
            runtime._ocr = fake
            ctx, events, reports = make_context(runtime, suffix=".png", path=root / "skan.png")
            with patch.object(pleias, "load_pages", return_value=[Image.new("RGB", (40, 60), "white")]):
                markdown, export_doc = pleias.PleiasEngine().recognize_file(ctx)
            self.assertIn("Treść 1.", markdown)
            self.assertEqual(export_doc.pdf_toc, None)
            self.assertEqual(events[0]["pages"], 1)
            self.assertEqual([report[0] for report in reports], [1])

            ctx, _events, _reports = make_context(runtime, suffix=".png", path=root / "skan.png", should_pause=lambda: True)
            with patch.object(pleias, "load_pages", return_value=[Image.new("RGB", (40, 60), "white")]):
                with self.assertRaises(PipelinePaused):
                    pleias.PleiasEngine().recognize_file(ctx)

    def test_load_ocr_fails_clearly_without_models(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RuntimeError, "nie jest zainstalowany"):
                pleias._load_ocr(Path(directory), 2)

    def test_pipeline_runs_pleias_engine_with_a_local_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fake = FakePleiasOCR()
            with (
                patch("skanllm_core.engines.pleias._load_ocr", return_value=fake),
                patch("skanllm_core.engines.pleias.load_pages", return_value=[Image.new("RGB", (60, 80), "white")]),
            ):
                payload = pipeline._ocr_uploads(
                    RunConfig(output_dir=root, filename="pleias", engine="pleias", parallel=1),
                    [("pleias.png", b"fake-image")],
                )
            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertIn("Treść 1.", (root / "export" / "pleias.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

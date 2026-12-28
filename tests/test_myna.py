import hashlib
import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from PIL import Image

from skanllm_core import catalog, engines
from skanllm_core.config import RunConfig
from skanllm_core.engines import myna
from skanllm_core.engines.base import FileContext
from skanllm_core.errors import PipelinePaused
from skanllm_core.export import ExportDocument


class FakeConverter:
    def __init__(self, pages=1):
        self.pages = pages
        self.calls = []
        self._counter = 0

    def convert(self, path, **_kwargs):
        self.calls.append(str(path))
        for _ in range(self.pages):
            self._counter += 1
            yield self._counter - 1, SimpleNamespace(
                markdown=f"# Strona {self._counter}\n\nTreść {self._counter}."
            )


class FakeResponse:
    def __init__(self, payload):
        self._stream = io.BytesIO(payload)
        self.headers = {"Content-Length": str(len(payload))}

    def read(self, size=-1):
        return self._stream.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def make_context(runtime, *, name="skan.pdf", path=None, suffix=".pdf", dpi=192, should_pause=None):
    events = []
    reports = []
    ctx = FileContext(
        name=name,
        path=path or Path(name),
        index=0,
        config=RunConfig(engine="myna", parallel=2, dpi=dpi, auto_edit=False, auto_export=False),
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


class MynaAdapterTests(unittest.TestCase):
    def test_capabilities_and_catalog_registration(self):
        adapter = engines.get("myna")
        self.assertEqual(adapter.key, "myna")
        self.assertEqual(adapter.label, "Myna OCR 1.1.0")
        self.assertIn("1.1.0", adapter.settings_label)
        self.assertEqual(adapter.default_model, myna.MYNA_REPO)
        self.assertEqual(adapter.reference, myna.MYNA_REPO)
        self.assertEqual(set(adapter.aliases), {"myna", "myna-ocr", myna.MYNA_REPO})
        self.assertEqual(adapter.mode, "local")
        self.assertFalse(adapter.needs_server)
        self.assertFalse(adapter.supports_grounding)
        self.assertFalse(adapter.uses_parallel)
        self.assertFalse(adapter.uses_dpi)
        self.assertTrue(adapter.repairs_missed)
        self.assertTrue(adapter.catalog)
        self.assertTrue(adapter.manageable)
        self.assertIs(catalog.resolve_model("myna"), adapter)
        self.assertIs(catalog.resolve_model("myna-ocr"), adapter)
        self.assertIs(catalog.resolve_model(myna.MYNA_REPO), adapter)

    def test_status_install_and_remove_delegate(self):
        adapter = engines.get("myna")
        with patch.object(myna, "status", return_value={"installed": False, "size": "~70 MB"}):
            self.assertEqual(adapter.status()["size"], "~70 MB")
        with patch.object(myna, "install_models") as install:
            adapter.install(lambda text: None)
        install.assert_called_once()
        with patch.object(myna, "remove_all") as remove:
            adapter.remove()
        remove.assert_called_once()

    def test_doctor_line_explains_missing_parts(self):
        adapter = engines.get("myna")
        with patch.object(myna.onnx_runtime, "available", return_value=False):
            self.assertIn("brak ONNX Runtime", adapter.doctor_line())
        with (
            patch.object(myna.onnx_runtime, "available", return_value=True),
            patch.object(myna, "package_available", return_value=False),
        ):
            self.assertIn("brak pakietu myna-ocr", adapter.doctor_line())
        with (
            patch.object(myna.onnx_runtime, "available", return_value=True),
            patch.object(myna, "package_available", return_value=True),
            patch.object(myna, "models_installed", return_value=False),
        ):
            self.assertIn("brak modeli", adapter.doctor_line())
        with (
            patch.object(myna.onnx_runtime, "available", return_value=True),
            patch.object(myna.onnx_runtime, "version", return_value="1.26.0"),
            patch.object(myna, "package_available", return_value=True),
            patch.object(myna, "models_installed", return_value=True),
        ):
            self.assertEqual(adapter.doctor_line(), "Myna OCR 1.1.0: gotowy (ONNX Runtime 1.26.0)")


class MynaModelManagementTests(unittest.TestCase):
    def test_install_runtime_downloads_pinned_wheel_and_extracts_it(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("myna_ocr/__init__.py", "__version__ = '1.1.0'\n")
            archive.writestr("myna_ocr/pipeline.py", "# runtime\n")
        payload = buffer.getvalue()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime_root = root / "runtimes"
            runtime_dir = runtime_root / "myna-ocr-1.1.0"
            messages = []
            with (
                patch.object(myna, "RUNTIME_ROOT", runtime_root),
                patch.object(myna, "RUNTIME_DIR", runtime_dir),
                patch.object(myna.importlib.util, "find_spec", return_value=None),
                patch.object(myna, "MYNA_WHEEL_SHA256", hashlib.sha256(payload).hexdigest()),
                patch.object(myna, "urlopen", return_value=FakeResponse(payload)) as open_url,
            ):
                result = myna.install_runtime(messages.append)
                self.assertEqual(result, runtime_dir)
                self.assertTrue(myna.runtime_installed())
                self.assertTrue(myna.package_available())
                self.assertTrue((runtime_dir / "myna_ocr" / "__init__.py").is_file())
                self.assertEqual((runtime_dir / ".complete").read_text(encoding="utf-8"), "1.1.0")
                self.assertTrue(messages)
                self.assertIn("Pobieram pakiet myna-ocr", messages[0])
                self.assertEqual(open_url.call_count, 1)

                result_again = myna.install_runtime(messages.append)
                self.assertEqual(result_again, runtime_dir)
                self.assertEqual(open_url.call_count, 1)

    def test_install_models_requires_onnx_runtime_downloads_pinned_bundle_and_removes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model_root = root / "models" / "myna-ocr"
            runtime_dir = root / "runtimes" / "myna-ocr-1.1.0"
            messages = []
            downloads = []

            def fake_download(target, progress=None):
                downloads.append(target)
                self.assertTrue(myna._bundle_present(model_root) is False)
                target.mkdir(parents=True, exist_ok=True)
                (target / "det.onnx").write_bytes(b"det")
                (target / "rec_topk.onnx").write_bytes(b"rec")
                (target / "meta.json").write_text("{}", encoding="utf-8")

            with (
                patch.object(myna, "MODEL_ROOT", model_root),
                patch.object(myna, "RUNTIME_DIR", runtime_dir),
                patch.object(myna.onnx_runtime, "available", return_value=False),
                patch.object(myna, "install_runtime") as install_runtime,
            ):
                with self.assertRaisesRegex(RuntimeError, "ONNX Runtime"):
                    myna.install_models()
                install_runtime.assert_not_called()

            with (
                patch.object(myna, "MODEL_ROOT", model_root),
                patch.object(myna, "RUNTIME_DIR", runtime_dir),
                patch.object(myna.onnx_runtime, "available", return_value=True),
                patch.object(myna, "install_runtime") as install_runtime,
                patch.object(myna, "_download_bundle", side_effect=fake_download),
            ):
                myna.install_models(messages.append)
                self.assertEqual(downloads, [model_root])
                self.assertTrue(myna.models_installed())
                self.assertEqual((model_root / ".complete").read_text(encoding="utf-8"), myna.MYNA_REVISION)
                self.assertTrue(any("Myna OCR 1.1.0" in message for message in messages))
                self.assertEqual(install_runtime.call_count, 1)

                myna.install_models(messages.append)
                self.assertEqual(len(downloads), 1)
                self.assertEqual(install_runtime.call_count, 2)

                myna.remove_all()
                self.assertFalse(model_root.exists())
                self.assertFalse(runtime_dir.exists())

    def test_remove_all_removes_both_directories(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model_root = root / "models"
            runtime_dir = root / "runtime"
            model_root.mkdir()
            runtime_dir.mkdir()
            with (
                patch.object(myna, "MODEL_ROOT", model_root),
                patch.object(myna, "RUNTIME_DIR", runtime_dir),
            ):
                myna.remove_all()
            self.assertFalse(model_root.exists())
            self.assertFalse(runtime_dir.exists())

    def test_download_bundle_uses_pinned_huggingface_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("huggingface_hub.snapshot_download") as download:
                myna._download_bundle(Path(directory))
            kwargs = download.call_args.kwargs
            self.assertEqual(kwargs["repo_id"], myna.MYNA_REPO)
            self.assertEqual(kwargs["revision"], myna.MYNA_REVISION)
            self.assertEqual(kwargs["local_dir"], directory)
            for pattern in ("*.onnx", "*.json", "*.npz", "*.npy", "*.marisa"):
                self.assertIn(pattern, kwargs["allow_patterns"])

    def test_load_converter_checks_models_runtime_and_package(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(RuntimeError, "nie jest zainstalowany"):
                myna._load_converter(root, 2)
            (root / "det.onnx").write_bytes(b"det")
            (root / "rec_topk.onnx").write_bytes(b"rec")
            (root / "meta.json").write_text("{}", encoding="utf-8")
            (root / ".complete").write_text(myna.MYNA_REVISION, encoding="utf-8")
            with patch.object(myna.onnx_runtime, "available", return_value=False):
                with self.assertRaisesRegex(RuntimeError, "ONNX Runtime"):
                    myna._load_converter(root, 2)
            with (
                patch.object(myna.onnx_runtime, "available", return_value=True),
                patch.object(myna, "package_available", return_value=False),
                patch.object(myna, "runtime_installed", return_value=False),
            ):
                with self.assertRaisesRegex(RuntimeError, "myna-ocr"):
                    myna._load_converter(root, 2)

            created = []

            class FakeConverterClass:
                def __init__(self, model_dir, threads=1):
                    created.append((model_dir, threads))

            fake_module = ModuleType("myna_ocr")
            fake_module.Converter = FakeConverterClass
            with (
                patch.object(myna.onnx_runtime, "available", return_value=True),
                patch.object(myna.onnx_runtime, "ensure_onnxruntime") as ensure,
                patch.object(myna, "package_available", return_value=True),
                patch.object(myna, "runtime_installed", return_value=False),
                patch.dict(sys.modules, {"myna_ocr": fake_module}),
            ):
                result = myna._load_converter(root, 3)
            self.assertIsInstance(result, FakeConverterClass)
            ensure.assert_called_once()
            self.assertEqual(created, [(str(root), 3)])


class MynaRecognitionTests(unittest.TestCase):
    def test_pdf_pages_are_reported_and_joined(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "skan.pdf"
            fake = FakeConverter(pages=3)
            runtime = myna.MynaRuntime(root, 2)
            runtime._converter = fake
            ctx, events, reports = make_context(runtime, path=path)
            with patch.object(myna, "page_count", return_value=3):
                markdown, export_doc = myna.MynaEngine().recognize_file(ctx)

            self.assertEqual(fake.calls, [str(path)])
            self.assertEqual(export_doc.markdown_pages, [f"# Strona {n}\n\nTreść {n}." for n in range(1, 4)])
            self.assertIn("Treść 1.", markdown)
            self.assertIn("Treść 3.", markdown)
            self.assertEqual(export_doc.cover, None)
            self.assertEqual(export_doc.source, path)
            self.assertEqual(events, [{"type": "file-pages", "index": 0, "name": "skan.pdf", "pages": 3}])
            self.assertEqual([report[0] for report in reports], [1, 2, 3])
            self.assertTrue(all(report[1] == 3 for report in reports))

    def test_image_uses_single_page_and_pause_is_honored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fake = FakeConverter(pages=1)
            runtime = myna.MynaRuntime(root, 1)
            runtime._converter = fake
            ctx, events, reports = make_context(runtime, name="skan.png", path=root / "skan.png", suffix=".png")
            markdown, export_doc = myna.MynaEngine().recognize_file(ctx)
            self.assertIn("Treść 1.", markdown)
            self.assertEqual(export_doc.markdown_pages, ["# Strona 1\n\nTreść 1."])
            self.assertEqual(events[0]["pages"], 1)
            self.assertEqual([report[0] for report in reports], [1])

            ctx, _events, _reports = make_context(
                runtime, name="skan.png", path=root / "skan.png", suffix=".png", should_pause=lambda: True
            )
            with self.assertRaises(PipelinePaused):
                myna.MynaEngine().recognize_file(ctx)

    def test_djvu_is_converted_to_pdf_before_myna(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "skan.djvu"
            source.write_bytes(b"djvu")
            fake = FakeConverter(pages=1)
            runtime = myna.MynaRuntime(root, 1)
            runtime._converter = fake
            ctx, events, _reports = make_context(runtime, name="skan.djvu", path=source, suffix=".djvu")
            converted = []

            def fake_convert(_path, target):
                converted.append(target)
                target.write_bytes(b"%PDF-1.4")
                return target

            with (
                patch.object(myna, "page_count", return_value=1),
                patch.object(myna, "djvu_to_pdf", side_effect=fake_convert),
            ):
                markdown, export_doc = myna.MynaEngine().recognize_file(ctx)

            self.assertIn("Treść 1.", markdown)
            self.assertEqual(export_doc.markdown_pages, ["# Strona 1\n\nTreść 1."])
            self.assertEqual(len(converted), 1)
            self.assertEqual(converted[0].suffix, ".pdf")
            self.assertEqual(len(fake.calls), 1)
            self.assertTrue(fake.calls[0].endswith(".pdf"))
            self.assertEqual(events[0]["pages"], 1)

    def test_tiff_page_count_uses_all_frames(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "skan.tiff"
            first = Image.new("RGB", (30, 40), "white")
            second = Image.new("RGB", (30, 40), "white")
            first.save(path, format="TIFF", save_all=True, append_images=[second])
            self.assertEqual(myna._page_total(path), 2)

    def test_repair_missed_pages_replaces_empty_pages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fake = FakeConverter(pages=1)
            runtime = myna.MynaRuntime(root, 2)
            runtime._converter = fake
            ctx, _events, reports = make_context(runtime, path=root / "skan.pdf")
            document = ExportDocument("skan.pdf", [], markdown_pages=["", "stara treść", ""])
            images = [Image.new("RGB", (40, 60), "white"), Image.new("RGB", (40, 60), "white")]
            with patch.object(myna, "load_pages", return_value=images):
                repaired = myna.MynaEngine().repair_missed_pages(ctx, document, [0, 2])

            self.assertEqual(repaired, 2)
            self.assertEqual(document.markdown_pages, ["# Strona 1\n\nTreść 1.", "stara treść", "# Strona 2\n\nTreść 2."])
            self.assertEqual(len(fake.calls), 2)
            self.assertEqual([report[0] for report in reports], [1, 2])
            self.assertTrue(all(report[1] == 2 for report in reports))

    def test_runtime_close_drops_converter(self):
        runtime = myna.MynaRuntime(Path("/tmp/myna"), 2)
        fake = FakeConverter()
        runtime._converter = fake
        runtime.close()
        self.assertIsNone(runtime._converter)


if __name__ == "__main__":
    unittest.main()

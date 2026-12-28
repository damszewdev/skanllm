import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from skanllm_core import engines
from skanllm_core.config import RunConfig
from skanllm_core.engines.base import FileContext
from skanllm_core.editors import DEFAULT_EDITOR_MODEL, EDITOR_MODELS, editor_model
from skanllm_core.errors import PipelineError
from skanllm_core.llm import model_alias
from skanllm_core.ocr import CHANDRA_MODEL, LIGHTON_MODEL, SURYA_MODEL
from skanllm_core.pipeline import managed_local_server


class EngineRegistryTests(unittest.TestCase):
    def test_registry_lists_engines_in_settings_order(self):
        self.assertEqual(
            engines.NAMES,
            (
                "surya",
                "lighton",
                "chandra",
                "chrome-lens",
                "ocria",
                "paddle",
                "pleias",
                "pleias-extended",
                "myna",
            ),
        )
        self.assertEqual([adapter.key for adapter in engines.all()], list(engines.NAMES))

    def test_unknown_engine_raises_a_coded_error(self):
        with self.assertRaises(PipelineError) as caught:
            engines.get("nope")
        self.assertEqual(caught.exception.code, "unsupported_engine")

    def test_default_models_come_from_the_adapters(self):
        self.assertEqual(engines.default_model("surya"), SURYA_MODEL)
        self.assertEqual(engines.default_model("lighton"), LIGHTON_MODEL)
        self.assertEqual(engines.default_model("chandra"), CHANDRA_MODEL)
        self.assertEqual(engines.default_model("ocria"), "ocria-nano")
        self.assertEqual(engines.default_model("paddle"), "paddleocr-local")
        self.assertEqual(engines.default_model("pleias"), "PleIAs/Pleias-OCR")
        self.assertEqual(engines.default_model("pleias-extended"), "PleIAs/Pleias-OCR-Extended")
        self.assertEqual(engines.default_model("myna"), "greasebird/myna-ocr")

    def test_adapters_declare_capabilities(self):
        surya = engines.get("surya")
        self.assertTrue(surya.needs_server)
        self.assertTrue(surya.supports_grounding)
        self.assertTrue(surya.repairs_empty)

        lighton = engines.get("lighton")
        self.assertTrue(lighton.needs_server)
        self.assertTrue(lighton.supports_mtp)
        self.assertTrue(lighton.supports_grounding)
        self.assertFalse(lighton.uses_dpi)
        self.assertEqual(lighton.render_dpi(192), 400)

        chandra = engines.get("chandra")
        self.assertTrue(chandra.needs_server)
        self.assertTrue(chandra.supports_mtp)
        self.assertTrue(chandra.supports_grounding)
        self.assertTrue(chandra.uses_dpi)

        chrome = engines.get("chrome-lens")
        self.assertTrue(chrome.cloud)
        self.assertFalse(chrome.needs_server)
        self.assertFalse(chrome.supports_grounding)
        self.assertFalse(chrome.catalog)
        self.assertFalse(chrome.manageable)

        ocria = engines.get("ocria")
        self.assertFalse(ocria.needs_server)
        self.assertFalse(ocria.supports_grounding)
        self.assertTrue(ocria.license_required)
        self.assertEqual(ocria.reference, "ocria:nano")

        paddle = engines.get("paddle")
        self.assertFalse(paddle.needs_server)
        self.assertEqual(paddle.mode, "local")
        self.assertFalse(paddle.supports_grounding)
        self.assertEqual(paddle.reference, "paddle:local")

        for name in ("pleias", "pleias-extended"):
            pleias = engines.get(name)
            self.assertFalse(pleias.needs_server)
            self.assertFalse(pleias.supports_grounding)
            self.assertEqual(pleias.mode, "local")
            self.assertTrue(pleias.catalog)
            self.assertTrue(pleias.manageable)

        myna = engines.get("myna")
        self.assertFalse(myna.needs_server)
        self.assertFalse(myna.supports_grounding)
        self.assertEqual(myna.mode, "local")
        self.assertTrue(myna.catalog)
        self.assertTrue(myna.manageable)
        self.assertTrue(myna.repairs_missed)
        self.assertFalse(myna.uses_parallel)
        self.assertFalse(myna.uses_dpi)
        self.assertEqual(myna.reference, "greasebird/myna-ocr")
        self.assertEqual(set(myna.aliases), {"myna", "myna-ocr", "greasebird/myna-ocr"})

    def test_engine_labels_follow_model_capabilities(self):
        surya = engines.get("surya")
        self.assertEqual(surya.label_for(SURYA_MODEL), "Surya 2.5 Q8_0")
        self.assertEqual(surya.label_for("hf://custom/model:Q4"), "custom/model")
        self.assertEqual(engines.get("ocria").label_for("ocria-nano"), "OCRia-nano 1.5")
        self.assertEqual(engines.get("chrome-lens").label_for("anything"), "Chrome Lens")
        self.assertEqual(engines.get("myna").label_for("greasebird/myna-ocr"), "Myna OCR 1.1.0")

    def test_model_selection_labels_show_versions(self):
        expected_versions = {
            "surya": "2.5 Q8_0",
            "lighton": "3 Q4_K_M",
            "chandra": "IQ4_NL",
            "ocria": "1.5",
            "paddle": "PP-DocLayoutV4 + PP-OCRv6",
            "pleias": "1b64b76",
            "pleias-extended": "80d857c",
            "myna": "1.1.0",
        }
        for key, version in expected_versions.items():
            adapter = engines.get(key)
            selection = adapter.settings_label or adapter.label
            self.assertIn(version, selection, f"{key}: selection label misses its version")
            self.assertIn(version, adapter.label_for(adapter.default_model))


class EngineModelManagementTests(unittest.TestCase):
    def test_ramalama_engine_status_and_install_delegate_to_server(self):
        surya = engines.get("surya")
        installed = {SURYA_MODEL: {"name": SURYA_MODEL, "size": "797 MB", "modified": "today"}}
        self.assertEqual(surya.status(installed), {"installed": True, "size": "797 MB"})
        self.assertEqual(surya.status({}), {"installed": False, "size": "—"})
        lines = []
        with patch("skanllm_core.server.pull_model") as pull:
            surya.install(lines.append)
        pull.assert_called_once_with(SURYA_MODEL, lines.append)
        with patch("skanllm_core.server.remove_model") as remove:
            surya.remove()
        remove.assert_called_once_with(SURYA_MODEL)

    def test_ocria_adapter_exposes_license_and_local_status(self):
        ocria = engines.get("ocria")
        with patch("skanllm_core.engines.ocria.status", return_value={"installed": False, "runtime": False, "models": False}):
            state = ocria.status()
        self.assertEqual(state["size"], "~134 MB")
        self.assertFalse(state["installed"])
        self.assertEqual(ocria.license_title, "models.ocria_license_title")
        self.assertIn("--accept-license", ocria.install_license_message)
        with patch("skanllm_core.engines.ocria.install_all") as install:
            ocria.install(lambda text: None)
        install.assert_called_once()
        with patch("skanllm_core.engines.ocria.remove_all") as remove:
            ocria.remove()
        remove.assert_called_once()

    def test_paddle_adapter_status_install_and_doctor_line(self):
        paddle = engines.get("paddle")
        state = {"installed": True, "runtime": True, "runtime_version": "1.26.0", "models": True, "size": "270 MB"}
        with patch("skanllm_core.engines.paddle.status", return_value=dict(state)):
            self.assertEqual(paddle.status()["size"], "270 MB")
            self.assertEqual(paddle.doctor_line(), "PaddleOCR PP-DocLayoutV4 + PP-OCRv6: gotowy (ONNX Runtime 1.26.0)")
        with patch("skanllm_core.engines.paddle.install_models") as install:
            paddle.install(lambda text: None)
        install.assert_called_once()
        with patch("skanllm_core.engines.paddle.remove_models") as remove:
            paddle.remove()
        remove.assert_called_once()

    def test_chrome_lens_status_uses_the_optional_package(self):
        chrome = engines.get("chrome-lens")
        with patch.dict(sys.modules, {"chrome_lens_py": ModuleType("chrome_lens_py")}):
            self.assertTrue(chrome.status()["installed"])
            self.assertIn("gotowy", chrome.doctor_line())
        with patch("builtins.__import__", side_effect=ImportError("missing")):
            self.assertFalse(chrome.status()["installed"])
            self.assertIn("brak pakietu", chrome.doctor_line())


class EditorAdapterTests(unittest.TestCase):
    def test_editor_registry_and_default(self):
        self.assertIn(DEFAULT_EDITOR_MODEL, EDITOR_MODELS)
        self.assertEqual(editor_model("unknown").key, DEFAULT_EDITOR_MODEL)
        self.assertEqual(editor_model("nanbeige-4.3-3b").spec_type, "draft-dflash")

    def test_editor_model_status_install_and_remove(self):
        model = editor_model("lfm3-1.7b")
        state = model.status({model.reference: {"size": "1.0 GB"}})
        self.assertEqual(state, {"installed": True, "size": "1.0 GB"})
        self.assertEqual(model.status({}), {"installed": False, "size": "—"})
        with patch("skanllm_core.server.pull_model") as pull:
            model.install(print)
        pull.assert_called_once_with(model.reference, print)
        with patch("skanllm_core.server.remove_model") as remove:
            model.remove()
        remove.assert_called_once_with(model.reference)

    def test_draft_capability_is_declared_only_for_nanbeige(self):
        self.assertFalse(editor_model("lfm3-1.7b").has_draft)
        self.assertIsNone(editor_model("lfm3-1.7b").ensure_draft())
        self.assertTrue(editor_model("nanbeige-4.3-3b").has_draft)


class OcrIaFormatTests(unittest.TestCase):
    def test_ocria_converts_djvu_to_pdf_before_liteparse(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "skan.djvu"
            source.write_bytes(b"djvu")
            parsed = []

            def fake_convert(path, target):
                target.write_bytes(b"%PDF-1.4")
                return target

            def fake_parse(path, progress=None):
                parsed.append(path)
                return "SKANLLM OCR PROOF 2026"

            events = []
            ctx = FileContext(
                name="skan.djvu",
                path=source,
                index=0,
                config=RunConfig(engine="ocria", parallel=1),
                runtime=engines.get("ocria").open(RunConfig(engine="ocria")),
                session=None,
                progress=events.append,
                report=lambda *args: None,
                check_cancel=lambda: None,
                should_pause=lambda: False,
                ensure_server=lambda **_kwargs: False,
                pages_dir=None,
                render_dpi=192,
            )
            with (
                patch("skanllm_core.engines.ocria.page_count", return_value=1),
                patch("skanllm_core.engines.ocria.djvu_to_pdf", side_effect=fake_convert),
                patch("skanllm_core.engines.ocria.parse_document", side_effect=fake_parse),
            ):
                markdown, document = engines.get("ocria").recognize_file(ctx)

            self.assertEqual(markdown, "SKANLLM OCR PROOF 2026")
            self.assertEqual(document.markdown_pages, ["SKANLLM OCR PROOF 2026"])
            self.assertEqual(len(parsed), 1)
            self.assertEqual(parsed[0].suffix, ".pdf")
            self.assertEqual(events[0]["pages"], 1)


class ManagedServerTests(unittest.TestCase):
    def test_engines_without_local_server_skip_model_lifecycle(self):
        for name in ("chrome-lens", "ocria", "paddle", "myna"):
            with patch("skanllm_core.server._start_local_server") as start, patch(
                "skanllm_core.server._stop_local_server"
            ) as stop:
                with managed_local_server(RunConfig(engine=name)):
                    pass
            start.assert_not_called()
            stop.assert_not_called()

    def test_local_engine_loads_missing_model_and_unloads_afterwards(self):
        events = []
        with (
            patch("skanllm_core.server._server_info", return_value=(False, [])),
            patch("skanllm_core.server._start_local_server") as start,
            patch("skanllm_core.server._stop_local_server") as stop,
        ):
            with managed_local_server(RunConfig(engine="surya"), progress=events.append):
                pass
        start.assert_called_once()
        self.assertEqual(start.call_args.args[0], SURYA_MODEL)
        stop.assert_called_once()
        self.assertEqual(events[0]["type"], "model-stage")
        self.assertEqual(events[-1]["type"], "model-stage")

    def test_managed_server_uses_the_adapter_model_fallback(self):
        events = []
        with (
            patch("skanllm_core.server._server_info", return_value=(True, [])),
            patch("skanllm_core.server._start_local_server") as start,
            patch("skanllm_core.server._stop_local_server"),
        ):
            with managed_local_server(RunConfig(engine="lighton", model=""), progress=events.append):
                pass
        self.assertEqual(start.call_args.args[0], LIGHTON_MODEL)

    def test_managed_server_uses_chandra_model(self):
        events = []
        with (
            patch("skanllm_core.server._server_info", return_value=(True, [])),
            patch("skanllm_core.server._start_local_server") as start,
            patch("skanllm_core.server._stop_local_server"),
        ):
            with managed_local_server(RunConfig(engine="chandra", model=""), progress=events.append):
                pass
        self.assertEqual(start.call_args.args[0], CHANDRA_MODEL)


if __name__ == "__main__":
    unittest.main()

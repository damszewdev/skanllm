import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from skanllm_core import catalog, editors, engines
from skanllm_core.ocr import CHANDRA_MODEL, LIGHTON_MODEL, SURYA_MODEL


class CatalogEntriesTests(unittest.TestCase):
    def test_entries_merge_ocr_engines_and_editor_models(self):
        installed = {
            SURYA_MODEL: {"size": "797 MB"},
            editors.EDITOR_MODELS["lfm3-1.7b"].reference: {"size": "1.1 GB"},
        }
        with (
            patch("skanllm_core.engines.ocria.status", return_value={"installed": True, "runtime": True, "models": True}),
            patch(
                "skanllm_core.engines.paddle.status",
                return_value={"installed": False, "runtime": True, "models": False, "size": "~270 MB"},
            ),
            patch(
                "skanllm_core.engines.myna.status",
                return_value={"installed": False, "runtime": True, "models": False, "size": "~70 MB"},
            ),
        ):
            entries = catalog.catalog_entries(installed)

        by_reference = {entry["reference"]: entry for entry in entries}
        self.assertEqual(by_reference[SURYA_MODEL]["role"], "ocr")
        self.assertEqual(by_reference[SURYA_MODEL]["label"], "Surya 2.5 Q8_0")
        self.assertTrue(by_reference[SURYA_MODEL]["installed"])
        self.assertEqual(by_reference[SURYA_MODEL]["size"], "797 MB")
        self.assertFalse(by_reference[LIGHTON_MODEL]["installed"])
        self.assertFalse(by_reference[CHANDRA_MODEL]["installed"])
        self.assertEqual(by_reference["ocria:nano"]["size"], "~134 MB")
        self.assertTrue(by_reference["ocria:nano"]["license_required"])
        self.assertEqual(by_reference["ocria:nano"]["license_title"], "models.ocria_license_title")
        self.assertEqual(by_reference["paddle:local"]["size"], "~270 MB")
        self.assertEqual(by_reference["greasebird/myna-ocr"]["size"], "~70 MB")
        editor = next(entry for entry in entries if entry["role"] == "editor" and entry["key"] == "lfm3-1.7b")
        self.assertTrue(editor["installed"])

    def test_catalog_lists_only_catalog_engines(self):
        entries = catalog.catalog_entries({})
        engine_keys = [entry["key"] for entry in entries if entry["role"] == "ocr"]
        self.assertEqual(
            engine_keys,
            ["surya", "lighton", "chandra", "ocria", "paddle", "pleias", "pleias-extended", "myna"],
        )


class CatalogResolveTests(unittest.TestCase):
    def test_resolves_aliases_and_models(self):
        self.assertIs(catalog.resolve_model("surya-2.5"), engines.get("surya"))
        self.assertIs(catalog.resolve_model("chandra"), engines.get("chandra"))
        self.assertIs(catalog.resolve_model("chandra-2"), engines.get("chandra"))
        self.assertIs(catalog.resolve_model(CHANDRA_MODEL), engines.get("chandra"))
        self.assertIs(catalog.resolve_model("ocria-nano"), engines.get("ocria"))
        self.assertIs(catalog.resolve_model("ocria:nano"), engines.get("ocria"))
        self.assertIs(catalog.resolve_model("paddle"), engines.get("paddle"))
        self.assertIs(catalog.resolve_model("pleias"), engines.get("pleias"))
        self.assertIs(catalog.resolve_model("pleias-extended"), engines.get("pleias-extended"))
        self.assertIs(catalog.resolve_model("PleIAs/Pleias-OCR"), engines.get("pleias"))
        self.assertIs(catalog.resolve_model("myna"), engines.get("myna"))
        self.assertIs(catalog.resolve_model("myna-ocr"), engines.get("myna"))
        self.assertIs(catalog.resolve_model("greasebird/myna-ocr"), engines.get("myna"))
        self.assertIs(catalog.resolve_model("lfm3-1.7b"), editors.EDITOR_MODELS["lfm3-1.7b"])
        self.assertIs(catalog.resolve_model("chrome-lens"), None)
        self.assertIs(catalog.resolve_model("unknown"), None)

    def test_install_requires_license_acceptance_for_licensed_adapter(self):
        target = SimpleNamespace(
            license_required=True,
            install_license_message="zaakceptuj licencję",
            install=Mock(),
            remove=Mock(),
        )
        with patch("skanllm_core.catalog.resolve_model", return_value=target):
            with self.assertRaisesRegex(RuntimeError, "zaakceptuj licencję"):
                catalog.install_model("ocria")
            target.install.assert_not_called()
            catalog.install_model("ocria", accept_license=True)
            target.install.assert_called_once_with(None)
            catalog.install_model("ocria", lambda text: None, accept_license=True)
            self.assertEqual(target.install.call_count, 2)

    def test_install_and_remove_use_the_resolved_adapter(self):
        target = SimpleNamespace(license_required=False, install=Mock(), remove=Mock())
        with patch("skanllm_core.catalog.resolve_model", return_value=target):
            catalog.install_model("lfm3-1.7b", print)
            catalog.remove_model("lfm3-1.7b")
        target.install.assert_called_once_with(print)
        target.remove.assert_called_once_with()

    def test_full_reference_falls_back_to_ramalama(self):
        with (
            patch("skanllm_core.catalog.resolve_model", return_value=None),
            patch("skanllm_core.server.pull_model") as pull,
            patch("skanllm_core.server.remove_model") as remove,
        ):
            catalog.install_model("hf://custom/model:Q4", print)
            catalog.remove_model("hf://custom/model:Q4")
        pull.assert_called_once_with("hf://custom/model:Q4", print)
        remove.assert_called_once_with("hf://custom/model:Q4")

    def test_unknown_name_is_rejected(self):
        with patch("skanllm_core.catalog.resolve_model", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "Nieznany model"):
                catalog.install_model("nic")
            with self.assertRaisesRegex(RuntimeError, "Nieznany model"):
                catalog.remove_model("nic")


if __name__ == "__main__":
    unittest.main()

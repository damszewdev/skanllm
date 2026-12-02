import os
import unittest
from unittest.mock import patch

from skanllm_core.i18n import Translator, available_languages, load_catalog, resolve_language


class I18nTests(unittest.TestCase):
    def test_available_languages_are_discovered_from_json(self):
        codes = {language.code for language in available_languages()}

        self.assertIn("en", codes)
        self.assertIn("pl", codes)

    def test_translator_uses_selected_language_and_falls_back_to_english(self):
        english = Translator("en")
        polish = Translator("pl")

        self.assertEqual(english("main.run"), "Run OCR")
        self.assertEqual(polish("main.run"), "Uruchom OCR")
        self.assertEqual(english("missing.key"), "missing.key")
        self.assertEqual(english("main.queue", current=2, total=5), "Queue: 2/5")

    def test_system_language_uses_environment_and_falls_back(self):
        with patch.dict(os.environ, {"LANGUAGE": "pl_PL.UTF-8", "LC_ALL": "", "LC_MESSAGES": "", "LANG": ""}):
            self.assertEqual(resolve_language("system"), "pl")
        with patch.dict(os.environ, {"LANGUAGE": "de_DE.UTF-8", "LC_ALL": "", "LC_MESSAGES": "", "LANG": ""}):
            self.assertEqual(resolve_language("system"), "en")

    def test_catalogs_share_the_same_keys(self):
        english = load_catalog("en")
        polish = load_catalog("pl")

        self.assertEqual(set(english), set(polish))


if __name__ == "__main__":
    unittest.main()

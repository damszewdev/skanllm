import unittest

from skanllm_core import errors
from skanllm_core.i18n import available_languages, load_catalog


class ErrorCatalogTests(unittest.TestCase):
    def test_every_code_is_translated_in_every_catalog(self):
        languages = [language.code for language in available_languages()]
        self.assertTrue(languages)
        for language in languages:
            catalog = load_catalog(language)
            for code in errors.CODES:
                self.assertIn(f"errors.{code}", catalog, f"{language}: {code}")

    def test_code_only_error_is_translated(self):
        error = errors.PipelineError(code=errors.UNSUPPORTED_ENGINE, params={"engine": "nope"})
        self.assertEqual(error.code, errors.UNSUPPORTED_ENGINE)
        self.assertIn("nope", str(error))
        self.assertNotIn("errors.", str(error))

    def test_explicit_message_wins(self):
        error = errors.PipelineError("custom text", code=errors.SERVER_START_FAILED)
        self.assertEqual(str(error), "custom text")
        self.assertEqual(error.code, errors.SERVER_START_FAILED)

    def test_subclasses_keep_their_code(self):
        self.assertEqual(errors.PipelinePaused().code, errors.PAUSED)
        self.assertEqual(errors.PipelineCancelled().code, errors.CANCELLED)
        self.assertEqual(errors.OcrUnavailable(code=errors.OCR_RESTART_LIMIT).code, errors.OCR_RESTART_LIMIT)

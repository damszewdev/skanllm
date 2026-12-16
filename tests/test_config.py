import unittest

from skanllm_core.config import RunConfig
from skanllm_core.errors import PipelineError


class RunConfigTests(unittest.TestCase):
    def test_rejects_an_unknown_engine(self):
        with self.assertRaises(PipelineError) as caught:
            RunConfig(engine="nope")
        self.assertIn("nope", str(caught.exception))

    def test_rejects_an_unknown_format(self):
        with self.assertRaises(PipelineError):
            RunConfig(output_format="nope")

    def test_replace_returns_a_validated_copy(self):
        config = RunConfig()
        updated = config.replace(dpi=300, engine="paddle")
        self.assertEqual(updated.dpi, 300)
        self.assertEqual(updated.engine, "paddle")
        self.assertEqual(config.dpi, 192)
        with self.assertRaises(PipelineError):
            config.replace(engine="nope")

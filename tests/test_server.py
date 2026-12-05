import subprocess
import unittest
from unittest.mock import patch

from skanllm_core.server import list_models, remove_model


LS_OUTPUT = """SHORTNAME NAME                                                     MODIFIED   SIZE
          hf://unsloth/Qwen3.5-9B-GGUF:Q4_K_M                      5 days ago 6.15 GB
          hf://datalab-to/surya-ocr-2.5-gguf:Q8_0                  6 days ago 797.3 MB
"""


class ModelManagementTests(unittest.TestCase):
    @patch("skanllm_core.server.subprocess.run")
    @patch("skanllm_core.server._ramalama", return_value="ramalama")
    def test_lists_installed_models_with_size_and_date(self, _ramalama, run):
        run.return_value = subprocess.CompletedProcess(["ramalama", "ls"], 0, LS_OUTPUT, "")

        models = list_models()

        self.assertEqual(models["hf://datalab-to/surya-ocr-2.5-gguf:Q8_0"]["size"], "797.3 MB")
        self.assertEqual(models["hf://unsloth/Qwen3.5-9B-GGUF:Q4_K_M"]["modified"], "5 days ago")
        self.assertEqual(len(models), 2)

    @patch("skanllm_core.server.subprocess.run")
    @patch("skanllm_core.server._ramalama", return_value="ramalama")
    def test_missing_ramalama_returns_empty_list(self, _ramalama, run):
        run.side_effect = FileNotFoundError

        self.assertEqual(list_models(), {})

    @patch("skanllm_core.server.subprocess.run")
    @patch("skanllm_core.server._ramalama", return_value="ramalama")
    def test_remove_uses_ramalama_rm(self, _ramalama, run):
        run.return_value = subprocess.CompletedProcess(["ramalama", "rm"], 0, "", "")

        remove_model("hf://datalab-to/surya-ocr-2.5-gguf:Q8_0")

        command = run.call_args.args[0]
        self.assertEqual(command[:3], ["ramalama", "rm", "hf://datalab-to/surya-ocr-2.5-gguf:Q8_0"])


if __name__ == "__main__":
    unittest.main()

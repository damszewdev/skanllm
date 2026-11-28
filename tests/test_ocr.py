import io
import json
import sys
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from PIL import Image

from skanllm.ocr import model_alias, recognize_chrome_lens, recognize_lighton, recognize_surya


class OcrEngineTests(unittest.TestCase):
    def test_surya_reports_chunk_page_progress(self):
        images = [Image.new("RGB", (10, 10), "white") for _ in range(5)]
        chunk_sizes = []
        progress = []
        completed = 0

        def recognizer(chunk, full_page):
            nonlocal completed
            chunk_sizes.append(len(chunk))
            results = [SimpleNamespace(blocks=[number]) for number in range(completed, completed + len(chunk))]
            completed += len(chunk)
            return results

        result = recognize_surya(images, recognizer, 2, lambda *args: progress.append(args))

        self.assertEqual(chunk_sizes, [2, 2, 1])
        self.assertEqual(result.blocks, [[0], [1], [2], [3], [4]])
        self.assertEqual(progress[-1][:2], (5, 5))
        self.assertGreater(progress[-1][3], 0)
        self.assertEqual(progress[-1][4], 0)

    def test_lighton_uses_openai_vision_request(self):
        response = io.BytesIO(
            json.dumps({"choices": [{"message": {"content": "# Wynik"}}]}).encode("utf-8")
        )
        requests = []
        progress = []

        def open_request(request, timeout):
            requests.append((request, timeout))
            return response

        with patch("skanllm.ocr.urlopen", side_effect=open_request):
            result = recognize_lighton(
                [Image.new("RGB", (20, 20), "white")],
                "hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M",
                "http://127.0.0.1:8080/v1",
                lambda *args: progress.append(args),
            )

        request, timeout = requests[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, "http://127.0.0.1:8080/v1/chat/completions")
        self.assertEqual(timeout, 300)
        self.assertEqual(payload["model"], "prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked")
        self.assertEqual(payload["messages"][0]["content"][0]["type"], "image_url")
        self.assertFalse(payload["chat_template_kwargs"]["enable_thinking"])
        self.assertEqual(result.markdown_pages, ["# Wynik"])
        self.assertEqual(progress[-1][:2], (1, 1))

    def test_chrome_lens_uses_async_api_and_reports_pages(self):
        progress = []

        class LensAPI:
            def __init__(self, max_concurrent, max_retries):
                self.max_concurrent = max_concurrent
                self.max_retries = max_retries

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return False

            async def process_image(self, image, output_format):
                return {"ocr_text": "Chrome Lens text"}

        module = ModuleType("chrome_lens_py")
        module.LensAPI = LensAPI
        with patch.dict(sys.modules, {"chrome_lens_py": module}):
            result = recognize_chrome_lens(
                [Image.new("RGB", (10, 10), "white")],
                lambda *args: progress.append(args),
            )

        self.assertEqual(result.markdown_pages, ["Chrome Lens text"])
        self.assertEqual(progress[-1][:2], (1, 1))

    def test_model_alias_removes_quantization(self):
        self.assertEqual(
            model_alias("hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M"),
            "prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked",
        )


if __name__ == "__main__":
    unittest.main()

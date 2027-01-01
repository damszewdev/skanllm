import io
import json
import sys
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from PIL import Image

from skanllm_core.engines.chandra import recognize_chandra
from skanllm_core.engines.chrome_lens import recognize_chrome_lens
from skanllm_core.engines.lighton import recognize_lighton
from skanllm_core.engines.surya import recognize_surya
from skanllm_core.llm import model_alias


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

    def test_surya_two_bit_input_hands_four_level_rgb_to_model(self):
        gradient = Image.new("RGB", (32, 32))
        pixels = gradient.load()
        for y in range(32):
            for x in range(32):
                value = (x * 8 + y * 3) % 256
                pixels[x, y] = (value, value, value)
        seen = []

        def recognizer(chunk, full_page):
            seen.extend(chunk)
            return [SimpleNamespace(blocks=[]) for _ in chunk]

        recognize_surya([gradient], recognizer, 1, None, two_bit=True)

        self.assertEqual(seen[0].mode, "RGB")
        colors = {pixel[0] for pixel in seen[0].getdata()}
        self.assertLessEqual(len(colors), 4)
        self.assertEqual({pixel[0] for pixel in seen[0].getdata()},
                         {pixel[1] for pixel in seen[0].getdata()})

    def test_lighton_uses_openai_vision_request(self):
        response = io.BytesIO(
            json.dumps({"choices": [{"message": {"content": "# Wynik"}}]}).encode("utf-8")
        )
        requests = []
        progress = []

        def open_request(request, timeout):
            requests.append((request, timeout))
            return response

        with patch("skanllm_core.llm.urlopen", side_effect=open_request):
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

    def test_lighton_plain_removes_dead_image_references(self):
        response = io.BytesIO(
            json.dumps(
                {"choices": [{"message": {"content": "![image](image_1.png)\n\n![wykres](image_2.png)"}}]}
            ).encode("utf-8")
        )

        with patch("skanllm_core.llm.urlopen", return_value=response):
            result = recognize_lighton(
                [Image.new("RGB", (20, 20), "white")],
                "hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M",
                "http://127.0.0.1:8080/v1",
                None,
            )

        self.assertEqual(result.markdown_pages, ["*[Obraz]*\n\n*[Obraz: wykres]*"])

    def test_lighton_grounding_parses_blocks_and_crops_images(self):
        content = (
            "![title](0,0,1000,100) # Tytuł\n\n"
            "![text](0,100,1000,400) Treść akapitu.\n\n"
            "![image](100,500,900,900) Opis obrazu.\n\n"
            "![header](0,0,1000,50) Nagłówek strony"
        )
        response = io.BytesIO(json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8"))
        requests = []

        def open_request(request, timeout):
            requests.append(request)
            return response

        with patch("skanllm_core.llm.urlopen", side_effect=open_request):
            result = recognize_lighton(
                [Image.new("RGB", (200, 100), "white")],
                "hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M",
                "http://127.0.0.1:8080/v1",
                None,
                grounding=True,
            )

        payload = json.loads(requests[0].data)
        self.assertEqual(payload["messages"][0]["content"][1], {"type": "text", "text": "grounding"})
        blocks = result.blocks[0]
        self.assertEqual([block.label for block in blocks], ["SectionHeader", "Text", "Picture"])
        self.assertEqual(blocks[2].description, "Opis obrazu.")
        self.assertIsNotNone(blocks[2].crop)
        self.assertTrue(blocks[2].crop.startswith(b"\x89PNG"))
        self.assertGreater(blocks[2].width_percent, 50)
        self.assertIn("*[Obraz: Opis obrazu.]*", result.markdown_pages[0])
        self.assertNotIn("Nagłówek strony", result.markdown_pages[0])

    def test_lighton_grounding_converts_bullet_markers(self):
        response = io.BytesIO(
            json.dumps({"choices": [{"message": {"content": "![list](0,0,1000,1000) • pierwszy\n• drugi"}}]}).encode("utf-8")
        )
        with patch("skanllm_core.llm.urlopen", return_value=response):
            result = recognize_lighton(
                [Image.new("RGB", (100, 100), "white")],
                "hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M",
                "http://127.0.0.1:8080/v1",
                None,
                grounding=True,
            )

        self.assertIn("<ul>", result.blocks[0][0].html)
        self.assertIn("<li>pierwszy</li>", result.blocks[0][0].html)

    def test_chandra_uses_openai_vision_request_and_layout_html(self):
        content = (
            '<div data-label="Section-Header" data-bbox="0 0 1000 100"><h1>Wynik</h1></div>'
            '<div data-label="Text" data-bbox="0 100 1000 400"><p>Treść strony.</p></div>'
            '<div data-label="Page-Header" data-bbox="0 0 1000 50">Nagłówek</div>'
            '<div data-label="Image" data-bbox="100 500 900 900"><img alt="Opis obrazu"/></div>'
        )
        response = io.BytesIO(json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8"))
        requests = []
        progress = []

        def open_request(request, timeout):
            requests.append((request, timeout))
            return response

        with patch("skanllm_core.llm.urlopen", side_effect=open_request):
            result = recognize_chandra(
                [Image.new("RGB", (200, 100), "white")],
                "hf://prithivMLmods/chandra-ocr-2-IQ-GGUF:IQ4_NL",
                "http://127.0.0.1:8080/v1",
                lambda *args: progress.append(args),
                grounding=True,
            )

        request, timeout = requests[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, "http://127.0.0.1:8080/v1/chat/completions")
        self.assertEqual(timeout, 600)
        self.assertEqual(payload["model"], "prithivMLmods/chandra-ocr-2-IQ-GGUF")
        self.assertEqual(payload["messages"][0]["content"][0]["type"], "image_url")
        self.assertEqual(payload["messages"][0]["content"][1]["type"], "text")
        self.assertIn("data-bbox", payload["messages"][0]["content"][1]["text"])
        self.assertEqual(payload["max_tokens"], 12384)
        self.assertEqual(payload["temperature"], 0.0)
        blocks = result.blocks[0]
        self.assertEqual([block.label for block in blocks], ["SectionHeader", "Text", "Picture"])
        self.assertIsNotNone(blocks[2].crop)
        self.assertTrue(blocks[2].crop.startswith(b"\x89PNG"))
        self.assertIn("Wynik", result.markdown_pages[0])
        self.assertIn("Treść strony.", result.markdown_pages[0])
        self.assertIn("*[Obraz: Opis obrazu]*", result.markdown_pages[0])
        self.assertNotIn("Nagłówek", result.markdown_pages[0])
        self.assertEqual(progress[-1][:2], (1, 1))

    def test_chandra_plain_returns_markdown(self):
        content = '<div data-label="Text" data-bbox="0 0 1000 1000"><p>SKANLLM OCR PROOF 2026</p></div>'
        response = io.BytesIO(json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8"))
        with patch("skanllm_core.llm.urlopen", return_value=response):
            result = recognize_chandra(
                [Image.new("RGB", (20, 20), "white")],
                "hf://prithivMLmods/chandra-ocr-2-IQ-GGUF:IQ4_NL",
                "http://127.0.0.1:8080/v1",
                None,
            )
        self.assertIsNone(result.blocks)
        self.assertIn("SKANLLM OCR PROOF 2026", result.markdown_pages[0])

    def test_chrome_lens_uses_async_api_and_reports_pages(self):
        progress = []

        formats = []

        class LensAPI:
            def __init__(self, max_concurrent, max_retries):
                self.max_concurrent = max_concurrent
                self.max_retries = max_retries

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return False

            async def process_image(self, image, output_format):
                formats.append(output_format)
                return {
                    "detailed_blocks": [
                        {
                            "text": "Chrome Lens text",
                            "geometry": {
                                "center_x": 0.5,
                                "center_y": 0.5,
                                "width": 0.6,
                                "height": 0.2,
                                "angle_deg": 0,
                            },
                            "lines": [],
                        }
                    ]
                }

        module = ModuleType("chrome_lens_py")
        module.LensAPI = LensAPI
        with patch.dict(sys.modules, {"chrome_lens_py": module}):
            result = recognize_chrome_lens(
                [Image.new("RGB", (100, 200), "white")],
                lambda *args: progress.append(args),
            )

        self.assertEqual(formats, ["detailed"])
        self.assertEqual(result.markdown_pages, ["Chrome Lens text"])
        self.assertEqual(result.blocks[0][0].bbox, [20.0, 80.0, 80.0, 120.0])
        self.assertEqual(result.blocks[0][0].html, "<p>Chrome Lens text</p>")
        self.assertEqual(progress[-1][:2], (1, 1))

    def test_model_alias_removes_quantization(self):
        self.assertEqual(
            model_alias("hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M"),
            "prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked",
        )


if __name__ == "__main__":
    unittest.main()

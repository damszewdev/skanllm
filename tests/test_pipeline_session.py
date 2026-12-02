import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

import skanllm_core.pipeline as pipeline
from skanllm_core.ocr import LayoutBlock
from skanllm_core.session import OcrSession

MODEL = pipeline.SURYA_MODEL


def page_block(text: str) -> LayoutBlock:
    return LayoutBlock(
        label="Text",
        bbox=[10, 10, 200, 50],
        polygon=[[10, 10], [200, 10], [200, 50], [10, 50]],
        html=f"<p>{text}</p>",
        reading_order=0,
        page_width=400,
        page_height=600,
    )


class PipelineResumeTests(unittest.TestCase):
    def run_pipeline(self, root: Path, *, resume: bool, total_images: int = 1, start: int = 0):
        images = [Image.new("RGB", (400, 600), "white") for _ in range(total_images)]

        def fake_recognize(images_arg, recognizer, chunk, progress, on_pages=None):
            pages = [[page_block(f"strona {start + index + 1}")] for index, _ in enumerate(images_arg)]
            if on_pages is not None:
                on_pages(len(pages), pages)
            return SimpleNamespace(blocks=pages)

        with (
            patch("skanllm_core.server._configure_surya"),
            patch("skanllm_core.server._server_info", return_value=(True, [pipeline.model_alias(MODEL)])),
            patch("surya.inference.SuryaInferenceManager"),
            patch("surya.recognition.RecognitionPredictor"),
            patch("surya.input.load.load_from_file", return_value=(images, None)),
            patch("surya.input.load.SUPPORTED_FILE_EXTENSIONS", {".pdf", ".png"}),
            patch.object(pipeline, "recognize_surya", side_effect=fake_recognize),
        ):
            return pipeline._ocr_uploads(
                [("skan.pdf", b"%PDF-fake")],
                "http://127.0.0.1:18080/v1",
                1,
                192,
                "markdown",
                root,
                "wynik",
                fix_flow=False,
                resume=resume,
            )

    def test_resume_continues_after_the_last_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="wynik", engine="surya", dpi=192)
            session.start()
            session.add_input(0, "skan.pdf", b"%PDF-fake")
            session.save_blocks(0, "skan.pdf", [[page_block("strona 1")]], complete=False)

            payload = self.run_pipeline(root, resume=True, total_images=2, start=1)

            self.assertTrue(payload["ok"], payload.get("errors"))
            text = (root / "wynik.md").read_text(encoding="utf-8")
            self.assertIn("strona 1", text)
            self.assertIn("strona 2", text)
            self.assertFalse((root / ".skanllm-session").exists())

    def test_success_without_resume_removes_the_session(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = self.run_pipeline(root, resume=False, total_images=1)

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertFalse((root / ".skanllm-session").exists())


if __name__ == "__main__":
    unittest.main()

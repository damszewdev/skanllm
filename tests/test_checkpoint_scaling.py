import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from skanllm_core.config import RunConfig
from skanllm_core.engines import surya as surya_engine
from skanllm_core.engines.base import FileContext
from skanllm_core.engines.paddle import PaddleEngine
from skanllm_core.ocr import LayoutBlock
from skanllm_core.session import OcrSession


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


class CountingSession:
    """Measure how many pages each checkpoint rewrites."""

    def __init__(self):
        self.pages = 0
        self.saved_pages = 0
        self.writes = 0

    def pages_done(self, _index):
        return self.pages

    def load_blocks(self, _index):
        return []

    def load_cover(self, _index):
        return None

    def log(self, *_args, **_kwargs):
        return None

    def save_blocks(self, _index, _name, pages, *, complete=False, html=""):
        self.writes += 1
        self.saved_pages += len(pages)
        self.pages = len(pages)
        return None

    def append_blocks(self, _index, _name, pages):
        self.writes += 1
        self.saved_pages += len(pages)
        self.pages += len(pages)
        return None


class SuryaCheckpointScalingTests(unittest.TestCase):
    def test_large_document_checkpoints_serialize_each_page_once(self):
        total_pages = 256
        session = CountingSession()

        def fake_load(_path, _dpi, page_range=None):
            return [Image.new("RGB", (100, 150), "white") for _ in range(len(page_range or []))]

        def fake_recognize(images, recognizer, chunk, progress, on_pages=None, should_stop=None):
            pages = []
            for offset in range(0, len(images), chunk):
                new_pages = [
                    [page_block(f"strona {offset + index + 1}")]
                    for index in range(min(chunk, len(images) - offset))
                ]
                pages.extend(new_pages)
                if on_pages is not None:
                    on_pages(len(pages), pages)
            return SimpleNamespace(blocks=pages)

        with (
            patch("skanllm_core.engines.surya.page_count", return_value=total_pages),
            patch("skanllm_core.engines.surya.load_pages", side_effect=fake_load),
            patch("skanllm_core.engines.surya.recognize_surya", side_effect=fake_recognize),
        ):
            blocks, _cover, total, _images = surya_engine._surya_batched(
                Path("big.pdf"),
                192,
                object(),
                4,
                lambda *args: None,
                lambda: None,
                session,
                0,
                "big.pdf",
            )

        self.assertEqual(total, total_pages)
        self.assertEqual(len(blocks), total_pages)
        self.assertEqual(session.saved_pages, total_pages)

    def test_resume_from_incremental_checkpoint_does_not_duplicate_pages(self):
        with tempfile.TemporaryDirectory() as directory:
            session = OcrSession(Path(directory), source="big.pdf", engine="surya", dpi=192)
            session.start()
            session.append_blocks(0, "big.pdf", [[page_block("strona 1")], [page_block("strona 2")]])

            def fake_load(_path, _dpi, page_range=None):
                return [Image.new("RGB", (100, 150), "white") for _ in range(len(page_range or []))]

            def fake_recognize(images, recognizer, chunk, progress, on_pages=None, should_stop=None):
                pages = [[page_block(f"strona {index + 3}")] for index in range(len(images))]
                if on_pages is not None:
                    on_pages(len(pages), pages)
                return SimpleNamespace(blocks=pages)

            with (
                patch("skanllm_core.engines.surya.page_count", return_value=6),
                patch("skanllm_core.engines.surya.load_pages", side_effect=fake_load),
                patch("skanllm_core.engines.surya.recognize_surya", side_effect=fake_recognize),
            ):
                blocks, _cover, total, _images = surya_engine._surya_batched(
                    Path("big.pdf"),
                    192,
                    object(),
                    4,
                    lambda *args: None,
                    lambda: None,
                    session,
                    0,
                    "big.pdf",
                )

            self.assertEqual(total, 6)
            self.assertEqual(len(blocks), 6)
            self.assertEqual(session.pages_done(0), 6)
            self.assertEqual([page[0].html for page in session.load_blocks(0)][:2], ["<p>strona 1</p>", "<p>strona 2</p>"])
            self.assertEqual(len(session.load_blocks(0)), 6)


class PaddleCheckpointScalingTests(unittest.TestCase):
    def test_pdf_checkpoints_serialize_each_page_once(self):
        total_pages = 64
        session = CountingSession()

        class FakeProcessor:
            def process_page(self, _image):
                return [page_block("strona")]

        runtime = SimpleNamespace(processor=FakeProcessor())
        ctx = FileContext(
            name="big.pdf",
            path=Path("big.pdf"),
            index=0,
            config=RunConfig(engine="paddle", parallel=2, auto_edit=False, auto_export=False),
            runtime=runtime,
            session=session,
            progress=None,
            report=lambda *args: None,
            check_cancel=lambda: None,
            should_pause=lambda: False,
            ensure_server=lambda **_kwargs: False,
            pages_dir=None,
            render_dpi=192,
        )

        def fake_load(_path, _dpi, page_range=None):
            return [Image.new("RGB", (100, 150), "white") for _ in range(len(page_range or []))]

        with (
            patch("skanllm_core.engines.paddle.page_count", return_value=total_pages),
            patch("skanllm_core.engines.paddle.load_pages", side_effect=fake_load),
        ):
            markdown, document = PaddleEngine().recognize_file(ctx)

        self.assertTrue(markdown)
        self.assertEqual(len(document.pages), total_pages)
        self.assertEqual(session.saved_pages, total_pages)


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

import skanllm_core.pipeline as pipeline
from skanllm_core.config import RunConfig
from skanllm_core.engines.lighton import LightOnEngine
from skanllm_core.export import ExportDocument
from skanllm_core.missed import (
    MISSED_OCR_LOOPS,
    missed_page_numbers,
    page_has_content,
    retryable_missed_pages,
    update_repair,
    write_missed_pages,
)
from skanllm_core.ocr import SURYA_MODEL, LayoutBlock
from skanllm_core.paths import missed_root

MODEL = SURYA_MODEL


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


def noisy_image() -> Image.Image:
    return Image.effect_noise((120, 160), 64).convert("RGB")


class MissedPagesTests(unittest.TestCase):
    def test_detects_empty_and_skipped_only_pages(self):
        document = ExportDocument(
            "skan.pdf",
            [
                (None, [page_block("strona 1")]),
                (None, []),
                (None, [LayoutBlock("Text", [0, 0, 1, 1], [[0, 0]], "<p>ukryte</p>", 0, skipped=True)]),
                (None, [LayoutBlock("Picture", [0, 0, 1, 1], [[0, 0]], "", 0, skipped=True, crop=b"png")]),
            ],
        )

        self.assertEqual(missed_page_numbers(document), [1, 2])
        self.assertTrue(page_has_content(document.pages[3][1]))
        self.assertFalse(page_has_content(document.pages[2][1]))

    def test_detects_empty_markdown_pages(self):
        document = ExportDocument("skan.pdf", [], markdown_pages=["Treść", "  ", ""])
        self.assertEqual(missed_page_numbers(document), [1, 2])

    def test_retryable_pages_skip_blank_scans(self):
        document = ExportDocument(
            "skan.pdf",
            [
                (noisy_image(), []),
                (Image.new("RGB", (120, 160), "white"), []),
            ],
        )
        self.assertEqual(retryable_missed_pages(document), [0])

    def test_write_missed_pages_creates_jpegs_and_cleans_stale_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stale = missed_root(root)
            stale.mkdir()
            (stale / "old.jpg").write_bytes(b"old")
            document = ExportDocument(
                "skan.pdf",
                [(noisy_image(), [page_block("strona 1")]), (noisy_image(), [])],
            )

            written = write_missed_pages(root, [document])

            self.assertEqual([path.name for path in written], ["skan-page-0002.jpg"])
            self.assertTrue(written[0].is_file())
            self.assertFalse((stale / "old.jpg").exists())
            with Image.open(written[0]) as image:
                self.assertEqual(image.format, "JPEG")

            clean = ExportDocument("skan.pdf", [(noisy_image(), [page_block("strona 1")])])
            self.assertEqual(write_missed_pages(root, [clean]), [])
            self.assertFalse(stale.exists())

    def test_lighton_repair_missed_pages_updates_markdown(self):
        document = ExportDocument("skan.pdf", [], markdown_pages=["", "ok"])
        ctx = SimpleNamespace(
            path=Path("skan.pdf"),
            render_dpi=400,
            config=RunConfig(engine="lighton", grounding=False),
            report=lambda *args: None,
        )
        with (
            patch("skanllm_core.engines.lighton.load_pages", return_value=[noisy_image()]),
            patch(
                "skanllm_core.engines.lighton.recognize_lighton",
                return_value=SimpleNamespace(blocks=None, markdown_pages=["odzyskana"]),
            ),
        ):
            repaired = LightOnEngine().repair_missed_pages(ctx, document, [0])

        self.assertEqual(repaired, 1)
        self.assertEqual(document.markdown_pages, ["odzyskana", "ok"])

    def test_update_repair_fills_markdown_and_block_pages(self):
        blocks = ExportDocument("a.pdf", [(noisy_image(), []), (noisy_image(), [page_block("ok")])])
        self.assertEqual(update_repair(blocks, [0], blocks=[[page_block("nowa")]]), 1)
        self.assertEqual(missed_page_numbers(blocks), [])
        self.assertIn("nowa", blocks.pages[0][1][0].html)

        markdown = ExportDocument("b.pdf", [], markdown_pages=["", "ok"])
        self.assertEqual(update_repair(markdown, [0], markdown_pages=["uzupełniona"]), 1)
        self.assertEqual(markdown.markdown_pages, ["uzupełniona", "ok"])


class MissedPagesPipelineTests(unittest.TestCase):
    def run_pipeline(
        self,
        root: Path,
        *,
        images_count: int,
        recognize,
        force_missed_ocr: bool,
        output_format: str = "markdown",
    ):
        def fake_load(_path, dpi=192, page_range=None):
            indices = list(page_range) if page_range is not None else list(range(images_count))
            return [noisy_image() for _ in indices]

        with (
            patch("skanllm_core.engines.surya.configure_surya"),
            patch("skanllm_core.server._server_info", return_value=(True, [pipeline.model_alias(MODEL)])),
            patch("surya.inference.SuryaInferenceManager"),
            patch("surya.recognition.RecognitionPredictor"),
            patch("surya.input.load.load_from_file", side_effect=lambda *args, **kwargs: (fake_load(*args, **kwargs), None)),
            patch("surya.input.load.SUPPORTED_FILE_EXTENSIONS", {".pdf", ".png"}),
            patch("skanllm_core.engines.surya.recognize_surya", side_effect=recognize),
            patch("skanllm_core.engines.surya.page_count", return_value=images_count),
        ):
            return pipeline._ocr_uploads(
                RunConfig(
                    output_dir=root,
                    filename="wynik",
                    parallel=1,
                    dpi=192,
                    fix_flow=False,
                    force_missed_ocr=force_missed_ocr,
                    auto_edit=False,
                    auto_export=True,
                    output_format=output_format,
                ),
                [("skan.pdf", b"%PDF-fake")],
            )

    def test_missed_pages_folder_is_written_without_forced_ocr(self):
        calls = []

        def recognize(images, recognizer, chunk, progress, on_pages=None, should_stop=None):
            calls.append(len(images))
            pages = [[page_block("strona 1")]] + [[] for _ in images[1:]]
            if on_pages is not None:
                on_pages(len(pages), pages)
            return SimpleNamespace(blocks=pages)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = self.run_pipeline(root, images_count=2, recognize=recognize, force_missed_ocr=False)

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertEqual(calls, [2])
            folder = missed_root(root)
            self.assertTrue((folder / "skan-page-0002.jpg").is_file())
            self.assertEqual(len(payload["missed_pages"]), 1)
            html = (root / "redaction" / "wynik.html").read_text(encoding="utf-8")
            self.assertIn('data-page="2"', html)

    def test_forced_ocr_retries_missed_pages_and_removes_folder_when_recovered(self):
        calls = []

        def recognize(images, recognizer, chunk, progress, on_pages=None, should_stop=None):
            calls.append(len(images))
            if len(images) == 2:
                pages = [[page_block("strona 1")], []]
            else:
                pages = [[page_block("odzyskana strona 2")]]
            if on_pages is not None:
                on_pages(len(pages), pages)
            return SimpleNamespace(blocks=pages)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = self.run_pipeline(root, images_count=2, recognize=recognize, force_missed_ocr=True)

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertEqual(calls, [2, 1])
            self.assertFalse(missed_root(root).exists())
            self.assertEqual(payload["missed_pages"], [])
            text = (root / "export" / "wynik.md").read_text(encoding="utf-8")
            self.assertIn("odzyskana strona 2", text)
            html = (root / "redaction" / "wynik.html").read_text(encoding="utf-8")
            self.assertIn("odzyskana strona 2", html)

    def test_forced_ocr_stops_after_configured_loops(self):
        calls = []

        def recognize(images, recognizer, chunk, progress, on_pages=None, should_stop=None):
            calls.append(len(images))
            pages = [[page_block("strona 1")]] + [[] for _ in images[1:]] if len(images) == 2 else [[]]
            if on_pages is not None:
                on_pages(len(pages), pages)
            return SimpleNamespace(blocks=pages)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = self.run_pipeline(root, images_count=2, recognize=recognize, force_missed_ocr=True)

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertEqual(len(calls), 1 + MISSED_OCR_LOOPS)
            self.assertTrue((missed_root(root) / "skan-page-0002.jpg").is_file())

    def test_forced_ocr_skips_blank_missed_pages(self):
        calls = []

        def recognize(images, recognizer, chunk, progress, on_pages=None, should_stop=None):
            calls.append(len(images))
            pages = [[page_block("strona 1")], []]
            if on_pages is not None:
                on_pages(len(pages), pages)
            return SimpleNamespace(blocks=pages)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with (
                patch("skanllm_core.engines.surya.configure_surya"),
                patch("skanllm_core.server._server_info", return_value=(True, [pipeline.model_alias(MODEL)])),
                patch("surya.inference.SuryaInferenceManager"),
                patch("surya.recognition.RecognitionPredictor"),
                patch(
                    "surya.input.load.load_from_file",
                    side_effect=lambda *args, **kwargs: (
                        [noisy_image(), Image.new("RGB", (120, 160), "white")],
                        None,
                    ),
                ),
                patch("surya.input.load.SUPPORTED_FILE_EXTENSIONS", {".pdf", ".png"}),
                patch("skanllm_core.engines.surya.recognize_surya", side_effect=recognize),
                patch("skanllm_core.engines.surya.page_count", return_value=2),
            ):
                payload = pipeline._ocr_uploads(
                    RunConfig(
                        output_dir=root,
                        filename="wynik",
                        parallel=1,
                        dpi=192,
                        fix_flow=False,
                        force_missed_ocr=True,
                        auto_edit=False,
                        auto_export=True,
                    ),
                    [("skan.pdf", b"%PDF-fake")],
                )

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertEqual(calls, [2])
            self.assertTrue((missed_root(root) / "skan-page-0002.jpg").is_file())


if __name__ == "__main__":
    unittest.main()

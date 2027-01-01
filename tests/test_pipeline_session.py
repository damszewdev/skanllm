import io
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

import skanllm_core.pipeline as pipeline
from skanllm_core import engines
from skanllm_core import server as server_module
from skanllm_core.engines import surya as surya_engine
from skanllm_core.config import RunConfig
from skanllm_core.export import ExportDocument, LazyExportDocument, export_documents
from skanllm_core.flow import document_markdown
from skanllm_core.ocr import SURYA_MODEL, LayoutBlock, OCRResult
from skanllm_core.session import OcrSession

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


class PipelineResumeTests(unittest.TestCase):
    def run_pipeline(
        self,
        root: Path,
        *,
        resume: bool,
        total_images: int = 1,
        start: int = 0,
        uploads=None,
        progress=None,
        should_stop=None,
        should_pause=None,
        fix_flow: bool = False,
        auto_edit: bool = True,
        auto_export: bool = True,
        output_format: str = "markdown",
        retain=None,
        parallel: int = 1,
        recognize=None,
    ):
        images = [Image.new("RGB", (400, 600), "white") for _ in range(total_images)]

        def fake_recognize(images_arg, recognizer, chunk, progress, on_pages=None, should_stop=None):
            if should_stop is not None:
                should_stop()
            if recognize is not None:
                return recognize(images_arg, recognizer, chunk, progress, on_pages, should_stop)
            pages = [[page_block(f"strona {start + index + 1}")] for index, _ in enumerate(images_arg)]
            if progress is not None:
                progress(len(images_arg), len(images_arg), 0.1, len(images_arg) / 0.1, 0.0)
            if on_pages is not None:
                on_pages(len(pages), pages)
            return SimpleNamespace(blocks=pages)

        with (
            patch("skanllm_core.engines.surya.configure_surya"),
            patch("skanllm_core.server._server_info", return_value=(True, [pipeline.model_alias(MODEL)])),
            patch("surya.inference.SuryaInferenceManager"),
            patch("surya.recognition.RecognitionPredictor"),
            patch("surya.input.load.load_from_file", return_value=(images, None)),
            patch("surya.input.load.SUPPORTED_FILE_EXTENSIONS", {".pdf", ".png"}),
            patch("skanllm_core.engines.surya.recognize_surya", side_effect=fake_recognize),
            patch("skanllm_core.engines.surya.page_count", return_value=1),
        ):
            return pipeline._ocr_uploads(
                RunConfig(
                    output_dir=root,
                    filename="wynik",
                    parallel=parallel,
                    dpi=192,
                    fix_flow=fix_flow,
                    resume=resume,
                    auto_edit=auto_edit,
                    auto_export=auto_export,
                    output_format=output_format,
                ),
                uploads or [("skan.pdf", b"%PDF-fake")],
                progress=progress,
                should_stop=should_stop,
                should_pause=should_pause,
                retain_exports=retain,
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
            text = (root / "export" / "wynik.md").read_text(encoding="utf-8")
            self.assertIn("strona 1", text)
            self.assertIn("strona 2", text)
            self.assertFalse((root / ".skanllm-session").exists())

    def test_resume_resets_queue_elapsed_clock(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="wynik", engine="surya", dpi=192)
            session.start()
            session.add_input(0, "skan.pdf", b"%PDF-fake")
            session.save_blocks(0, "skan.pdf", [[page_block("strona 1")]], complete=False)
            events = []
            clock = [5000.0]

            def fake_monotonic():
                clock[0] += 0.25
                return clock[0]

            with patch.object(pipeline, "time", SimpleNamespace(monotonic=fake_monotonic)):
                payload = self.run_pipeline(
                    root,
                    resume=True,
                    total_images=2,
                    start=1,
                    progress=events.append,
                )

            self.assertTrue(payload["ok"], payload.get("errors"))
            start = next(event for event in events if event["type"] == "start")
            self.assertEqual(start["queue_elapsed_seconds"], 0.0)
            page_events = [event for event in events if event["type"] == "page-progress"]
            self.assertTrue(page_events)
            self.assertLess(page_events[0]["queue_elapsed_seconds"], 5.0)
            self.assertLess(page_events[-1]["queue_elapsed_seconds"], 5.0)

    def test_edit_documents_resolves_lazy_session_documents(self):
        document = ExportDocument("skan.pdf", [], markdown_pages=["# Strona"])
        lazy = LazyExportDocument(lambda: document, "skan.pdf")
        seen = []

        def flow(documents, **kwargs):
            seen.extend(documents)
            return []

        with patch.object(pipeline, "fix_documents_flow", side_effect=flow):
            pipeline.edit_documents([lazy], RunConfig(fix_flow=True, flow_qwen=False))

        self.assertEqual(len(seen), 1)
        self.assertIs(seen[0], document)
        self.assertFalse(getattr(seen[0], "is_deferred", False))

    def test_large_document_is_loaded_in_page_batches(self):
        batches = []
        calls = []

        def fake_load(path, dpi, page_range=None):
            batches.append(list(page_range or []))
            return [Image.new("RGB", (100, 150), "white") for _ in page_range]

        def fake_recognize(images, recognizer, chunk, progress, on_pages=None, should_stop=None):
            pages = [[page_block(f"strona {index + 1}")] for index, _ in enumerate(images)]
            if on_pages is not None:
                on_pages(len(pages), pages)
            return SimpleNamespace(blocks=pages)

        with (
            patch("skanllm_core.engines.surya.page_count", return_value=50),
            patch("skanllm_core.engines.surya.load_pages", side_effect=fake_load),
            patch("skanllm_core.engines.surya.recognize_surya", side_effect=fake_recognize),
        ):
            with tempfile.TemporaryDirectory() as directory:
                pages_dir = Path(directory) / "pages"
                blocks, cover, total, page_images = surya_engine._surya_batched(
                    Path("big.pdf"),
                    192,
                    object(),
                    4,
                    lambda *args: None,
                    lambda: None,
                    None,
                    0,
                    "big.pdf",
                    pages_dir,
                )
                self.assertEqual(len(page_images), 50)
                self.assertTrue(all(path.is_file() for path in page_images))

        self.assertEqual(total, 50)
        self.assertEqual(len(blocks), 50)
        self.assertEqual([len(batch) for batch in batches], [16, 16, 16, 2])
        self.assertIsNotNone(cover)

    def test_empty_ocr_stops_before_saving_blank_pages(self):
        def noisy(_path, _dpi, page_range=None):
            return [Image.effect_noise((120, 160), 64).convert("RGB") for _ in range(len(page_range or []))]

        def fake_recognize(images, recognizer, chunk, progress, on_pages=None, should_stop=None):
            return SimpleNamespace(blocks=[[] for _ in images])

        with (
            patch("skanllm_core.engines.surya.page_count", return_value=4),
            patch("skanllm_core.engines.surya.load_pages", side_effect=noisy),
            patch("skanllm_core.engines.surya.recognize_surya", side_effect=fake_recognize),
        ):
            with self.assertRaises(pipeline.OcrUnavailable):
                surya_engine._surya_batched(
                    Path("big.pdf"), 192, object(), 1, lambda *args: None, lambda: None, None, 0, "big.pdf"
                )

    def test_blank_scans_are_valid_empty_pages(self):
        def blank(_path, _dpi, page_range=None):
            return [Image.new("RGB", (120, 160), "white") for _ in range(len(page_range or []))]

        def fake_recognize(images, recognizer, chunk, progress, on_pages=None, should_stop=None):
            return SimpleNamespace(blocks=[[] for _ in images])

        with (
            patch("skanllm_core.engines.surya.page_count", return_value=2),
            patch("skanllm_core.engines.surya.load_pages", side_effect=blank),
            patch("skanllm_core.engines.surya.recognize_surya", side_effect=fake_recognize),
        ):
            blocks, _cover, total, _images = surya_engine._surya_batched(
                Path("blank.pdf"), 192, object(), 1, lambda *args: None, lambda: None, None, 0, "blank.pdf"
            )

        self.assertEqual(total, 2)
        self.assertEqual(blocks, [[], []])

    def test_textless_pages_stay_empty_when_the_server_is_healthy(self):
        def noisy(_path, _dpi, page_range=None):
            return [Image.effect_noise((120, 160), 64).convert("RGB") for _ in range(len(page_range or []))]

        def fake_recognize(images, recognizer, chunk, progress, on_pages=None, should_stop=None):
            return SimpleNamespace(blocks=[[] for _ in images])

        calls = []
        with (
            patch("skanllm_core.engines.surya.page_count", return_value=3),
            patch("skanllm_core.engines.surya.load_pages", side_effect=noisy),
            patch("skanllm_core.engines.surya.recognize_surya", side_effect=fake_recognize),
        ):
            blocks, _cover, _total, _images = surya_engine._surya_batched(
                Path("ads.pdf"), 192, object(), 1, lambda *args: None, lambda: None, None, 0, "ads.pdf",
                ensure_server=lambda force=False: calls.append(force) or False,
            )

        self.assertEqual(blocks, [[], [], []])
        self.assertIn(False, calls)

    def test_empty_ocr_restarts_the_server_and_retries_the_batch(self):
        attempts = []
        restarted = []

        def noisy(_path, _dpi, page_range=None):
            return [Image.effect_noise((120, 160), 64).convert("RGB") for _ in range(len(page_range or []))]

        def fake_recognize(images, recognizer, chunk, progress, on_pages=None, should_stop=None):
            attempts.append(1)
            if len(attempts) == 1:
                return SimpleNamespace(blocks=[[] for _ in images])
            return SimpleNamespace(blocks=[[page_block("strona 1")] for _ in images])

        with (
            patch("skanllm_core.engines.surya.page_count", return_value=3),
            patch("skanllm_core.engines.surya.load_pages", side_effect=noisy),
            patch("skanllm_core.engines.surya.recognize_surya", side_effect=fake_recognize),
        ):
            blocks, _cover, _total, _images = surya_engine._surya_batched(
                Path("big.pdf"), 192, object(), 1, lambda *args: None, lambda: None, None, 0, "big.pdf",
                ensure_server=lambda force=False: (restarted.append(force) or True),
            )

        self.assertTrue(restarted)
        self.assertTrue(restarted[-1])
        self.assertEqual(len(blocks), 3)
        self.assertTrue(all(page for page in blocks))

    def test_checkpoint_with_only_empty_pages_is_reprocessed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="big.pdf", engine="surya", dpi=192)
            session.start()
            session.save_blocks(0, "big.pdf", [[], []], complete=False, html="<html></html>")

            def noisy(_path, _dpi, page_range=None):
                return [Image.effect_noise((120, 160), 64).convert("RGB") for _ in range(len(page_range or []))]

            def fake_recognize(images, recognizer, chunk, progress, on_pages=None, should_stop=None):
                pages = [[page_block(f"strona {index + 1}")] for index, _ in enumerate(images)]
                if on_pages is not None:
                    on_pages(len(pages), pages)
                return SimpleNamespace(blocks=pages)

            with (
                patch("skanllm_core.engines.surya.page_count", return_value=2),
                patch("skanllm_core.engines.surya.load_pages", side_effect=noisy),
                patch("skanllm_core.engines.surya.recognize_surya", side_effect=fake_recognize),
            ):
                blocks, _cover, _total, _images = surya_engine._surya_batched(
                    Path("big.pdf"), 192, object(), 1, lambda *args: None, lambda: None, session, 0, "big.pdf"
                )

        self.assertEqual(len(blocks), 2)
        self.assertTrue(all(page for page in blocks))

    def test_mixed_empty_pages_are_repaired_in_place(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="big.pdf", engine="surya", dpi=192)
            session.start()
            session.save_blocks(
                0,
                "big.pdf",
                [[page_block("strona 1")], [], [page_block("strona 3")]],
                complete=True,
                html="<html></html>",
            )
            pages_dir = root / "pages"
            pages_dir.mkdir()
            Image.effect_noise((120, 160), 64).convert("RGB").save(pages_dir / "page-0002.jpg", format="JPEG")
            blocks = session.load_blocks(0)

            def fake_recognize(images, recognizer, chunk, progress, on_pages=None, should_stop=None):
                if progress is not None:
                    progress(len(images), len(images), 0.5, 2.0, 0.0)
                return SimpleNamespace(blocks=[[page_block("uzupełniona strona")] for _ in images])

            events = []
            with (
                patch("skanllm_core.engines.surya.recognize_surya", side_effect=fake_recognize),
                patch(
                    "skanllm_core.engines.surya.load_pages",
                    side_effect=lambda _path, _dpi, page_range=None: [
                        Image.effect_noise((120, 160), 64).convert("RGB") for _ in (page_range or [])
                    ],
                ),
            ):
                repaired_blocks, count = surya_engine._repair_empty_pages(
                    Path("big.pdf"),
                    192,
                    blocks,
                    object(),
                    1,
                    events.append,
                    lambda: None,
                    None,
                    session,
                    0,
                    "big.pdf",
                    pages_dir,
                )

            self.assertEqual(count, 1)
            progress = [event for event in events if event["type"] == "page-progress"]
            self.assertTrue(progress)
            self.assertEqual(progress[-1]["total_pages"], 1)
            self.assertIn("pages_per_second", progress[-1])
            self.assertIn("eta_seconds", progress[-1])
            self.assertTrue(repaired_blocks[1])
            self.assertIn("uzupełniona", repaired_blocks[1][0].html)

    def test_pause_finishes_the_batch_and_keeps_the_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="big.pdf", engine="surya", dpi=192)
            session.start()

            def noisy(_path, _dpi, page_range=None):
                return [Image.effect_noise((120, 160), 64).convert("RGB") for _ in range(len(page_range or []))]

            state = {"paused": False}

            def fake_recognize(images, recognizer, chunk, progress, on_pages=None, should_stop=None):
                pages = [[page_block("strona 1")] for _ in images]
                if on_pages is not None:
                    on_pages(len(pages), pages)
                state["paused"] = True
                return SimpleNamespace(blocks=pages)

            with (
                patch("skanllm_core.engines.surya.page_count", return_value=2),
                patch("skanllm_core.engines.surya.load_pages", side_effect=noisy),
                patch("skanllm_core.engines.surya.recognize_surya", side_effect=fake_recognize),
            ):
                with self.assertRaises(pipeline.PipelinePaused):
                    surya_engine._surya_batched(
                        Path("big.pdf"), 192, object(), 1, lambda *args: None, lambda: None, session, 0, "big.pdf",
                        should_pause=lambda: state["paused"],
                    )

            self.assertTrue((root / ".skanllm-session" / "session.json").is_file())
            self.assertEqual(session.pages_done(0), 2)

    def test_ocr_stage_can_defer_editing_and_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            captured = []
            payload = self.run_pipeline(
                root,
                resume=False,
                total_images=2,
                auto_edit=False,
                auto_export=False,
                retain=captured.extend,
            )

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertEqual(payload.get("stage"), "ocr")
            self.assertEqual(len(captured), 1)
            self.assertEqual(len(captured[0].pages), 2)
            self.assertTrue((root / "clean OCR" / "skan.html").is_file())

    def test_ready_import_can_load_without_editing_or_exporting(self):
        from skanllm_core.session import raw_html

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "gotowe.html"
            source.write_text(
                raw_html(
                    ExportDocument(
                        "gotowe.pdf",
                        [(None, [page_block("gotowa strona")])],
                        layout=False,
                    )
                ),
                encoding="utf-8",
            )
            captured = []

            payload = pipeline._import_ready(
                [source],
                RunConfig(output_dir=root / "out", filename="gotowe", auto_edit=False, auto_export=False),
                retain_exports=captured.extend,
            )

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertEqual(payload.get("stage"), "import")
            self.assertEqual(len(captured), 1)
            self.assertFalse((root / "out" / "gotowe.md").exists())

    def test_loaded_ready_documents_export_independently(self):
        from skanllm_core.session import raw_html

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "gotowe.html"
            source.write_text(
                raw_html(
                    ExportDocument(
                        "gotowe.pdf",
                        [(None, [page_block("gotowa strona")])],
                        layout=False,
                    )
                ),
                encoding="utf-8",
            )
            captured = []
            pipeline._import_ready(
                [source],
                RunConfig(
                    output_dir=root / "out",
                    filename="gotowe",
                    output_format="html",
                    auto_edit=False,
                    auto_export=False,
                ),
                retain_exports=captured.extend,
            )

            target = export_documents(captured, root / "out", "html", "gotowe")

            self.assertTrue(target.is_file())
            self.assertIn("gotowa strona", target.read_text(encoding="utf-8"))

    def test_ocria_engine_uses_liteparse_markdown(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with (
                patch("skanllm_core.engines.ocria.page_count", return_value=1),
                patch("skanllm_core.engines.ocria.parse_document", return_value="# Gazeta\n\nTreść strony."),
            ):
                payload = pipeline._ocr_uploads(
                    RunConfig(output_dir=root, filename="gazeta", parallel=1, engine="ocria"),
                    [("gazeta.pdf", b"%PDF-fake")],
                )

            self.assertTrue(payload["ok"], payload.get("errors"))
            text = (root / "export" / "gazeta.md").read_text(encoding="utf-8")
            self.assertIn("Treść strony.", text)

    def test_chrome_lens_detailed_blocks_keep_geometry_in_html(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = OCRResult(blocks=[[page_block("Lens blok")]], markdown_pages=["Lens blok"])
            with (
                patch("skanllm_core.engines.chrome_lens.page_count", return_value=1),
                patch("skanllm_core.engines.chrome_lens.load_pages", return_value=[Image.new("RGB", (400, 600), "white")]),
                patch("skanllm_core.engines.chrome_lens.recognize_chrome_lens", return_value=result),
            ):
                payload = pipeline._ocr_uploads(
                    RunConfig(
                        output_dir=root,
                        filename="skan",
                        output_format="html",
                        parallel=1,
                        engine="chrome-lens",
                    ),
                    [("skan.pdf", b"%PDF-fake")],
                )

            self.assertTrue(payload["ok"], payload.get("errors"))
            html = (root / "export" / "skan.html").read_text(encoding="utf-8")
            self.assertIn("Lens blok", html)
            self.assertIn('data-bbox="10.00 10.00 200.00 50.00"', html)

    def test_paddle_engine_uses_the_local_layout_processor(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with (
                patch("skanllm_core.engines.paddle.page_count", return_value=1),
                patch("skanllm_core.engines.paddle.load_pages", return_value=[Image.new("RGB", (100, 150), "white")]),
                patch("skanllm_core.engines.paddle.PaddleOCR") as processor,
            ):
                processor.return_value.process_page.return_value = [page_block("Paddle lokalnie")]
                payload = pipeline._ocr_uploads(
                    RunConfig(output_dir=root, filename="gazeta", parallel=1, engine="paddle"),
                    [("gazeta.pdf", b"%PDF-fake")],
                )

            self.assertTrue(payload["ok"], payload.get("errors"))
            text = (root / "export" / "gazeta.md").read_text(encoding="utf-8")
            self.assertIn("Paddle lokalnie", text)

    def test_cancellation_keeps_the_checkpoint_for_the_next_start(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(pipeline.PipelineCancelled):
                self.run_pipeline(root, resume=False, total_images=2, should_stop=lambda: True)

            self.assertTrue((root / ".skanllm-session" / "session.json").is_file())

    def test_upload_paths_are_copied_without_reading_them_first(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "duzy.pdf"
            source.write_bytes(b"%PDF-" + b"x" * 4096)
            out = root / "out"
            out.mkdir()
            payload = self.run_pipeline(out, resume=False, total_images=1, uploads=[("duzy.pdf", source)])

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertTrue((out / "export" / "wynik.md").is_file())

    def test_pdf_export_keeps_uploaded_source_and_raw_text_before_fixes(self):
        buffer = io.BytesIO()
        Image.new("RGB", (80, 60), "white").save(buffer, format="PNG")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            captured = []
            payload = self.run_pipeline(
                root,
                resume=False,
                uploads=[("skan.png", buffer.getvalue())],
                fix_flow=True,
                auto_edit=False,
                auto_export=False,
                retain=captured.extend,
            )

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertEqual(len(captured), 1)
            document = captured[0]
            self.assertIsNotNone(document.source)
            self.assertTrue(document.source.is_file())
            self.assertIn(".skanllm-sources", str(document.source))
            self.assertEqual(len(document.raw_text_pages or []), 1)
            self.assertIn("strona 1", document.raw_text_pages[0])

            module = types.ModuleType("ocrgraft")
            records = []

            def graft(source, target, reader, **kwargs):
                records.append((Path(source), list(reader), kwargs))
                Path(target).write_bytes(b"%PDF-1.4\n% fake\n")
                return []

            module.graft = graft
            with patch.dict(sys.modules, {"ocrgraft": module}):
                target = pipeline.export_bundle([document], root, "pdf", "wynik")
            self.assertEqual(target, root / "export" / "wynik.pdf")
            self.assertTrue(target.is_file())
            self.assertEqual(records[0][0], document.source)
            self.assertIn("strona 1", records[0][1][0])

    def test_queue_reports_eta_for_the_whole_batch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            events = []
            payload = self.run_pipeline(
                root,
                resume=False,
                total_images=1,
                uploads=[("a.pdf", b"%PDF-a"), ("b.pdf", b"%PDF-b")],
                progress=lambda event: events.append(event),
            )

            self.assertTrue(payload["ok"], payload.get("errors"))
            page_events = [event for event in events if event["type"] == "page-progress"]
            done_events = [event for event in events if event["type"] == "file-done"]
            start = next(event for event in events if event["type"] == "start")
            self.assertEqual(start["total_pages"], 2)
            self.assertEqual(start["queue_elapsed_seconds"], 0.0)
            self.assertTrue(page_events)
            self.assertIn("queue_eta_seconds", page_events[0])
            self.assertIn("queue_elapsed_seconds", page_events[0])
            self.assertIn("queue_pages_per_second", page_events[0])
            self.assertIn("queue_pages_done", page_events[0])
            self.assertEqual(page_events[0]["queue_pages_total"], 2)
            self.assertEqual(done_events[-1]["queue_eta_seconds"], 0)
            self.assertEqual(done_events[-1]["queue_pages_done"], 2)
            self.assertEqual(done_events[-1]["queue_pages_total"], 2)
            self.assertIn("queue_elapsed_seconds", done_events[-1])

    def test_queue_eta_uses_upfront_page_inventory_and_page_throughput(self):
        self.assertEqual(pipeline.queue_page_counts([Path("a.png"), Path("b.jpg")]), [1, 1])

        def fake_count(path):
            if path.name == "a.pdf":
                return 10
            if path.name == "b.djvu":
                return 4
            raise RuntimeError("broken")

        with patch("skanllm_core.pipeline.page_count", side_effect=fake_count):
            self.assertEqual(
                pipeline.queue_page_counts([Path("a.pdf"), Path("b.djvu"), Path("bad.pdf"), Path("c.png")]),
                [10, 4, 1, 1],
            )
        queue = pipeline.QueueEta([10, 1, 1])
        self.assertEqual(queue.total_pages, 12)
        self.assertIsNone(queue.eta(now=0.0))
        queue.start_file(0, 0.0)
        self.assertIsNone(queue.eta(current_index=0, processed=0, now=0.0))
        self.assertEqual(queue.eta(current_index=0, processed=5, now=5.0), 7.0)
        self.assertEqual(queue.finish_file(0, now=10.0), 2.0)
        self.assertEqual(queue.eta(current_index=1, processed=1, now=11.0), 1.0)
        self.assertEqual(queue.finish_file(1, now=11.0), 1.0)
        self.assertEqual(queue.finish_file(2, now=12.0), 0.0)

    def test_queue_eta_skips_checkpointed_and_failed_files(self):
        queue = pipeline.QueueEta([3, 2, 5])
        queue.start_file(0, 0.0)
        self.assertEqual(queue.finish_file(0, now=3.0), 7.0)
        self.assertEqual(queue.finish_file(1, counted=False, now=3.0), 5.0)
        self.assertEqual(queue.finish_file(2, counted=False, now=3.0), 0.0)

    def test_queue_eta_uses_average_speed_of_last_50_pages(self):
        queue = pipeline.QueueEta([100])
        queue.start_file(0, 0.0)
        self.assertAlmostEqual(queue.page_progress(0, 40, now=40.0), 60.0)
        eta = None
        for page in range(41, 61):
            eta = queue.page_progress(0, page, now=40.0 + (page - 40) * 5.0)
        self.assertAlmostEqual(queue.rolling_speed(now=140.0), 50.0 / 130.0, places=6)
        self.assertAlmostEqual(eta, 104.0, places=4)
        self.assertEqual(queue.pages_done(), 60)
        self.assertEqual(queue.pages_done() / queue.total_pages, 0.6)

    def test_queue_eta_excludes_paused_time(self):
        queue = pipeline.QueueEta([10])
        queue.start_file(0, 0.0)
        self.assertAlmostEqual(queue.page_progress(0, 5, now=5.0), 5.0)
        queue.pause(now=5.0)
        self.assertAlmostEqual(queue.active_elapsed(now=50.0), 5.0)
        queue.resume(now=65.0)
        self.assertAlmostEqual(queue.active_elapsed(now=70.0), 10.0)
        self.assertAlmostEqual(queue.page_progress(0, 6, now=66.0), 4.0)

    def test_editor_waits_until_the_previous_server_leaves_memory(self):
        answers = iter([(True, ["surya"]), (True, ["surya"]), (False, [])])
        with (
            patch("skanllm_core.server._server_info", side_effect=lambda url: next(answers)),
            patch.object(server_module.time, "sleep", return_value=None) as sleep,
        ):
            server_module._wait_server_down("http://127.0.0.1:18080/v1", timeout=5)

        self.assertEqual(sleep.call_count, 2)

    def test_small_pdfs_are_recognized_concurrently_up_to_parallel(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            barrier = threading.Barrier(2)
            lock = threading.Lock()
            active = 0
            maximum = 0

            def recognize(images_arg, recognizer, chunk, progress, on_pages=None, should_stop=None):
                nonlocal active, maximum
                with lock:
                    active += 1
                    maximum = max(maximum, active)
                try:
                    barrier.wait(timeout=2)
                    pages = [[page_block("strona")] for _ in images_arg]
                    if progress is not None:
                        progress(len(images_arg), len(images_arg), 0.1, 10.0, 0.0)
                    return SimpleNamespace(blocks=pages)
                finally:
                    with lock:
                        active -= 1

            uploads = [(f"skan-{index}.pdf", f"%PDF-{index}".encode()) for index in range(4)]
            payload = self.run_pipeline(
                root,
                resume=False,
                total_images=1,
                uploads=uploads,
                parallel=2,
                recognize=recognize,
            )

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertEqual(payload["files"], [f"skan-{index}.pdf" for index in range(4)])
            self.assertEqual(maximum, 2)
            self.assertTrue((root / "export" / "wynik.md").is_file())
            self.assertEqual(
                sorted(path.name for path in (root / "clean OCR").glob("*.html")),
                [f"skan-{index}.html" for index in range(4)],
            )

    def test_page_queue_capabilities_and_prefetch_limit(self):
        self.assertTrue(engines.get("surya").page_parallel)
        self.assertTrue(engines.get("lighton").page_parallel)
        self.assertTrue(engines.get("chandra").page_parallel)
        self.assertFalse(engines.get("paddle").page_parallel)
        self.assertFalse(engines.get("myna").page_parallel)
        self.assertEqual(pipeline.PAGE_PREFETCH_PAGES, 20)

    def test_page_queue_mixes_files_and_loads_pages_concurrently(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            barrier = threading.Barrier(4)
            lock = threading.Lock()
            active = 0
            maximum = 0
            calls = 0

            def recognize(images_arg, recognizer, chunk, progress, on_pages=None, should_stop=None):
                nonlocal active, maximum, calls
                with lock:
                    calls += 1
                    call_number = calls
                    active += 1
                    maximum = max(maximum, active)
                try:
                    if call_number <= 4:
                        barrier.wait(timeout=3)
                    return SimpleNamespace(blocks=[[page_block(f"strona {call_number}")] for _ in images_arg])
                finally:
                    with lock:
                        active -= 1

            def page_count(path):
                return 20 if Path(path).name == "duzy.pdf" else 1

            uploads = [
                ("duzy.pdf", b"%PDF-big"),
                ("mala.pdf", b"%PDF-small"),
                ("obraz.png", b"png"),
            ]
            with patch("skanllm_core.pipeline.page_count", side_effect=page_count):
                payload = self.run_pipeline(
                    root,
                    resume=False,
                    total_images=1,
                    uploads=uploads,
                    parallel=4,
                    recognize=recognize,
                )

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertEqual(payload["files"], ["duzy.pdf", "mala.pdf", "obraz.png"])
            self.assertEqual(calls, 22)
            self.assertEqual(maximum, 4)

    def test_page_queue_resumes_partial_blocks_without_duplicates(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="wynik", engine="surya", dpi=192)
            session.start()
            session.add_input(0, "a.pdf", b"%PDF-a")
            session.add_input(1, "b.pdf", b"%PDF-b")
            session.save_blocks(0, "a.pdf", [[page_block("strona 1")]], complete=False)
            calls = []

            def recognize(images_arg, recognizer, chunk, progress, on_pages=None, should_stop=None):
                calls.append(len(images_arg))
                return SimpleNamespace(blocks=[[page_block("strona 2")] for _ in images_arg])

            def page_count(path):
                return 2 if Path(path).name == "a.pdf" else 1

            with patch("skanllm_core.pipeline.page_count", side_effect=page_count):
                payload = self.run_pipeline(
                    root,
                    resume=True,
                    total_images=1,
                    start=1,
                    parallel=4,
                    recognize=recognize,
                )

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertEqual(calls, [1, 1])
            self.assertIn("strona 1", (root / "clean OCR" / "a.html").read_text(encoding="utf-8"))
            self.assertIn("strona 2", (root / "clean OCR" / "a.html").read_text(encoding="utf-8"))
            self.assertIn("strona 2", (root / "clean OCR" / "b.html").read_text(encoding="utf-8"))
            self.assertFalse((root / ".skanllm-session").exists())

    def test_non_epub_output_does_not_extract_cover(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            captured = []
            payload = self.run_pipeline(
                root,
                resume=False,
                total_images=1,
                auto_edit=False,
                auto_export=False,
                retain=captured.extend,
            )
            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertIsNone(captured[0].cover)
            self.assertIsNone(captured[0].cover_path)

    def test_completed_documents_keep_cover_path_not_cover_image(self):
        from skanllm_core.export import document_cover

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            captured = []
            payload = self.run_pipeline(
                root,
                resume=False,
                total_images=1,
                auto_edit=False,
                auto_export=False,
                output_format="epub",
                retain=captured.extend,
            )

            self.assertTrue(payload["ok"], payload.get("errors"))
            document = captured[0]
            self.assertIsNone(document.cover)
            self.assertIsNotNone(document.cover_path)
            self.assertTrue(Path(document.cover_path).is_file())
            self.assertIsNotNone(document_cover(None, [document]))

    def test_resume_skip_does_not_read_pages_until_document_is_used(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="wynik", engine="surya", dpi=192)
            session.start()
            session.add_input(0, "skan.pdf", b"%PDF-fake")
            session.plan([{"index": 0, "name": "skan.pdf", "total_pages": 1}])
            session.save_blocks(0, "skan.pdf", [[page_block("strona 1")]], complete=True, html="<html>strona 1</html>")
            captured = []
            with (
                patch.object(OcrSession, "load_blocks_entry", side_effect=AssertionError("blocks loaded eagerly")),
                patch.object(OcrSession, "load_markdown_entry", side_effect=AssertionError("markdown loaded eagerly")),
                patch.object(OcrSession, "cover_path_entry", side_effect=AssertionError("cover loaded eagerly")),
            ):
                payload = self.run_pipeline(
                    root,
                    resume=True,
                    total_images=1,
                    auto_edit=False,
                    auto_export=False,
                    retain=captured.extend,
                )

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertEqual(captured[0].name, "skan.pdf")
            self.assertTrue(getattr(captured[0], "is_deferred", False))
            self.assertIn("strona 1", document_markdown(captured[0].resolve()))
            self.assertIsNotNone(captured[0].source)

    def test_resume_skip_loads_cover_lazily(self):
        from skanllm_core.export import document_cover

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="wynik", engine="surya", dpi=192)
            session.start()
            session.add_input(0, "skan.pdf", b"%PDF-fake")
            session.plan([{"index": 0, "name": "skan.pdf", "total_pages": 1}])
            session.save_blocks(0, "skan.pdf", [[page_block("strona 1")]], complete=True, html="<html>strona 1</html>")
            session.save_cover(0, Image.new("RGB", (300, 400), "white"))
            captured = []
            with patch.object(
                OcrSession,
                "load_cover",
                side_effect=AssertionError("resume should not decode covers eagerly"),
            ):
                payload = self.run_pipeline(
                    root,
                    resume=True,
                    total_images=1,
                    auto_edit=False,
                    auto_export=False,
                    output_format="epub",
                    retain=captured.extend,
                )

            self.assertTrue(payload["ok"], payload.get("errors"))
            document = captured[0]
            self.assertIsNone(document.cover)
            self.assertTrue(Path(document.cover_path).is_file())
            self.assertIsNotNone(document_cover(None, [document]))

    def test_page_queue_resume_uses_saved_inventory_without_counting_pages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="wynik", engine="surya", dpi=192)
            session.start()
            session.add_input(0, "a.pdf", b"%PDF-a")
            session.add_input(1, "b.pdf", b"%PDF-b")
            session.plan(
                [
                    {"index": 0, "name": "a.pdf", "total_pages": 2},
                    {"index": 1, "name": "b.pdf", "total_pages": 1},
                ]
            )
            session.save_blocks(0, "a.pdf", [[page_block("strona 1")]], complete=False)
            calls = []

            def recognize(images_arg, recognizer, chunk, progress, on_pages=None, should_stop=None):
                calls.append(len(images_arg))
                return SimpleNamespace(blocks=[[page_block("strona 2")] for _ in images_arg])

            with (
                patch(
                    "skanllm_core.pipeline.queue_page_counts",
                    side_effect=AssertionError("resume must not recount pages"),
                ),
                patch(
                    "skanllm_core.pipeline.page_count",
                    side_effect=AssertionError("resume must not count pages"),
                ),
                patch.object(
                    OcrSession,
                    "inputs",
                    side_effect=AssertionError("resume must not read all input bytes"),
                ),
            ):
                payload = self.run_pipeline(
                    root,
                    resume=True,
                    total_images=1,
                    start=1,
                    uploads=[("ignored.pdf", b"%PDF-ignored")],
                    parallel=4,
                    recognize=recognize,
                )

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertEqual(payload["files"], ["a.pdf", "b.pdf"])
            self.assertEqual(calls, [1, 1])
            self.assertIn("strona 1", (root / "clean OCR" / "a.html").read_text(encoding="utf-8"))
            self.assertIn("strona 2", (root / "clean OCR" / "a.html").read_text(encoding="utf-8"))
            self.assertIn("strona 2", (root / "clean OCR" / "b.html").read_text(encoding="utf-8"))
            self.assertFalse((root / "clean OCR" / "ignored.html").exists())
            self.assertFalse((root / ".skanllm-session").exists())

    def test_page_queue_pause_keeps_checkpoint_and_resume_finishes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paused = {"value": False}

            def stop_after_page(images_arg, recognizer, chunk, progress, on_pages=None, should_stop=None):
                paused["value"] = True
                return SimpleNamespace(blocks=[[page_block("strona")] for _ in images_arg])

            def page_count(path):
                return 4 if Path(path).name == "a.pdf" else 2

            uploads = [("a.pdf", b"%PDF-a"), ("b.pdf", b"%PDF-b")]
            with patch("skanllm_core.pipeline.page_count", side_effect=page_count):
                payload = self.run_pipeline(
                    root,
                    resume=False,
                    total_images=1,
                    uploads=uploads,
                    parallel=2,
                    recognize=stop_after_page,
                    should_pause=lambda: paused["value"],
                )
                self.assertTrue(payload.get("paused"), payload)
                self.assertTrue((root / ".skanllm-session" / "session.json").is_file())
                resumed = self.run_pipeline(
                    root,
                    resume=True,
                    total_images=1,
                    uploads=uploads,
                    parallel=2,
                )

            self.assertTrue(resumed["ok"], resumed.get("errors"))
            self.assertEqual(resumed["files"], ["a.pdf", "b.pdf"])
            self.assertFalse((root / ".skanllm-session").exists())

    def test_page_queue_writes_markdown_pages_for_non_grounding_engine(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = engines.get("lighton")
            events = []

            def recognize(images, model, ocr_url, progress, grounding=False):
                self.assertFalse(grounding)
                return OCRResult(markdown_pages=["Treść strony"] * len(images))

            with (
                patch(
                    "skanllm_core.server._server_info",
                    return_value=(True, [pipeline.model_alias(adapter.default_model)]),
                ),
                patch(
                    "skanllm_core.engines.lighton.load_pages",
                    return_value=[Image.new("RGB", (400, 600), "white")],
                ),
                patch("skanllm_core.engines.lighton.recognize_lighton", side_effect=recognize),
            ):
                payload = pipeline._ocr_uploads(
                    RunConfig(
                        output_dir=root,
                        filename="wynik",
                        engine="lighton",
                        model=adapter.default_model,
                        parallel=2,
                        grounding=False,
                        fix_flow=False,
                        auto_edit=False,
                        auto_export=True,
                        output_format="markdown",
                    ),
                    [("a.png", b"a"), ("b.png", b"b")],
                    progress=events.append,
                )

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertEqual(payload["files"], ["a.png", "b.png"])
            text = (root / "export" / "wynik.md").read_text(encoding="utf-8")
            self.assertIn("Treść strony", text)
            self.assertTrue((root / "clean OCR" / "a.html").is_file())
            self.assertTrue((root / "clean OCR" / "b.html").is_file())
            self.assertTrue(any(event["type"] == "file-pages" for event in events))

    def test_parallel_batch_queue_preserves_file_order_and_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            uploads = [(f"skan-{index:02d}.png", f"img-{index}".encode()) for index in range(51)]
            payload = self.run_pipeline(
                root,
                resume=False,
                total_images=1,
                uploads=uploads,
                parallel=4,
            )

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertEqual(payload["files"], [name for name, _ in uploads])
            self.assertEqual(len(payload["results"]), 51)
            self.assertTrue(all(result.get("saved_path") for result in payload["results"]))
            written = sorted(path.name for path in (root / "export").glob("*.md"))
            self.assertEqual(len(written), 51)
            self.assertIn("skan-00.md", written)

    def test_large_queue_switches_to_batch_without_a_flag(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            uploads = [(f"skan-{index:02d}.png", f"img-{index}".encode()) for index in range(51)]
            payload = self.run_pipeline(root, resume=False, total_images=1, uploads=uploads)

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertEqual(len(payload["files"]), 51)
            self.assertEqual(len(payload["results"]), 51)
            self.assertTrue(all(result.get("saved_path") for result in payload["results"]))
            written = sorted(path.name for path in (root / "export").glob("*.md"))
            self.assertEqual(len(written), 51)
            self.assertIn("skan-00.md", written)

    def test_clean_ocr_html_is_published_before_fixes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = self.run_pipeline(root, resume=False, total_images=1)

            self.assertTrue(payload["ok"], payload.get("errors"))
            clean = root / "clean OCR" / "skan.html"
            self.assertTrue(clean.is_file())
            self.assertIn("strona 1", clean.read_text(encoding="utf-8"))

    def test_clean_ocr_stays_raw_when_export_is_edited(self):
        def ocr_block(text: str, label: str = "Text", order: int = 0) -> LayoutBlock:
            top = 10 if order == 0 else 200
            return LayoutBlock(
                label=label,
                bbox=[10, top, 200, top + 40],
                polygon=[[10, top], [200, top], [200, top + 40], [10, top + 40]],
                html=f"<p>{text}</p>",
                reading_order=order,
                page_width=400,
                page_height=600,
            )

        class FakePaddle:
            def __init__(self):
                self.page = 0

            def process_page(self, _image):
                self.page += 1
                return [
                    ocr_block("NAGŁÓWEK", "PageHeader", 0),
                    ocr_block(f"Treść strony {self.page}", "Text", 1),
                ]

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with (
                patch("skanllm_core.engines.paddle.PaddleOCR", return_value=FakePaddle()),
                patch("skanllm_core.engines.paddle.load_pages", return_value=[Image.new("RGB", (400, 600), "white") for _ in range(2)]),
            ):
                payload = pipeline._ocr_uploads(
                    RunConfig(
                        output_dir=root,
                        filename="wynik",
                        parallel=1,
                        engine="paddle",
                        fix_flow=True,
                        flow_qwen=False,
                        auto_edit=True,
                        auto_export=True,
                    ),
                    [("skan.png", b"fake")],
                )

            self.assertTrue(payload["ok"], payload.get("errors"))
            clean = root / "clean OCR" / "skan.html"
            self.assertTrue(clean.is_file())
            self.assertIn("NAGŁÓWEK", clean.read_text(encoding="utf-8"))
            exported = (root / "export" / "wynik.md").read_text(encoding="utf-8")
            self.assertNotIn("NAGŁÓWEK", exported)
            self.assertIn("Treść strony 1", exported)

    def test_resume_republishes_clean_ocr_html_from_the_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="wynik", engine="surya", dpi=192)
            session.start()
            session.add_input(0, "skan.pdf", b"%PDF-fake")
            session.save_blocks(0, "skan.pdf", [[page_block("strona 1")]], complete=True, html="<html>strona 1</html>")

            payload = self.run_pipeline(root, resume=True, total_images=1)

            self.assertTrue(payload["ok"], payload.get("errors"))
            clean = root / "clean OCR" / "skan.html"
            self.assertEqual(clean.read_text(encoding="utf-8"), "<html>strona 1</html>")

    def test_success_without_resume_removes_the_session(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = self.run_pipeline(root, resume=False, total_images=1)

            self.assertTrue(payload["ok"], payload.get("errors"))
            self.assertFalse((root / ".skanllm-session").exists())


if __name__ == "__main__":
    unittest.main()

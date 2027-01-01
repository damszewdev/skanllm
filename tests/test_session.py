import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from skanllm_core.export import ExportDocument, import_html_document
from skanllm_core.ocr import LayoutBlock
from skanllm_core.session import OcrSession, log_failure, raw_html


def block(label: str, html: str, order: int = 0):
    return SimpleNamespace(
        label=label,
        html=html,
        reading_order=order,
        bbox=[10, 20, 200, 60],
        page_width=1000,
        page_height=1400,
        skipped=False,
    )


class SessionTests(unittest.TestCase):
    def test_raw_ocr_html_round_trips_without_the_fix_flow(self):
        document = ExportDocument("skan.pdf", [(None, [block("Text", "<p>Surowy tekst z OCR.</p>")])])

        html = raw_html(document)
        imported = import_html_document("skan.html", html.encode("utf-8"))

        self.assertIn("Surowy tekst z OCR.", html)
        self.assertEqual(len(imported.pages), 1)
        self.assertEqual(imported.pages[0][1][0].label, "Text")

    def test_session_is_found_after_a_crash(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="ksiazka.pdf", engine="surya", dpi=192)
            session.start()
            session.save(0, "ksiazka.pdf", "<html>page</html>", pages=3, complete=True)
            session.save(1, "dodatek.pdf", "<html>part</html>", pages=1, complete=False)

            found = OcrSession.find(root)

            self.assertIsNotNone(found)
            self.assertEqual(found.summary(), {"files": 2, "complete": 1, "pages": 4})
            self.assertEqual([path.name for path in found.html_paths()], ["ocr-0000.html", "ocr-0001.html"])

    def test_full_workflow_flag_survives_find_and_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="ksiazka.pdf", full_workflow=True)
            session.start()
            session.save(0, "ksiazka.pdf", "<html>page</html>", pages=1, complete=False)

            found = OcrSession.find(root)
            self.assertTrue(found.full_workflow)

            resumed = OcrSession(root, source="ksiazka.pdf")
            resumed.start()
            resumed.add_input(0, "ksiazka.pdf", b"%PDF")
            resumed.plan([{"index": 0, "name": "ksiazka.pdf", "total_pages": 1}])
            resumed.mark_full_workflow()
            self.assertTrue(OcrSession.find(root).full_workflow)
            resumed.finish()
            archived = OcrSession.open_archive(OcrSession.archives(root)[0])
            self.assertTrue(archived.full_workflow)

    def test_inputs_blocks_and_log_survive_for_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="skan.pdf", engine="surya", dpi=192)
            session.start()
            session.add_input(0, "skan.pdf", b"%PDF-fake")
            block = LayoutBlock(
                label="Text",
                bbox=[1, 2, 3, 4],
                polygon=[[1, 2]],
                html="<p>Surowy</p>",
                reading_order=0,
                crop=b"png-bytes",
            )
            session.save_blocks(0, "skan.pdf", [[block]], complete=False)
            session.log("ocr-chunk", "strona gotowa", pages=1)

            found = OcrSession.find(root)

            self.assertEqual(found.inputs(), [("skan.pdf", b"%PDF-fake")])
            self.assertEqual(found.pages_done(0), 1)
            loaded = found.load_blocks(0)
            self.assertEqual(loaded[0][0].html, "<p>Surowy</p>")
            self.assertEqual(loaded[0][0].crop, b"png-bytes")
            self.assertIn("ocr-chunk", found.log_path().read_text(encoding="utf-8"))

    def test_session_plan_persists_inventory_and_live_progress(self):
        import json

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="skan.pdf", engine="surya", dpi=192)
            session.start()
            session.add_input(0, "a.pdf", b"%PDF-a")
            session.add_input(1, "b.pdf", b"%PDF-b")
            session.plan(
                [
                    {"index": 0, "name": "a.pdf", "total_pages": 2},
                    {"index": 1, "name": "b.pdf", "total_pages": 1},
                ]
            )
            manifest = json.loads((root / ".skanllm-session" / "session.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["total_files"], 2)
            self.assertEqual(manifest["total_pages"], 3)
            self.assertEqual(manifest["completed_pages"], 0)
            self.assertEqual(manifest["next"]["index"], 0)
            self.assertEqual(manifest["documents"][0]["total_pages"], 2)
            found = OcrSession.find(root)
            self.assertIsNotNone(found)
            self.assertEqual(found.progress()["total_pages"], 3)
            sources = found.input_sources()
            self.assertEqual([name for name, _path in sources], ["a.pdf", "b.pdf"])
            self.assertTrue(all(path.is_file() for _name, path in sources))

            found.append_blocks(0, "a.pdf", [[block("Text", "<p>strona 1</p>")]])
            manifest = json.loads((root / ".skanllm-session" / "session.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["completed_pages"], 1)
            self.assertEqual(manifest["completed_files"], 0)
            self.assertEqual(manifest["next"], {"index": 0, "name": "a.pdf", "page": 1, "total_pages": 2})

            found.save_blocks(
                0,
                "a.pdf",
                [[block("Text", "<p>strona 1</p>")], [block("Text", "<p>strona 2</p>")]],
                complete=True,
                html="<html>a</html>",
            )
            found.mark_status(1, "error", error="uszkodzony plik")
            manifest = json.loads((root / ".skanllm-session" / "session.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["completed_files"], 1)
            self.assertEqual(manifest["completed_pages"], 2)
            self.assertEqual(manifest["next"]["name"], "b.pdf")
            self.assertEqual(manifest["documents"][1]["status"], "error")
            self.assertEqual(manifest["documents"][1]["error"], "uszkodzony plik")

    def test_incremental_blocks_checkpoint_loads_and_consolidates(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="skan.pdf", engine="surya", dpi=192)
            session.start()
            first = LayoutBlock(
                label="Text",
                bbox=[1, 2, 3, 4],
                polygon=[[1, 2]],
                html="<p>Pierwsza</p>",
                reading_order=0,
            )
            second = LayoutBlock(
                label="Text",
                bbox=[1, 2, 3, 4],
                polygon=[[1, 2]],
                html="<p>Druga</p>",
                reading_order=0,
            )
            session.append_blocks(0, "skan.pdf", [[first]])
            session.append_blocks(0, "skan.pdf", [[second]])

            found = OcrSession.find(root)
            self.assertEqual(found.pages_done(0), 2)
            self.assertEqual([page[0].html for page in found.load_blocks(0)], ["<p>Pierwsza</p>", "<p>Druga</p>"])
            self.assertEqual(len(list((root / ".skanllm-session").glob("blocks-*.json"))), 2)
            from skanllm_core.recovery import build_document, scan

            recovered = build_document(scan(root)[0])
            self.assertEqual([blocks[0].html for _image, blocks in recovered.pages], ["<p>Pierwsza</p>", "<p>Druga</p>"])

            session.save_blocks(0, "skan.pdf", [[first], [second]], complete=True, html="<html>gotowe</html>")
            self.assertEqual(len(session.load_blocks(0)), 2)
            self.assertFalse(any(name != "blocks-0000.json" for name in (p.name for p in (root / ".skanllm-session").glob("blocks-*.json"))))

    def test_incremental_markdown_checkpoint_loads_and_consolidates(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="skan.pdf", engine="lighton", dpi=192)
            session.start()
            session.append_markdown(0, "skan.pdf", ["Pierwsza"])
            session.append_markdown(0, "skan.pdf", ["Druga"])

            found = OcrSession.find(root)
            self.assertEqual(found.pages_done(0), 2)
            self.assertEqual(found.load_markdown(0), ["Pierwsza", "Druga"])
            self.assertEqual(len(list((root / ".skanllm-session").glob("markdown-*.json"))), 2)

            session.save_markdown(0, "skan.pdf", ["Pierwsza", "Druga"], complete=True)
            self.assertEqual(session.load_markdown(0), ["Pierwsza", "Druga"])
            self.assertFalse(any(name != "markdown-0000.json" for name in (p.name for p in (root / ".skanllm-session").glob("markdown-*.json"))))

    def test_input_can_be_copied_from_a_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.pdf"
            source.write_bytes(b"%PDF-path")
            session = OcrSession(root / "out", source="source.pdf")
            session.start()
            session.add_input(0, "source.pdf", source)

            self.assertEqual(session.inputs(), [("source.pdf", source.resolve())])

    def test_finish_archives_the_log_and_failure_log_is_persistent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="skan.pdf")
            session.start()
            session.save(0, "skan.pdf", "<html>page</html>", pages=1, complete=True)
            session.log("ocr-done", "gotowe")
            session.finish()

            archived = list((root / ".skanllm-logs").glob("skanllm-*.log"))
            self.assertTrue(archived)
            self.assertIn("ocr-done", archived[0].read_text(encoding="utf-8"))

            try:
                raise RuntimeError("boom")
            except RuntimeError as error:
                target = log_failure(root, "test failure", error)
            self.assertIsNotNone(target)
            text = target.read_text(encoding="utf-8")
            self.assertIn("test failure", text)
            self.assertIn("RuntimeError: boom", text)

    def test_loading_a_session_archives_it_instead_of_deleting(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="ksiazka.pdf")
            session.start()
            session.save(0, "ksiazka.pdf", "<html>page</html>", pages=1, complete=True)
            session.log("file-done", "gotowe", file="ksiazka.pdf")

            archived = session.archive()

            self.assertIsNotNone(archived)
            self.assertEqual(archived.parent.name, ".skanllm-archive")
            self.assertIsNone(OcrSession.find(root))
            self.assertFalse((root / ".skanllm-session").exists())
            self.assertTrue((archived / "ocr-0000.html").is_file())
            self.assertIn("file-done", (archived / "events.jsonl").read_text(encoding="utf-8"))

    def test_start_archives_old_progress_instead_of_erasing_it(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = OcrSession(root, source="stary.pdf")
            first.start()
            first.save(0, "stary.pdf", "<html>old</html>", pages=1, complete=True)

            second = OcrSession(root, source="nowy.pdf")
            second.start()

            archived = list((root / ".skanllm-archive").glob("*"))
            self.assertTrue(archived)
            self.assertTrue((archived[0] / "ocr-0000.html").is_file())
            self.assertEqual((root / ".skanllm-session" / "session.json").is_file(), True)

    def test_finished_session_is_not_offered(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="ksiazka.pdf")
            session.start()
            session.save(0, "ksiazka.pdf", "<html>page</html>", pages=1, complete=True)

            session.finish()

            self.assertIsNone(OcrSession.find(root))
            self.assertFalse((root / ".skanllm-session").exists())
            archives = OcrSession.archives(root)
            self.assertEqual(len(archives), 1)
            self.assertTrue((archives[0] / "ocr-0000.html").is_file())

    def test_new_run_replaces_stale_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = OcrSession(root, source="stary.pdf")
            first.start()
            first.save(0, "stary.pdf", "<html>old</html>", pages=1, complete=True)

            second = OcrSession(root, source="nowy.pdf")
            second.start()
            second.save(0, "nowy.pdf", "<html>new</html>", pages=1, complete=True)

            found = OcrSession.find(root)
            self.assertEqual(found.source, "nowy.pdf")
            self.assertEqual(len(found.html_paths()), 1)


if __name__ == "__main__":
    unittest.main()

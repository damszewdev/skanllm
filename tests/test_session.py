import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from skanllm_core.export import ExportDocument, import_html_document
from skanllm_core.session import OcrSession, raw_html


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

    def test_finished_session_is_not_offered(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="ksiazka.pdf")
            session.start()
            session.save(0, "ksiazka.pdf", "<html>page</html>", pages=1, complete=True)

            session.finish()

            self.assertIsNone(OcrSession.find(root))
            self.assertFalse((root / ".skanllm-session").exists())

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

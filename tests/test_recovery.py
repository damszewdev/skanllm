import tempfile
import unittest
from pathlib import Path

from skanllm_core.ocr import LayoutBlock
from skanllm_core.recovery import restore, scan, summary
from skanllm_core.session import OcrSession


def block(text: str) -> LayoutBlock:
    return LayoutBlock(
        label="Text",
        bbox=[10, 10, 200, 60],
        polygon=[[10, 10], [200, 10], [200, 60], [10, 60]],
        html=f"<p>{text}</p>",
        reading_order=0,
        page_width=1000,
        page_height=1400,
    )


class RecoveryTests(unittest.TestCase):
    def test_archive_is_scanned_after_a_finished_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="gazeta.pdf")
            session.start()
            session.save_blocks(0, "gazeta.pdf", [[block("strona 1")], [block("strona 2")]], complete=True, html="<html>raw</html>")
            session.save(1, "dodatek.pdf", "<html>dodatek</html>", pages=1, complete=True)
            session.finish()

            artifacts = scan(root)

        names = [item.name for item in artifacts]
        self.assertEqual(names, ["gazeta.pdf", "dodatek.pdf"])
        stats = summary(artifacts)
        self.assertEqual(stats["files"], 2)
        self.assertEqual(stats["pages"], 3)
        self.assertEqual(stats["checkpoints"], 1)

    def test_restore_copies_raw_html_and_builds_missing_formats(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="gazeta.pdf")
            session.start()
            session.save_blocks(0, "gazeta.pdf", [[block("strona 1")]], complete=True, html="<html>raw OCR</html>")
            session.save_blocks(1, "bez-html.pdf", [[block("placeholder")]], complete=True)
            session.finish()

            output = root / "recovered"
            restored = restore(scan(root), output, "html")

            self.assertEqual(len(restored), 2)
            copied = output / "gazeta.html"
            self.assertEqual(copied.read_text(encoding="utf-8"), "<html>raw OCR</html>")
            rebuilt = output / "bez-html.html"
            self.assertTrue(rebuilt.is_file())
            self.assertIn("placeholder", rebuilt.read_text(encoding="utf-8"))

    def test_a_checkpoint_directory_can_be_recovered_directly(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="kosz.pdf")
            session.start()
            session.save(0, "kosz.pdf", "<html>z kosza</html>", pages=1, complete=True)
            checkpoint = root / ".skanllm-session"

            artifacts = scan(checkpoint)

            self.assertEqual(len(artifacts), 1)
            output = root / "out"
            restored = restore(artifacts, output, "html")
            self.assertEqual(restored[0].read_text(encoding="utf-8"), "<html>z kosza</html>")

    def test_live_session_is_recoverable_before_it_finishes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="przerwany.pdf")
            session.start()
            session.save_blocks(0, "przerwany.pdf", [[block("część")]], complete=False, html="<html>część</html>")

            artifacts = scan(root)

        self.assertEqual(len(artifacts), 1)
        self.assertFalse(artifacts[0].complete)
        self.assertEqual(artifacts[0].html.name, "ocr-0000.html")


if __name__ == "__main__":
    unittest.main()

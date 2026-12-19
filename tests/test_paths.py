import unittest
from pathlib import Path

from skanllm_core import paths


class PathsTests(unittest.TestCase):
    def test_export_targets_use_the_real_suffix(self):
        root = Path("/out")
        self.assertEqual(paths.export_target(root, "book.md", "markdown"), root / "export" / "book.md")
        self.assertEqual(paths.export_target(root, "sub/book.md", "doclang"), root / "export" / "sub" / "book.dclg")
        self.assertEqual(paths.export_target(root, "book.md", "docx"), root / "export" / "book.docx")
        self.assertEqual(paths.export_target(root, "book.md", "pdf"), root / "export" / "book.pdf")

    def test_result_folders_stay_in_one_place(self):
        root = Path("/out")
        self.assertEqual(paths.clean_html(root, "book"), root / "clean OCR" / "book.html")
        self.assertEqual(paths.redaction_file(root, "book", ".dclg"), root / "redaction" / "book.dclg")
        self.assertEqual(paths.page_images(None, root, 3, "book"), root / ".skanllm-pages" / "0003-book")
        self.assertEqual(paths.workflow_root(root), root / ".skanllm-workflow")
        self.assertEqual(paths.sources_root(root), root / ".skanllm-sources")

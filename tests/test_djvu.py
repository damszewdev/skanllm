import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from skanllm_core.djvu import is_djvu, load_pages, page_count


class DjVuTests(unittest.TestCase):
    def test_is_djvu_accepts_both_suffixes(self):
        self.assertTrue(is_djvu(Path("skan.DJVU")))
        self.assertTrue(is_djvu(Path("skan.djv")))
        self.assertFalse(is_djvu(Path("skan.pdf")))

    def test_page_count_reads_djvused(self):
        result = SimpleNamespace(returncode=0, stdout="3\n", stderr="")
        with (
            patch("skanllm_core.djvu.shutil.which", return_value="/usr/bin/djvused"),
            patch("skanllm_core.djvu.subprocess.run", return_value=result) as run,
        ):
            self.assertEqual(page_count(Path("book.djvu")), 3)

        self.assertIn("-e", run.call_args.args[0])

    def test_pages_render_with_ddjvu_and_honour_page_range(self):
        def fake_run(command, **kwargs):
            if "-e" in command:
                return SimpleNamespace(returncode=0, stdout="4\n", stderr="")
            target = Path(command[-1])
            Image.new("RGB", (30, 40), "white").save(target)
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with (
            patch("skanllm_core.djvu.shutil.which", return_value="/usr/bin/ddjvu"),
            patch("skanllm_core.djvu.subprocess.run", side_effect=fake_run),
        ):
            images = load_pages(Path("book.djvu"), 192, page_range=[1, 3])

        self.assertEqual([image.size for image in images], [(30, 40), (30, 40)])

    def test_missing_djvulibre_is_reported(self):
        with patch("skanllm_core.djvu.shutil.which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "DjVuLibre"):
                load_pages(Path("book.djvu"), 192)


if __name__ == "__main__":
    unittest.main()

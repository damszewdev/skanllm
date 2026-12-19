import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from skanllm_core.config import RunConfig
from skanllm_core.export import DocumentMetadata, ExportDocument, render_html
from skanllm_core.pipeline import _import_ready


def _html(title: str, body: str, author: str = "") -> bytes:
    document = ExportDocument(
        f"{title}.pdf",
        [(None, [])],
        metadata=DocumentMetadata(title=title, author=author, language="pl"),
    )
    return render_html(title, [document]).replace(
        "</body>", f"<p>{body}</p></body>"
    ).encode("utf-8")


class ReadyImportTests(unittest.TestCase):
    def test_merges_several_html_files_into_one_markdown(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "czesc-1.html"
            second = root / "czesc-2.html"
            first.write_bytes(_html("Część pierwsza", "Treść pierwszej części."))
            second.write_bytes(_html("Część druga", "Treść drugiej części."))
            output = root / "out"
            output.mkdir()

            payload = _import_ready([first, second], RunConfig(output_dir=output, filename="ksiazka"))

            self.assertTrue(payload["ok"])
            markdown = (output / "export" / "ksiazka.md").read_text(encoding="utf-8")
            self.assertIn("Treść pierwszej części.", markdown)
            self.assertIn("Treść drugiej części.", markdown)

    def test_can_skip_html_and_doclang_sidecars(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "czesc.html"
            source.write_bytes(_html("Część", "Treść."))
            output = root / "out"
            output.mkdir()

            _import_ready(
                [source],
                RunConfig(output_dir=output, filename="ksiazka", keep_ocr_formats=False),
            )

            self.assertTrue((output / "export" / "ksiazka.md").is_file())
            self.assertFalse((output / "export" / "ksiazka.dclg").exists())
            self.assertTrue((output / "redaction" / "ksiazka.html").is_file())
            self.assertFalse((output / "redaction" / "ksiazka.dclg").exists())

    def test_ready_import_without_export_skips_markdown_rendering(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "duzy.html"
            source.write_bytes(_html("Duży", "Treść pierwszej strony."))
            output = root / "out"
            output.mkdir()

            with patch(
                "skanllm_core.pipeline.document_markdown",
                side_effect=AssertionError("markdown should not be rendered for a stage import"),
            ):
                payload = _import_ready(
                    [source],
                    RunConfig(output_dir=output, filename="duzy", auto_edit=False, auto_export=False),
                )

            self.assertTrue(payload["ok"])
            self.assertEqual(payload["stage"], "import")
            self.assertEqual(payload["markdown"], "")

    def test_rejects_unknown_ready_file_types(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "notatka.txt"
            source.write_text("treść", encoding="utf-8")

            payload = _import_ready([source], RunConfig(output_dir=root, filename="test"))

            self.assertFalse(payload["ok"])
            self.assertTrue(payload["errors"])


if __name__ == "__main__":
    unittest.main()

import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
from pypdf import PdfReader, PdfWriter

from skanllm_core import errors, runner
from skanllm_core.config import RunConfig
from skanllm_core.export import ExportDocument, document_raw_text_pages
from skanllm_core.ocr import LayoutBlock
from skanllm_core.pdf_layer import build_pdf_layer
from skanllm_core.pipeline import export_bundle


def block(text: str) -> LayoutBlock:
    return LayoutBlock(
        label="Text",
        bbox=[10, 10, 200, 50],
        polygon=[[10, 10], [200, 10], [200, 50], [10, 50]],
        html=f"<p>{text}</p>",
        reading_order=0,
        page_width=400,
        page_height=600,
    )


def fake_ocrgraft(records):
    module = types.ModuleType("ocrgraft")

    def graft(source, target, reader, **kwargs):
        pages = len(PdfReader(str(source)).pages) if Path(source).suffix.lower() == ".pdf" else 1
        records.append(
            {
                "source": Path(source),
                "target": Path(target),
                "reader": list(reader),
                "pages": pages,
                "kwargs": kwargs,
            }
        )
        Path(target).write_bytes(b"%PDF-1.4\n% fake\n")
        reports = []
        on_page = kwargs.get("on_page")
        for index in range(len(reader)):
            report = SimpleNamespace(index=index, error="", skipped=False, page=None)
            reports.append(report)
            if on_page is not None:
                on_page(report)
        return reports

    module.graft = graft
    return module


class PdfLayerTests(unittest.TestCase):
    def test_raw_text_pages_prefers_markdown_and_uses_blocks(self):
        markdown = ExportDocument("a.pdf", [], markdown_pages=["# Jeden", "Dwa"])
        self.assertEqual(document_raw_text_pages(markdown), ["# Jeden", "Dwa"])

        blocks = ExportDocument("b.pdf", [(None, [block("Treść bloku")])])
        self.assertIn("Treść bloku", document_raw_text_pages(blocks)[0])

    def test_missing_ocrgraft_reports_translated_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "scan.png"
            Image.new("RGB", (80, 60), "white").save(source)
            document = ExportDocument("scan.png", [], markdown_pages=["Treść"], source=source, raw_text_pages=["Treść"])
            with patch.dict(sys.modules, {"ocrgraft": None}):
                with self.assertRaises(errors.PipelineError) as caught:
                    build_pdf_layer([document], root / "out.pdf")
            self.assertEqual(caught.exception.code, errors.PDF_LAYER_UNAVAILABLE)
            self.assertIn("ocrgraft", str(caught.exception))

    def test_missing_source_reports_source_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            records = []
            document = ExportDocument("scan.png", [], markdown_pages=["Treść"], raw_text_pages=["Treść"])
            with patch.dict(sys.modules, {"ocrgraft": fake_ocrgraft(records)}):
                with self.assertRaises(errors.PipelineError) as caught:
                    build_pdf_layer([document], root / "out.pdf")
            self.assertEqual(caught.exception.code, errors.PDF_LAYER_SOURCE_MISSING)
            self.assertFalse(records)

    def test_single_source_grafts_raw_pages_and_reports_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "scan.png"
            Image.new("RGB", (80, 60), "white").save(source)
            document = ExportDocument(
                "scan.png",
                [],
                markdown_pages=["SKANLLM OCR PROOF 2026"],
                source=source,
                raw_text_pages=["SKANLLM OCR PROOF 2026"],
            )
            records = []
            events = []
            target = root / "out.pdf"
            with patch.dict(sys.modules, {"ocrgraft": fake_ocrgraft(records)}):
                result = build_pdf_layer([document], target, progress=events.append)
            self.assertEqual(result, target)
            self.assertTrue(target.is_file())
            self.assertEqual(len(records), 1)
            record = records[0]
            self.assertEqual(record["source"], source)
            self.assertEqual(record["target"], target)
            self.assertEqual(record["reader"], ["SKANLLM OCR PROOF 2026"])
            self.assertEqual(record["kwargs"]["dpi"], 200)
            self.assertFalse(record["kwargs"]["fill"])
            self.assertTrue(record["kwargs"]["force"])
            self.assertEqual(events[0], {"type": "pdf-progress", "name": "out", "current": 1, "total": 1})

    def test_multiple_documents_merge_into_one_pdf_in_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first.png"
            second = root / "second.png"
            Image.new("RGB", (80, 60), "white").save(first)
            Image.new("RGB", (80, 60), "white").save(second)
            documents = [
                ExportDocument("first.png", [], markdown_pages=["Pierwsza strona"], source=first, raw_text_pages=["Pierwsza strona"]),
                ExportDocument("second.png", [], markdown_pages=["Druga strona"], source=second, raw_text_pages=["Druga strona"]),
            ]
            records = []
            events = []
            target = root / "merged.pdf"
            with patch.dict(sys.modules, {"ocrgraft": fake_ocrgraft(records)}):
                build_pdf_layer(documents, target, progress=events.append)
            self.assertEqual(len(records), 1)
            record = records[0]
            self.assertEqual(record["pages"], 2)
            self.assertEqual(record["reader"], ["Pierwsza strona", "Druga strona"])
            self.assertNotEqual(record["source"], first)
            self.assertEqual([event["current"] for event in events], [1, 2])
            self.assertEqual([event["total"] for event in events], [2, 2])
            self.assertTrue(target.is_file())

    def test_pdf_page_texts_are_padded_to_the_source_page_count(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "two-pages.pdf"
            writer = PdfWriter()
            writer.add_blank_page(width=200, height=300)
            writer.add_blank_page(width=200, height=300)
            with source.open("wb") as handle:
                writer.write(handle)
            writer.close()
            document = ExportDocument("two-pages.pdf", [], markdown_pages=["Pierwsza"], source=source, raw_text_pages=["Pierwsza"])
            records = []
            with patch.dict(sys.modules, {"ocrgraft": fake_ocrgraft(records)}):
                build_pdf_layer([document], root / "out.pdf")
            self.assertEqual(records[0]["reader"], ["Pierwsza", ""])

    def test_export_bundle_pdf_writes_searchable_target_and_redaction(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "scan.png"
            Image.new("RGB", (80, 60), "white").save(source)
            document = ExportDocument("scan.png", [], markdown_pages=["Treść"], source=source, raw_text_pages=["Treść"])
            records = []
            events = []
            with patch.dict(sys.modules, {"ocrgraft": fake_ocrgraft(records)}):
                target = export_bundle([document], root, "pdf", "book", progress=events.append)
            self.assertEqual(target, root / "export" / "book.pdf")
            self.assertTrue(target.is_file())
            self.assertTrue((root / "redaction" / "book.html").is_file())
            self.assertTrue((root / "redaction" / "book.dclg").is_file())
            self.assertEqual(records[0]["reader"], ["Treść"])
            self.assertTrue(any(event["type"] == "pdf-progress" for event in events))

    def test_batch_pdf_exports_one_file_per_document_and_non_batch_merges(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first.png"
            second = root / "second.png"
            Image.new("RGB", (80, 60), "white").save(first)
            Image.new("RGB", (80, 60), "white").save(second)
            documents = [
                ExportDocument("first.png", [], markdown_pages=["Pierwsza"], source=first, raw_text_pages=["Pierwsza"]),
                ExportDocument("second.png", [], markdown_pages=["Druga"], source=second, raw_text_pages=["Druga"]),
            ]
            records = []
            with patch.dict(sys.modules, {"ocrgraft": fake_ocrgraft(records)}):
                batch = runner.RunState(
                    config=RunConfig(output_dir=root, output_format="pdf", batch=True),
                    documents=documents,
                )
                runner.export_stage(batch)
                self.assertEqual([path.name for path in batch.paths_out], ["first.pdf", "second.pdf"])
                self.assertTrue(all(path.is_file() for path in batch.paths_out))
                self.assertEqual([record["reader"] for record in records], [["Pierwsza"], ["Druga"]])

                records.clear()
                merged = runner.RunState(
                    config=RunConfig(output_dir=root, output_format="pdf", batch=False, filename="combined"),
                    documents=documents,
                )
                runner.export_stage(merged)
                self.assertEqual([path.name for path in merged.paths_out], ["combined.pdf"])
                self.assertEqual(records[0]["reader"], ["Pierwsza", "Druga"])
                self.assertEqual(records[0]["pages"], 2)


@unittest.skipUnless(
    importlib.util.find_spec("ocrgraft") is not None and importlib.util.find_spec("pypdfium2") is not None,
    "ocrgraft is not installed",
)
class RealOcrgraftSmokeTests(unittest.TestCase):
    def test_real_ocrgraft_adds_searchable_text_layer(self):
        import pypdfium2 as pdfium

        source = Path(__file__).with_name("model_proof") / "proof.pdf"
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "proof-layer.pdf"
            document = ExportDocument(
                source.name,
                [],
                markdown_pages=["SKANLLM OCR PROOF 2026"],
                source=source,
                raw_text_pages=["SKANLLM OCR PROOF 2026"],
            )
            build_pdf_layer([document], target)
            self.assertTrue(target.is_file() and target.stat().st_size > 0)
            pdf = pdfium.PdfDocument(str(target))
            try:
                self.assertEqual(len(pdf), 1)
                text = pdf[0].get_textpage().get_text_range()
            finally:
                pdf.close()
            self.assertIn("SKANLLM OCR PROOF 2026", text)


if __name__ == "__main__":
    unittest.main()

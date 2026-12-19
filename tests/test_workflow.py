import tempfile
import unittest
from pathlib import Path

from skanllm_core import workflow
from skanllm_core.export import DocumentMetadata, ExportDocument
from skanllm_core.ocr import LayoutBlock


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


class WorkflowCheckpointTests(unittest.TestCase):
    def test_round_trip_saves_documents_and_stage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            document = ExportDocument(
                "skan.pdf",
                [(None, [page_block("Treść")])],
                layout=False,
                metadata=DocumentMetadata(title="Tytuł"),
            )
            workflow.save(
                root,
                [document],
                stage="edit",
                output_format="markdown",
                filename="wynik",
                batch=False,
                metadata=DocumentMetadata(title="Tytuł"),
            )

            loaded = workflow.load(root)

            self.assertIsNotNone(loaded)
            manifest, documents = loaded
            self.assertEqual(manifest["stage"], "edit")
            self.assertEqual(len(documents), 1)
            self.assertEqual(documents[0].name, "skan.pdf")
            self.assertIn("Treść", documents[0].pages[0][1][0].html)

            workflow.clear(root)
            self.assertFalse(workflow.exists(root))

    def test_round_trip_keeps_pdf_layer_source_and_raw_text(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "scan.png"
            source.write_bytes(b"image")
            document = ExportDocument(
                "scan.png",
                [(None, [page_block("Surowa treść")])],
                layout=False,
                source=source,
                source_dpi=200,
                raw_text_pages=["Surowa treść"],
            )
            workflow.save(
                root,
                [document],
                stage="export",
                output_format="pdf",
                filename="wynik",
                batch=False,
            )

            loaded = workflow.load(root)

            self.assertIsNotNone(loaded)
            _manifest, documents = loaded
            self.assertEqual(documents[0].source, source)
            self.assertEqual(documents[0].source_dpi, 200)
            self.assertEqual(documents[0].raw_text_pages, ["Surowa treść"])


if __name__ == "__main__":
    unittest.main()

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


if __name__ == "__main__":
    unittest.main()

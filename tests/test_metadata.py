import unittest
from types import SimpleNamespace

from skanllm_core.export import DocumentMetadata, ExportDocument
from skanllm_core.flow import fix_document_flow
from skanllm_core.metadata import fill_metadata


def block(label: str, html: str, order: int = 0):
    return SimpleNamespace(label=label, html=html, reading_order=order, bbox=[0, 0, 10, 10])


class MetadataTests(unittest.TestCase):
    def test_fills_only_empty_fields_from_the_text(self):
        document = ExportDocument(
            "skan.pdf",
            [
                (
                    None,
                    [
                        block("SectionHeader", "<h1>Wiedźmin</h1>"),
                        block("Text", "<p>Autor: Andrzej Sapkowski</p>", 1),
                        block("Text", "<p>Wydawnictwo: superNOWA</p>", 2),
                        block("Text", "<p>© 1990, ISBN 83-7054-061-1</p>", 3),
                    ],
                )
            ],
            metadata=DocumentMetadata(language="pl"),
        )

        metadata = fill_metadata(document).metadata

        self.assertEqual(metadata.title, "Wiedźmin")
        self.assertEqual(metadata.author, "Andrzej Sapkowski")
        self.assertEqual(metadata.publisher, "superNOWA")
        self.assertEqual(metadata.year, "1990")
        self.assertEqual(metadata.identifier, "83-7054-061-1")
        self.assertEqual(metadata.language, "pl")

    def test_existing_values_are_never_overwritten(self):
        document = ExportDocument(
            "skan.pdf",
            [(None, [block("SectionHeader", "<h1>Inny tytuł</h1>"), block("Text", "<p>Autor: Ktoś</p>", 1)])],
            metadata=DocumentMetadata(title="Mój tytuł", author="Moja autorka", language="en"),
        )

        metadata = fill_metadata(document).metadata

        self.assertEqual(metadata.title, "Mój tytuł")
        self.assertEqual(metadata.author, "Moja autorka")
        self.assertEqual(metadata.language, "en")

    def test_markdown_heading_is_the_title_fallback(self):
        document = ExportDocument(
            "import.html",
            [],
            markdown_pages=["# Rozdział pierwszy\n\nTreść."],
            metadata=DocumentMetadata(language="pl"),
        )

        self.assertEqual(fill_metadata(document).metadata.title, "Rozdział pierwszy")

    def test_document_without_metadata_is_left_alone(self):
        document = ExportDocument("bench.pdf", [(None, [block("Text", "<p>Autor: X</p>")])])

        self.assertIs(fill_metadata(document), document)

    def test_language_is_detected_from_stop_words(self):
        document = ExportDocument(
            "english.pdf",
            [
                (
                    None,
                    [
                        block(
                            "Text",
                            "<p>The report is for this project and the data is in the table with the results.</p>",
                        )
                    ],
                )
            ],
            metadata=DocumentMetadata(language=""),
        )

        self.assertEqual(fill_metadata(document).metadata.language, "en")

    def test_ai_fills_metadata_and_scripts_fill_the_rest(self):
        class Editor:
            last_error = None

            def __init__(self):
                self.seen = ""

            def metadata(self, text):
                self.seen = text
                return {"title": "Tytuł od AI", "author": "Autor od AI", "year": "2021"}

        document = ExportDocument(
            "skan.pdf",
            [(None, [block("SectionHeader", "<h1>Tytuł skryptu</h1>"), block("Text", "<p>Wydawnictwo: Prószyński</p>", 1)])],
            metadata=DocumentMetadata(language="pl"),
        )
        editor = Editor()

        fix_document_flow(document, validator=editor, fixes={"llm_headings": False})

        self.assertEqual(document.metadata.title, "Tytuł od AI")
        self.assertEqual(document.metadata.author, "Autor od AI")
        self.assertEqual(document.metadata.year, "2021")
        self.assertEqual(document.metadata.publisher, "Prószyński")
        self.assertIn("Tytuł skryptu", editor.seen)

    def test_ai_metadata_can_be_switched_off(self):
        class Editor:
            last_error = None
            calls = 0

            def metadata(self, text):
                Editor.calls += 1
                return {"title": "Tytuł od AI"}

        document = ExportDocument(
            "skan.pdf",
            [(None, [block("SectionHeader", "<h1>Tytuł skryptu</h1>")])],
            metadata=DocumentMetadata(language="pl"),
        )

        fix_document_flow(document, validator=Editor(), fixes={"llm_metadata": False, "llm_headings": False})

        self.assertEqual(Editor.calls, 0)
        self.assertEqual(document.metadata.title, "Tytuł skryptu")

    def test_flow_respects_the_toggle(self):
        source = [block("SectionHeader", "<h1>Tytuł</h1>")]
        document = ExportDocument("skan.pdf", [(None, source)], metadata=DocumentMetadata(language="pl"))

        fix_document_flow(document, fixes={"generate_metadata": False})
        self.assertEqual(document.metadata.title, "")

        second = ExportDocument("skan.pdf", [(None, [block("SectionHeader", "<h1>Tytuł</h1>")])], metadata=DocumentMetadata(language="pl"))
        fix_document_flow(second)
        self.assertEqual(second.metadata.title, "Tytuł")


if __name__ == "__main__":
    unittest.main()

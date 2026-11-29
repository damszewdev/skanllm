import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from skanllm.export import ExportDocument, render_html
from skanllm.flow import QwenFlowValidator, document_markdown, fix_document_flow, fix_documents_flow


def block(label, html, order=0, box=(100, 200, 450, 500), **extra):
    x0, y0, x1, y1 = box
    return SimpleNamespace(
        label=label,
        html=html,
        reading_order=order,
        bbox=[x0, y0, x1, y1],
        polygon=[[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
        skipped=False,
        error=False,
        **extra,
    )


class FlowTests(unittest.TestCase):
    def test_removes_repeated_page_furniture_and_joins_lines(self):
        image = Image.new("RGB", (1000, 1400), "white")
        pages = []
        for number in range(4):
            pages.append(
                (
                    image,
                    [
                        block("PageHeader", "<p>Powtarzany nagłówek</p>", 0, (100, 20, 900, 60)),
                        block("SectionHeader", "<p>Rozdział 1</p>", 1, (100, 100, 900, 160)),
                        block("Text", "<p>To jest zdanie<br>które trwa.</p>", 2),
                        block("PageFooter", f"<p>Strona {number + 1}</p>", 3, (100, 1340, 900, 1380)),
                    ],
                )
            )
        document = ExportDocument("test.pdf", pages)

        report = fix_document_flow(document)

        self.assertEqual(report.repeated_removed, 8)
        self.assertFalse(document.layout)
        self.assertEqual([item.label for item in document.pages[0][1]], ["SectionHeader", "Text"])
        self.assertIn("To jest zdanie które trwa.", document.pages[0][1][1].html)
        self.assertEqual([entry.text for entry in document.toc_entries], ["Rozdział 1"] * 4)

    def test_removes_scanned_toc_and_generates_new_headings(self):
        image = Image.new("RGB", (1000, 1400), "white")
        blocks = [
            block("TableOfContents", "<table><tr><td>Spis treści</td></tr></table>", 0),
            block("Text", "<p>Rozdział 1 ........ 5</p>", 1),
            block("SectionHeader", "<p>Rozdział 1</p>", 2),
            block("Text", "<p>Treść rozdziału.</p>", 3),
        ]
        document = ExportDocument("test.pdf", [(image, blocks)])

        report = fix_document_flow(document)

        self.assertTrue(report.scanned_toc_removed)
        self.assertEqual([item.label for item in document.pages[0][1]], ["SectionHeader", "Text"])
        self.assertEqual(len(document.toc_entries), 1)
        self.assertEqual(document.toc_entries[0].text, "Rozdział 1")
        self.assertIn('id="flow-0"', document.pages[0][1][0].html)

    def test_spatial_order_fixes_two_column_sequence_without_model(self):
        image = Image.new("RGB", (1000, 800), "white")
        blocks = [
            block("Text", "<p>Prawa 1</p>", 0, (550, 100, 900, 300)),
            block("Text", "<p>Lewa 1</p>", 1, (100, 100, 450, 300)),
            block("Text", "<p>Prawa 2</p>", 2, (550, 350, 900, 550)),
            block("Text", "<p>Lewa 2</p>", 3, (100, 350, 450, 550)),
        ]
        document = ExportDocument("test.pdf", [(image, blocks)])

        report = fix_document_flow(document)

        self.assertEqual(report.pages_reordered, 1)
        self.assertEqual(
            [item.html for item in document.pages[0][1]],
            ["<p>Lewa 1</p>", "<p>Prawa 1</p>", "<p>Lewa 2</p>", "<p>Prawa 2</p>"],
        )

    def test_markdown_pages_remove_repeated_lines_and_build_toc(self):
        document = ExportDocument(
            "test.pdf",
            [],
            markdown_pages=[
                "Nagłówek\n\n# Rozdział 1\n\nTo jest\nzdanie.\n\nStrona 1",
                "Nagłówek\n\n# Rozdział 2\n\nNowa treść.\n\nStrona 2",
                "Nagłówek\n\n# Rozdział 3\n\nKoniec.\n\nStrona 3",
            ],
        )

        report = fix_document_flow(document)

        self.assertEqual(report.repeated_removed, 6)
        self.assertEqual(len(document.toc_entries), 3)
        self.assertIn("To jest zdanie.", document.markdown_pages[0])
        self.assertNotIn("Nagłówek", document.markdown_pages[0])
        markdown = document_markdown(document)
        self.assertIn("## Spis treści", markdown)
        self.assertIn("[Rozdział 1](#flow-0)", markdown)

    def test_markdown_abbreviations_and_bullets_keep_flow(self):
        document = ExportDocument(
            "test.pdf",
            [],
            markdown_pages=[
                "Tekst (ang.\nclinical reasoning, CT).\n\n"
                "• pierwszy punkt\n"
                "• drugi punkt\n"
                "•trzeci punkt\n\n"
                "Nowe zdanie.\nKolejny akapit."
            ],
        )

        fix_document_flow(document)

        page = document.markdown_pages[0]
        self.assertIn("ang. clinical reasoning, CT", page)
        self.assertIn("- pierwszy punkt\n- drugi punkt\n- trzeci punkt", page)
        self.assertIn("Nowe zdanie.\nKolejny akapit.", page)

    def test_combined_documents_use_unique_toc_anchors(self):
        documents = [
            ExportDocument("one.pdf", [], markdown_pages=["# Pierwszy"]),
            ExportDocument("two.pdf", [], markdown_pages=["# Drugi"]),
        ]

        fix_documents_flow(documents)

        self.assertEqual(documents[0].toc_entries[0].anchor, "flow-0")
        self.assertEqual(documents[1].toc_entries[0].anchor, "doc1-flow-0")

    def test_html_contains_linked_toc(self):
        document = ExportDocument("test.pdf", [], markdown_pages=["# Rozdział 1\n\nTreść."])
        fix_document_flow(document)

        html = render_html("test", [document])

        self.assertIn('class="skanllm-toc"', html)
        self.assertIn('href="#flow-0"', html)
        self.assertIn('id="flow-0"', html)
        self.assertIn("Rozdział 1", html)

    def test_qwen_validator_disables_thinking_and_parses_json(self):
        response = io.BytesIO(
            json.dumps({"choices": [{"message": {"content": '{"order":[1,0]}<turn|>'}}]}).encode("utf-8")
        )
        validator = QwenFlowValidator("http://127.0.0.1:8082/v1")
        blocks = [
            block("Text", "<p>Lewa</p>", 0, (100, 100, 450, 300)),
            block("Text", "<p>Prawa</p>", 1, (550, 100, 900, 300)),
        ]

        with patch("skanllm.flow.urlopen", return_value=response) as request:
            order = validator.order_page(1, blocks, (1000, 800))

        self.assertEqual(order, [1, 0])
        payload = json.loads(request.call_args.args[0].data)
        self.assertEqual(payload["model"], "unsloth/Qwen3.5-9B-GGUF")
        self.assertEqual(payload["temperature"], 0.2)
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})
    def test_qwen_validator_keeps_clear_continuations_unless_rejected(self):
        response = io.BytesIO(json.dumps({"choices": [{"message": {"content": '{"reject":[]}'}}]}).encode("utf-8"))
        validator = QwenFlowValidator("http://127.0.0.1:8082/v1")
        blocks = [
            block("Text", "<p>Początek</p>", 0),
            block("Text", "<p>kontynuacja</p>", 1),
        ]
        pages = [(None, blocks)]

        with patch("skanllm.flow.urlopen", return_value=response):
            selected = validator.merge_pairs([(0, 0, 0, 1)], pages)

        self.assertEqual(selected, {0})


if __name__ == "__main__":
    unittest.main()

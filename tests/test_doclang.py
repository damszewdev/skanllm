import base64
import io
import unittest
from types import SimpleNamespace

from PIL import Image

from skanllm.doclang import DocLangValidationError, doclang_to_html, export_to_doclang, validate_doclang
from skanllm.export import ExportDocument


def block(label: str, html: str, order: int, bbox: list[float], **extra):
    return SimpleNamespace(
        label=label,
        html=html,
        reading_order=order,
        bbox=bbox,
        page_width=1200,
        page_height=1700,
        skipped=False,
        error=False,
        **extra,
    )


class DocLangTests(unittest.TestCase):
    def setUp(self):
        self.image = Image.new("RGB", (1200, 1700), "white")
        buffer = io.BytesIO()
        Image.new("RGB", (2, 2), "red").save(buffer, format="WEBP")
        self.image_uri = "data:image/webp;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")

    def test_export_produces_valid_doclang_and_keeps_image(self):
        blocks = [
            block("SectionHeader", "<h1>Part</h1>", 0, [10, 20, 300, 50]),
            block("Text", "<p>Hello <i>world</i>.</p>", 1, [10, 60, 300, 90]),
            block("ListGroup", "<ul><li>One</li><li>Two</li></ul>", 2, [10, 100, 300, 150]),
            block(
                "Table",
                "<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>",
                3,
                [10, 160, 300, 220],
            ),
            block("Picture", "", 4, [10, 240, 300, 400], image_src=self.image_uri),
            block("Caption", "<p>Figure 1</p>", 5, [10, 410, 300, 440]),
        ]
        document = ExportDocument("sample.pdf", [(self.image, blocks)])

        xml = export_to_doclang(document, include_page_images=False)
        validate_doclang(xml)

        self.assertIn("<doclang", xml)
        self.assertIn('version="0.8"', xml)
        self.assertIn("<heading", xml)
        self.assertIn("<list", xml)
        self.assertIn("<table>", xml)
        self.assertIn("<picture>", xml)
        self.assertIn(self.image_uri, xml)

        html = doclang_to_html(xml)
        self.assertIn("<h1>Part</h1>", html)
        self.assertIn("<ul><li>One</li><li>Two</li></ul>", html)
        self.assertIn("<table>", html)
        self.assertIn(self.image_uri, html)

    def test_page_image_is_preserved_when_requested(self):
        document = ExportDocument("sample.pdf", [(self.image, [])])
        xml = export_to_doclang(document, include_page_images=True)
        validate_doclang(xml)
        self.assertIn("data:image/png;base64,", xml)
        self.assertGreaterEqual(xml.count("<picture>"), 1)
        self.assertIn('class="page-break"', doclang_to_html(xml)) if "<page_break" in xml else None

    def test_invalid_xml_raises_validation_error(self):
        with self.assertRaises(DocLangValidationError):
            validate_doclang('<doclang xmlns="https://www.doclang.ai/ns/v0" version="0.8"><bad/></doclang>')


if __name__ == "__main__":
    unittest.main()

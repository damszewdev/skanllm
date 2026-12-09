import base64
import io
import re
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from skanllm_core.doclang import (
    DocLangValidationError,
    doclang_to_export,
    doclang_to_html,
    export_to_doclang,
    shrink_doclang_images,
    validate_doclang,
)
from skanllm_core.export import DocumentMetadata, ExportDocument, _write_doclang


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

    def test_large_documents_skip_page_scans_to_stay_compact(self):
        text = block("Text", "<p>Treść</p>", 0, [10, 60, 300, 90])
        document = ExportDocument("big.pdf", [(self.image, [text]) for _ in range(2)])

        with tempfile.TemporaryDirectory() as directory, patch(
            "skanllm_core.export.DOCLANG_PAGE_IMAGE_LIMIT", 1
        ):
            target = _write_doclang(document, Path(directory), "big")
            xml = target.read_text(encoding="utf-8")

        validate_doclang(xml)
        self.assertNotIn("data:image/", xml)
        self.assertIn("<text", xml)

    def test_streaming_export_writes_valid_doclang_for_many_pages(self):
        text = block("Text", "<p>Treść</p>", 0, [10, 60, 300, 90])
        document = ExportDocument("big.pdf", [(self.image, [text]) for _ in range(4)])

        with tempfile.TemporaryDirectory() as directory, patch(
            "skanllm_core.doclang.DOCLANG_STREAM_PAGES", 0
        ):
            target = _write_doclang(document, Path(directory), "big")
            xml = target.read_text(encoding="utf-8")

        validate_doclang(xml)
        self.assertEqual(xml.count("page_break"), 3)
        self.assertEqual(xml.count("<text"), 4)

    def test_shrink_rewrites_large_page_pngs_as_jpeg(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "big.dclg"
            target = Path(directory) / "small.dclg"
            scan = Image.effect_noise((1200, 1700), 64).convert("RGB")
            document = ExportDocument("big.pdf", [(scan, [block("Text", "<p>Treść</p>", 0, [10, 60, 300, 90])])])
            buffer = io.BytesIO()
            scan.save(buffer, format="PNG")
            png_uri = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
            xml = re.sub(r"data:image/jpeg;base64,[A-Za-z0-9+/=]+", png_uri, export_to_doclang(document))
            source.write_text(xml, encoding="utf-8")

            result = shrink_doclang_images(source, target, min_bytes=1)

            self.assertEqual(result["converted"], 1)
            xml = target.read_text(encoding="utf-8")
            validate_doclang(xml)
            self.assertIn("data:image/jpeg;base64,", xml)
            self.assertNotIn("data:image/png;base64,", xml)

    def test_page_scan_can_be_embedded_as_webp(self):
        document = ExportDocument("sample.pdf", [(self.image, [])])

        xml = export_to_doclang(document, page_webp=True)

        validate_doclang(xml)
        self.assertIn("data:image/webp;base64,", xml)

    def test_export_embeds_page_scan_loaded_from_disk(self):
        with tempfile.TemporaryDirectory() as directory:
            scan = Path(directory) / "page-0001.jpg"
            Image.new("RGB", (1200, 1700), "white").save(scan, format="JPEG")
            document = ExportDocument(
                "big.pdf",
                [(None, [block("Text", "<p>Treść</p>", 0, [10, 60, 300, 90])])],
                page_images=[scan],
            )

            xml = export_to_doclang(document)

        validate_doclang(xml)
        self.assertIn("data:image/jpeg;base64,", xml)
        self.assertIn("<text", xml)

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
        self.assertIn("data:image/jpeg;base64,", xml)
        self.assertGreaterEqual(xml.count("<picture>"), 1)
        self.assertIn('class="page-break"', doclang_to_html(xml)) if "<page_break" in xml else None

    def test_user_cover_becomes_the_first_doclang_page(self):
        with tempfile.TemporaryDirectory() as directory:
            cover = Path(directory) / "cover.png"
            Image.new("RGB", (400, 600), "red").save(cover)
            document = ExportDocument(
                "sample.pdf",
                [(self.image, [])],
                metadata=DocumentMetadata(cover=f"file:{cover}"),
            )
            xml = export_to_doclang(document, include_page_images=True)

        validate_doclang(xml)
        self.assertEqual(xml.count("<page_break"), 1)
        self.assertGreaterEqual(xml.count("<picture>"), 2)
        imported = doclang_to_export(xml, "sample.dclg")
        self.assertEqual(len(imported.pages), 2)
        self.assertEqual([getattr(item, "label", "") for item in imported.pages[0][1]], ["Picture"])
        self.assertTrue(getattr(imported.pages[0][1][0], "image_src", "") or getattr(imported.pages[0][1][0], "crop", None))

    def test_grounded_picture_is_exported_even_when_skipped(self):
        picture = block("Picture", "", 0, [10, 10, 300, 300], crop=Image.new("RGB", (40, 40), "blue"))
        picture.skipped = True
        document = ExportDocument("sample.pdf", [(self.image, [picture])])

        xml = export_to_doclang(document, include_page_images=False)
        validate_doclang(xml)

        self.assertEqual(xml.count("<picture>"), 1)
        self.assertIn("data:image/png;base64,", xml)

    def test_paragraphs_are_not_glued_together(self):
        document = ExportDocument(
            "sample.pdf",
            [(self.image, [block("Text", "<p>Pierwszy akapit.</p><p>Drugi akapit.</p>", 0, [10, 10, 300, 90])])],
        )

        xml = export_to_doclang(document, include_page_images=False)
        validate_doclang(xml)
        html = doclang_to_html(xml)

        self.assertNotIn("Pierwszy akapit.Drugi akapit.", html)
        self.assertIn("<p>Pierwszy akapit.</p>", html)
        self.assertIn("<p>Drugi akapit.</p>", html)

    def test_nested_list_keeps_parent_item(self):
        html = "<ul><li>Rodzic<ul><li>Dziecko</li></ul></li><li>Rodzeństwo</li></ul>"
        document = ExportDocument("sample.pdf", [(self.image, [block("ListGroup", html, 0, [10, 10, 300, 90])])])

        xml = export_to_doclang(document, include_page_images=False)
        validate_doclang(xml)
        rendered = doclang_to_html(xml)

        self.assertIn("Rodzic", rendered)
        self.assertIn("Dziecko", rendered)
        self.assertIn("Rodzeństwo", rendered)
        self.assertEqual(rendered.count("<ul>"), 2)

    def test_metadata_survives_round_trip(self):
        metadata = DocumentMetadata(kind="book", title="Rumo", author="Walter Moers", year="2008", language="pl")
        document = ExportDocument("sample.pdf", [(self.image, [])], metadata=metadata)

        xml = export_to_doclang(document, include_page_images=False)
        validate_doclang(xml)
        restored = doclang_to_export(xml, "sample.pdf")

        self.assertEqual(restored.metadata.title, "Rumo")
        self.assertEqual(restored.metadata.author, "Walter Moers")
        self.assertEqual(restored.metadata.year, "2008")
        self.assertEqual(restored.metadata.language, "pl")

    def test_property_elements_are_moved_before_text(self):
        from skanllm_core.doclang_rules import normalize_doclang

        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<doclang xmlns="https://www.doclang.ai/ns/v0" version="0.8">'
            '<head><default_resolution width="1000" height="1400"/></head>'
            '<text>1967 1968 1969<location value="10"/><location value="20"/>'
            '<location value="30"/><location value="40"/></text></doclang>'
        )

        fixed = normalize_doclang(xml)

        validate_doclang(fixed)
        self.assertLess(fixed.index("<location"), fixed.index("1967"))

    def test_markdown_pages_keep_structure(self):
        document = ExportDocument(
            "sample.pdf",
            [],
            markdown_pages=["## Rozdział\n\nTekst z **pogrubieniem**.\n\n- punkt pierwszy\n- punkt drugi"],
        )

        xml = export_to_doclang(document)
        validate_doclang(xml)
        rendered = doclang_to_html(xml)

        self.assertIn("<h2>Rozdział</h2>", rendered)
        self.assertIn("<strong>pogrubieniem</strong>", rendered)
        self.assertIn("<ul><li>punkt pierwszy</li><li>punkt drugi</li></ul>", rendered)
        self.assertNotIn("**", rendered)

    def test_validation_accepts_text_nodes_above_parser_buffer_limit(self):
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<doclang xmlns="https://www.doclang.ai/ns/v0" version="0.8">'
            '<head><default_resolution width="100" height="100"/></head>'
            "<text>" + "a" * 12_000_000 + "</text></doclang>"
        )

        validate_doclang(xml)

    def test_invalid_xml_raises_validation_error(self):
        with self.assertRaises(DocLangValidationError):
            validate_doclang('<doclang xmlns="https://www.doclang.ai/ns/v0" version="0.8"><bad/></doclang>')


if __name__ == "__main__":
    unittest.main()

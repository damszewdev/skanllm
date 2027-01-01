import base64
import io
import re
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw

from skanllm_core.export import DocumentMetadata, ExportDocument, TocEntry, export_documents, _prepare_pandoc_html, _split_html_for_pandoc, convert_html, cover_from_source, document_cover, export_document, import_html_document, merge_html_files, render_html, safe_stem
from skanllm_core.flow import fix_document_flow
from skanllm_core.ocr import LayoutBlock

_REAL_RUN = subprocess.run


def block(label, html="", order=0, polygon=None, skipped=False):
    polygon = polygon or [[0, 0], [10, 0], [10, 10], [0, 10]]
    xs = [point[0] for point in polygon]
    ys = [point[1] for point in polygon]
    return SimpleNamespace(
        label=label,
        html=html,
        reading_order=order,
        polygon=polygon,
        bbox=[min(xs), min(ys), max(xs), max(ys)],
        skipped=skipped,
        error=False,
    )


class ExportTests(unittest.TestCase):
    def test_html_embeds_cropped_image_and_layout(self):
        image = Image.new("RGB", (400, 200), "white")
        ImageDraw.Draw(image).rectangle((40, 20, 200, 120), fill="black")
        picture = block("Picture", order=0, polygon=[[40, 20], [200, 20], [200, 120], [40, 120]], skipped=True)
        text = block("Text", '<h2>Tytuł</h2><p>Treść<script>alert(1)</script></p>', order=1, polygon=[[20, 140], [300, 140], [300, 180], [20, 180]])
        document = ExportDocument("test.pdf", [(image, [text, picture])])

        html = render_html("test", [document])

        self.assertIn("data:image/png;base64,", html)
        self.assertIn('data-label="Picture"', html)
        self.assertIn('width="40.00%"', html)
        self.assertIn("left:10.0000%", html)
        self.assertIn("top:10.0000%", html)
        self.assertIn("Tytuł", html)
        self.assertNotIn("<script", html)

    def test_html_crops_pictures_from_page_scan_on_disk(self):
        with tempfile.TemporaryDirectory() as directory:
            scan = Path(directory) / "page-0001.jpg"
            Image.new("RGB", (900, 1200), "gray").save(scan, format="JPEG")
            text = block("Text", "<p>Treść</p>", order=0, polygon=[[90, 120], [810, 120], [810, 240], [90, 240]])
            picture = block("Picture", order=1, polygon=[[90, 300], [300, 300], [300, 500], [90, 500]])
            document = ExportDocument(
                "big.pdf",
                [(None, [text, picture])],
                layout=True,
                page_images=[scan],
            )

            html = render_html("big", [document])

        self.assertIn("data:image/png;base64,", html)
        self.assertIn('data-label="Picture"', html)
        self.assertIn('class="ocr-page"', html)
        self.assertIn("aspect-ratio:900/1200", html)
        self.assertIn("left:10.0000%", html)

    def test_html_toc_can_be_disabled(self):
        image = Image.new("RGB", (100, 100), "white")
        document = ExportDocument(
            "doc.pdf",
            [(image, [block("SectionHeader", "<h1>Rozdział</h1>", 0)])],
            toc_entries=[TocEntry(1, "Rozdział", "flow-0", 1)],
        )

        with_toc = render_html("doc", [document])
        without_toc = render_html("doc", [document], toc=False)

        self.assertIn('<nav class="skanllm-toc"', with_toc)
        self.assertNotIn('<nav class="skanllm-toc"', without_toc)
        self.assertIn("Rozdział", without_toc)

    def test_html_includes_document_metadata(self):
        image = Image.new("RGB", (100, 100), "white")
        metadata = DocumentMetadata(
            kind="book",
            title="Rumo i cuda w ciemnościach",
            author="Walter Moers",
            publisher="Wydawnictwo Dolnośląskie",
            year="2008",
            identifier="978837...",
            language="pl",
        )
        document = ExportDocument("rumo.pdf", [(image, [block("Text", "<p>Treść</p>")])], metadata=metadata)

        html = render_html("rumo", [document])

        self.assertIn('<html lang="pl">', html)
        self.assertIn("<title>Rumo i cuda w ciemnościach</title>", html)
        self.assertIn('<meta name="author" content="Walter Moers">', html)
        self.assertIn('<meta name="dcterms.publisher" content="Wydawnictwo Dolnośląskie">', html)
        self.assertIn('<h1 class="document-title">Rumo i cuda w ciemnościach</h1>', html)
        self.assertIn("Walter Moers · Wydawnictwo Dolnośląskie · 2008", html)

    def test_epub_uses_first_page_as_cover(self):
        image = Image.new("RGB", (100, 150), "white")
        document = ExportDocument("book.pdf", [(image, [block("Text", "<p>Treść</p>")])])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            commands = []

            def run(command, **kwargs):
                if "--output" not in command:
                    return _REAL_RUN(command, **kwargs)
                commands.append(command)
                cover = Path(command[command.index("--epub-cover-image") + 1])
                self.assertTrue(cover.exists())
                with Image.open(cover) as opened:
                    self.assertEqual(opened.size, (100, 150))
                output = Path(command[command.index("--output") + 1])
                output.write_bytes(b"epub")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with patch("skanllm_core.export._pandoc", return_value=("pandoc", None)), patch("skanllm_core.export.subprocess.run", side_effect=run):
                export_document(document, root, "epub")

        self.assertIn("--epub-cover-image", commands[0])

    def test_epub_uses_explicit_cover_for_markdown_style_documents(self):
        image = Image.new("RGB", (2000, 3000), "white")
        document = ExportDocument("text.pdf", [(None, [block("Text", "<p>Treść</p>")])], cover=image)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            commands = []

            def run(command, **kwargs):
                if "--output" not in command:
                    return _REAL_RUN(command, **kwargs)
                commands.append(command)
                cover = Path(command[command.index("--epub-cover-image") + 1])
                with Image.open(cover) as opened:
                    self.assertEqual(opened.format, "JPEG")
                    self.assertLessEqual(max(opened.size), 1600)
                output = Path(command[command.index("--output") + 1])
                output.write_bytes(b"epub")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with patch("skanllm_core.export._pandoc", return_value=("pandoc", None)), patch("skanllm_core.export.subprocess.run", side_effect=run):
                export_document(document, root, "epub")

        self.assertIn("--epub-cover-image", commands[0])

    def test_epub_without_page_image_has_no_cover(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.html"
            source.write_text("<html><body><p>Treść</p></body></html>", encoding="utf-8")
            commands = []

            def run(command, **kwargs):
                if "--output" not in command:
                    return _REAL_RUN(command, **kwargs)
                commands.append(command)
                output = Path(command[command.index("--output") + 1])
                output.write_bytes(b"epub")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with patch("skanllm_core.export._pandoc", return_value=("pandoc", None)), patch("skanllm_core.export.subprocess.run", side_effect=run):
                convert_html([source], root / "result.epub", "epub")

        self.assertNotIn("--epub-cover-image", commands[0])

    @unittest.skipIf(shutil.which("pandoc") is None, "pandoc is not installed")
    def test_epub_toc_nests_chapters_under_parts(self):
        image = Image.new("RGB", (400, 600), "white")
        blocks = [
            block("SectionHeader", "<p>Księga pierwsza Nadświat</p>", 0, polygon=[[100, 100], [900, 100], [900, 160], [100, 160]]),
            block("SectionHeader", "<p>I Srebrna Nić</p>", 1, polygon=[[100, 200], [900, 200], [900, 260], [100, 260]]),
            block("SectionHeader", "<p>II Hel</p>", 2, polygon=[[100, 300], [900, 300], [900, 360], [100, 360]]),
        ]
        document = ExportDocument("toc.pdf", [(image, blocks)])
        fix_document_flow(document)

        with tempfile.TemporaryDirectory() as directory:
            target = export_document(document, Path(directory), "epub", stem="toc", webp_images=False)
            with zipfile.ZipFile(target) as archive:
                nav = archive.read("EPUB/nav.xhtml").decode("utf-8")

        part = re.search(r'<a [^>]*>Księga pierwsza - Nadświat</a><ol class="toc">', nav)
        chapter = re.search(r'<a [^>]*>I\. Srebrna Nić</a>', nav)
        self.assertIsNotNone(part)
        self.assertIsNotNone(chapter)
        self.assertGreater(chapter.start(), part.end())

    def test_chunked_html_keeps_title_and_toc_in_first_chunk(self):
        html = (
            "<!doctype html><html><head><title>Książka</title></head><body>"
            '<h1 class="document-title">Książka</h1>'
            '<nav class="skanllm-toc">Spis treści</nav>'
            '<section class="ocr-page reflow">1</section>'
            '<section class="ocr-page reflow">2</section>'
            '<section class="ocr-page reflow">3</section>'
            "</body></html>"
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "book.html"
            source.write_text(html, encoding="utf-8")

            chunks = _split_html_for_pandoc(source, root, 1)

            self.assertEqual(len(chunks), 3)
            first = chunks[0].read_text(encoding="utf-8")
            self.assertIn('class="document-title"', first)
            self.assertIn('class="skanllm-toc"', first)
            self.assertNotIn('class="document-title"', chunks[1].read_text(encoding="utf-8"))

    def test_prepare_pandoc_html_unwraps_page_sections(self):
        content = (
            b"<html><body>"
            b'<section class="ocr-page reflow"><article class="ocr-block"><h1 id="p">Part</h1></article></section>'
            b'<section class="ocr-page reflow"><article class="ocr-block"><h2 id="c">Chapter</h2></article></section>'
            b"</body></html>"
        )
        with tempfile.TemporaryDirectory() as directory:
            prepared, image_index = _prepare_pandoc_html(content, Path(directory), 1)

        self.assertIn(b'<h1 id="p">Part</h1>', prepared)
        self.assertIn(b'<h2 id="c">Chapter</h2>', prepared)
        self.assertNotIn(b"<section", prepared)
        self.assertNotIn(b"</section>", prepared)
        self.assertEqual(image_index, 1)

    def test_export_generates_toc_without_fix_flow(self):
        image = Image.new("RGB", (100, 150), "white")
        document = ExportDocument(
            "book.pdf",
            [(image, [block("SectionHeader", "<p>Rozdział 1</p>")])],
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            commands = []

            def run(command, **kwargs):
                if "--output" not in command:
                    return _REAL_RUN(command, **kwargs)
                commands.append(command)
                output = Path(command[command.index("--output") + 1])
                output.write_bytes(b"epub")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with patch("skanllm_core.export._pandoc", return_value=("pandoc", None)), patch("skanllm_core.export.subprocess.run", side_effect=run):
                export_document(document, root, "epub")

        self.assertIn("--toc", commands[0])

    def test_import_html_document_roundtrip(self):
        image = Image.new("RGB", (400, 200), "white")
        ImageDraw.Draw(image).rectangle((40, 20, 200, 120), fill="black")
        picture = block("Picture", order=0, polygon=[[40, 20], [200, 20], [200, 120], [40, 120]], skipped=True)
        heading = block("SectionHeader", "<p>Rozdział 1</p>", order=1, polygon=[[20, 140], [300, 140], [300, 180], [20, 180]])
        text = block("Text", "<p>Treść rozdziału.</p>", order=2, polygon=[[20, 180], [300, 180], [300, 240], [20, 240]])
        document = ExportDocument(
            "book.pdf",
            [(image, [picture, heading, text])],
            metadata=DocumentMetadata(kind="book", title="Import", author="Autor", language="pl"),
        )

        imported = import_html_document("book.html", render_html("book", [document]))

        self.assertEqual(imported.metadata.title, "Import")
        self.assertEqual(imported.metadata.author, "Autor")
        self.assertEqual(len(imported.pages), 1)
        self.assertEqual([item.label for item in imported.pages[0][1]], ["Picture", "SectionHeader", "Text"])
        self.assertIsNone(imported.cover)
        self.assertIn("Treść rozdziału.", render_html("book", [imported]))

    def test_imported_webp_image_keeps_original_data_uri(self):
        buffer = io.BytesIO()
        Image.new("RGB", (2, 2), "red").save(buffer, format="WEBP")
        source_uri = "data:image/webp;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
        html = (
            '<!doctype html><html><head><title>Import</title></head><body>'
            '<section class="ocr-page reflow">'
            '<article class="ocr-block" data-label="Picture" data-bbox="0 0 10 10">'
            f'<img src="{source_uri}" alt="Obraz">'
            "</article></section></body></html>"
        )

        imported = import_html_document("import.html", html)
        rendered = render_html("import", [imported], webp_images=False)

        self.assertIn(source_uri, rendered)
        self.assertNotIn("data:image/png", rendered)

    def test_pandoc_receives_document_metadata(self):
        metadata = DocumentMetadata(kind="book", title="Tytuł", author="Autor", year="2026", language="pl")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.html"
            source.write_text("<html><body><p>Treść</p></body></html>", encoding="utf-8")
            commands = []

            def run(command, **kwargs):
                if "--output" not in command:
                    return _REAL_RUN(command, **kwargs)
                commands.append(command)
                output = Path(command[command.index("--output") + 1])
                output.write_bytes(b"docx")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with patch("skanllm_core.export._pandoc", return_value=("pandoc", None)), patch("skanllm_core.export.subprocess.run", side_effect=run):
                convert_html([source], root / "result.docx", "docx", metadata=metadata)

        self.assertIn("--metadata=title:Tytuł", commands[0])
        self.assertIn("--metadata=author:Autor", commands[0])
        self.assertIn("--metadata=date:2026", commands[0])

    def test_html_can_omit_grounded_images(self):
        image = Image.new("RGB", (400, 200), "white")
        picture = block("Picture", order=0, polygon=[[40, 20], [200, 20], [200, 120], [40, 120]], skipped=True)
        text = block("Text", "<p>Treść</p>", order=1)
        document = ExportDocument("test.pdf", [(image, [text, picture])])

        html = render_html("test", [document], include_images=False)

        self.assertNotIn("data:image/", html)
        self.assertIn("Treść", html)

    def test_grounded_blocks_use_precropped_image_without_page(self):
        crop = Image.new("RGB", (40, 30), "white")
        polygon = [[0, 0], [100, 0], [100, 100], [0, 100]]
        picture = LayoutBlock(
            "Picture",
            [0, 0, 100, 100],
            polygon,
            "",
            0,
            skipped=True,
            crop=crop,
            description="Opis obrazu",
            width_percent=50.0,
        )
        text = LayoutBlock("Text", [0, 0, 100, 100], polygon, "<p>Treść</p>", 1)
        document = ExportDocument("test.pdf", [(None, [picture, text])], layout=False)

        html = render_html("test", [document])

        self.assertIn("data:image/png;base64,", html)
        self.assertIn('width="50.00%"', html)
        self.assertIn('style="width:50.00%;max-width:100%;height:auto"', html)
        self.assertIn("<figcaption>Opis obrazu</figcaption>", html)
        self.assertIn("ocr-page reflow", html)
        self.assertIn("Treść", html)

    def test_two_bit_output_images_and_cover_are_palette_png(self):
        image = Image.new("RGB", (120, 160))
        pixels = image.load()
        for y in range(160):
            for x in range(120):
                value = (x * 2 + y) % 256
                pixels[x, y] = (value, value, value)
        picture = block("Picture", order=0, polygon=[[10, 20], [100, 20], [100, 120], [10, 120]], skipped=True)
        document = ExportDocument("scan.pdf", [(image, [picture])])
        html = render_html("scan", [document], two_bit_images=True)
        crop_uri = re.search(r'data:image/(?:png|jpeg);base64,([A-Za-z0-9+/=]+)', html)
        self.assertIsNotNone(crop_uri)
        crop = Image.open(io.BytesIO(base64.b64decode(crop_uri.group(1))))
        self.assertLessEqual(len(crop.convert("RGB").getcolors(maxcolors=16) or []), 16)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cover = root / "cover.png"
            Image.new("RGB", (200, 300), "red").save(cover)
            target = export_documents(
                [document],
                root,
                "html",
                "book",
                metadata=DocumentMetadata(cover=f"file:{cover}"),
                two_bit_cover=True,
            )
            page = target.read_text(encoding="utf-8")
            self.assertIn('class="cover-page"', page)
            cover_match = re.search(r'src="data:image/png;base64,([A-Za-z0-9+/=]+)"', page)
            self.assertIsNotNone(cover_match)
            png = base64.b64decode(cover_match.group(1))
            self.assertLessEqual(png[24], 2)

            doclang = export_document(document, root, "doclang", two_bit_images=True)
            xml = doclang.read_text(encoding="utf-8")
            page_uri = re.search(r'data:image/png;base64,([A-Za-z0-9+/=]+)', xml)
            self.assertIsNotNone(page_uri)
            page_png = base64.b64decode(page_uri.group(1))
            self.assertLessEqual(page_png[24], 2)

    def test_quantize_two_bit_input_is_grayscale_rgb(self):
        from skanllm_core.image_ops import quantize_two_bit

        image = Image.new("RGB", (20, 20), (200, 100, 50))
        quantized = quantize_two_bit(image)
        self.assertEqual(quantized.mode, "RGB")
        self.assertEqual(len(quantized.getcolors(maxcolors=16) or []), 1)
        palette = quantize_two_bit(image, output=True)
        self.assertEqual(palette.mode, "P")
        buffer = io.BytesIO()
        palette.save(buffer, format="PNG")
        self.assertLessEqual(buffer.getvalue()[24], 2)

    def test_html_preserves_table_and_math(self):
        image = Image.new("RGB", (100, 100), "white")
        table = block("Table", "<table><tr><th>A</th></tr><tr><td>1</td></tr></table>")
        equation = block("Equation", "<math>x^2 + y^2</math>", order=1)
        document = ExportDocument("test", [(image, [table, equation])])

        html = render_html("test", [document], layout=False)

        self.assertIn("<table", html)
        self.assertIn("$$", html)
        self.assertIn("x^2 + y^2", html)

    def test_export_document_writes_html_with_safe_name(self):
        image = Image.new("RGB", (100, 100), "white")
        document = ExportDocument("folder/raport z polskimi znakami.pdf", [(image, [block("Text", "<p>OK</p>")])])
        with tempfile.TemporaryDirectory() as directory:
            target = export_document(document, Path(directory), "html")
            self.assertTrue(target.is_file())
            self.assertIn("OK", target.read_text(encoding="utf-8"))

    def test_odt_contains_static_toc_and_heading_bookmark(self):
        image = Image.new("RGB", (100, 100), "white")
        heading = block("SectionHeader", '<h1 id="flow-0">Rozdział 1</h1>')
        document = ExportDocument(
            "test.pdf",
            [(image, [heading])],
            toc_entries=[TocEntry(1, "Rozdział 1", "flow-0", 1)],
        )
        with tempfile.TemporaryDirectory() as directory:
            target = export_document(document, Path(directory), "odt")
            with zipfile.ZipFile(target) as archive:
                content = archive.read("content.xml").decode("utf-8")

        self.assertGreaterEqual(content.count("Rozdział 1"), 2)
        self.assertIn('text:name="flow-0"', content)
        self.assertNotIn("text:table-of-content", content)

    def test_export_document_uses_explicit_batch_stem(self):
        image = Image.new("RGB", (100, 100), "white")
        document = ExportDocument("raport.pdf", [(image, [block("Text", "<p>OK</p>")])])
        with tempfile.TemporaryDirectory() as directory:
            target = export_document(document, Path(directory), "html", stem="raport.v2")
            self.assertEqual(target.name, "raport.v2.html")
            self.assertIn("raport.pdf", target.read_text(encoding="utf-8"))

    def test_merge_html_files_keeps_document_content(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first.html"
            second = root / "second.html"
            first.write_text("<html><body><h1>Pierwszy</h1></body></html>", encoding="utf-8")
            second.write_text("<html><body><h1>Drugi</h1></body></html>", encoding="utf-8")
            merged = merge_html_files([first, second], root / "merged.html", "Zbiór")
            content = merged.read_text(encoding="utf-8")
            self.assertIn("Pierwszy", content)
            self.assertIn("Drugi", content)
            self.assertIn("Zbiór", content)

    def test_text_document_renders_reflow_html(self):
        document = ExportDocument("scan.pdf", [], markdown_pages=["# Tytuł", "Treść"])
        with patch("skanllm_core.export._pandoc_markdown_html", return_value='<section class="ocr-page reflow">OK</section>'):
            html = render_html("scan", [document])
        self.assertIn('class="ocr-page reflow"', html)
        self.assertIn("OK", html)
        self.assertNotIn('class="ocr-page" data-page', html)

    def test_html_lists_do_not_repeat_markers(self):
        image = Image.new("RGB", (100, 100), "white")
        document = ExportDocument(
            "listy.pdf",
            [(image, [block("ListGroup", "<ul><li>• punkt</li></ul><ol><li>1. krok</li></ol>")])],
        )
        html = render_html("listy", [document])
        self.assertIn("<ul><li>punkt</li></ul>", html)
        self.assertIn("<ol><li>krok</li></ol>", html)
        self.assertNotIn("<li>•", html)
        self.assertNotIn("<li>1.", html)

    def test_webp_images_use_caesiumclt(self):
        image = Image.new("RGB", (100, 100), "white")
        document = ExportDocument("scan.pdf", [(image, [block("Picture", "")])])
        commands = []

        def run(command, **kwargs):
            commands.append(command)
            output = Path(command[command.index("-o") + 1])
            output.mkdir(parents=True, exist_ok=True)
            for value in command:
                if value.endswith(".png"):
                    (output / f"{Path(value).stem}.webp").write_bytes(b"webp-bytes")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with patch("skanllm_core.export.shutil.which", return_value="/usr/bin/caesiumclt"), patch("skanllm_core.export.subprocess.run", side_effect=run):
            html = render_html("scan", [document], webp_images=True)

        self.assertIn("data:image/webp;base64,", html)
        self.assertIn("--format", commands[0])
        self.assertIn("webp", commands[0])

    def test_pandoc_splits_html_and_externalizes_images(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.html"
            image_data = base64.b64encode(b"image-bytes").decode("ascii")
            sections = []
            for number in range(1, 6):
                content = f"Strona {number}"
                if number == 1:
                    content += (
                        '<article class="ocr-block" style="left:1%" data-label="Picture" data-bbox="0 0 1 1">'
                        f'<img src="data:image/png;base64,{image_data}" alt="Obraz"></article>'
                        '<article class="ocr-block" data-label="ListGroup"><ul><li>• punkt</li></ul><ol><li>1. krok</li></ol></article>'
                    )
                sections.append(f'<section class="ocr-page" data-page="{number}">{content}</section>')
            source.write_text(
                '<html><head><title>Scan</title></head><body><nav class="skanllm-toc"><h1>Spis treści</h1><ul><li><a href="#flow-0">Rozdział</a></li></ul></nav>'
                + "".join(sections)
                + "</body></html>",
                encoding="utf-8",
            )
            commands = []

            def run(command, **kwargs):
                commands.append(command)
                inputs = [Path(value) for value in command if value.endswith(".html")]
                prepared = inputs[0].read_text(encoding="utf-8")
                self.assertIn('src="media/image-0001.png"', prepared)
                self.assertNotIn("data:image", prepared)
                self.assertNotIn("data-label", prepared)
                self.assertNotIn("data-bbox", prepared)
                self.assertNotIn("style=", prepared)
                self.assertNotIn("<li>•", prepared)
                self.assertNotIn("<li>1.", prepared)
                self.assertNotIn("skanllm-toc", prepared)
                self.assertIn("--toc", command)
                resource_arg = next(value for value in command if value.startswith("--resource-path="))
                resource_root = Path(resource_arg.split("=", 1)[1])
                self.assertEqual((resource_root / "media/image-0001.png").read_bytes(), b"image-bytes")
                output = Path(command[command.index("--output") + 1])
                output.write_bytes(b"docx")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with patch("skanllm_core.export._pandoc", return_value=("pandoc", None)), patch("skanllm_core.export.subprocess.run", side_effect=run):
                target = convert_html([source], root / "result.docx", "docx", chunk_pages=2, toc=True)

            self.assertEqual(target.read_bytes(), b"docx")
            self.assertIn("--file-scope", commands[0])
            inputs = [value for value in commands[0] if value.endswith(".html")]
            self.assertEqual(len(inputs), 3)

    def test_pdf_toc_is_embedded_and_restored_from_html(self):
        image = Image.new("RGB", (100, 100), "white")
        document = ExportDocument(
            "book.pdf",
            [(image, [block("Text", "<p>Treść</p>")])],
            pdf_toc=[
                TocEntry(1, "Część I. Wstęp", "pdf-0", 3),
                TocEntry(2, "1. Rozdział", "pdf-1", 4),
            ],
        )

        html = render_html("book", [document])
        self.assertIn('id="skanllm-pdf-toc"', html)
        imported = import_html_document("book.html", html)

        self.assertEqual(
            [(entry.level, entry.text, entry.page) for entry in imported.pdf_toc or []],
            [(1, "Część I. Wstęp", 3), (2, "1. Rozdział", 4)],
        )

    def test_export_writes_valid_doclang_sidecar(self):
        from skanllm_core.doclang import validate_doclang

        image = Image.new("RGB", (100, 100), "white")
        document = ExportDocument("book.pdf", [(image, [block("Text", "<p>Treść</p>")])])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = export_document(document, root, "html")
            sidecar = root / "book.dclg"
            self.assertTrue(target.exists())
            self.assertTrue(sidecar.exists())
            validate_doclang(sidecar.read_text(encoding="utf-8"))

    def test_export_document_supports_doclang_format(self):
        image = Image.new("RGB", (100, 100), "white")
        document = ExportDocument("book.pdf", [(image, [block("Text", "<p>Treść</p>")])])
        with tempfile.TemporaryDirectory() as directory:
            target = export_document(document, Path(directory), "doclang")
            self.assertEqual(target.suffix, ".dclg")
            self.assertIn("<doclang", target.read_text(encoding="utf-8"))

    def test_safe_stem_removes_path_separators(self):
        self.assertEqual(safe_stem("folder/raport 1.pdf"), "raport_1")


class HeadingLevelTests(unittest.TestCase):
    def test_heading_levels_follow_generated_toc(self):
        from skanllm_core.export import _align_heading_levels

        html = b'<h3 id="part">Part</h3><h1 id="chapter">Chapter</h1><h2 id="other">Other</h2>'
        aligned = _align_heading_levels(html, {"part": 1, "chapter": 2})

        self.assertIn(b'<h1 id="part">Part</h1>', aligned)
        self.assertIn(b'<h2 id="chapter">Chapter</h2>', aligned)
        self.assertIn(b'<h2 id="other">Other</h2>', aligned)


class CoverTests(unittest.TestCase):
    def test_cover_defaults_to_first_scanned_page_not_an_ocr_picture(self):
        page = Image.new("RGB", (1200, 1700), "white")
        picture = Image.new("RGB", (200, 200), "red")
        document = ExportDocument("book.pdf", [(page, [])], cover=picture)

        self.assertIs(document_cover(None, [document]), page)
        self.assertIs(document_cover(DocumentMetadata(), [document]), page)

    def test_explicit_cover_is_first_page_in_html(self):
        image = Image.new("RGB", (120, 160), "white")
        document = ExportDocument("book.pdf", [(image, [block("Text", "<p>Treść</p>")])])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cover = root / "cover.png"
            Image.new("RGB", (200, 300), "red").save(cover)
            document.metadata = DocumentMetadata(cover=f"file:{cover}")
            target = export_document(document, root, "html")
            html = target.read_text(encoding="utf-8")

        self.assertIn('class="cover-page"', html)
        self.assertIn("data:image/jpeg;base64,", html)
        self.assertLess(html.index("cover-page"), html.index('<h1 class="document-title"'))

    def test_reexport_metadata_keeps_generated_fields_from_documents(self):
        image = Image.new("RGB", (120, 160), "white")
        document = ExportDocument(
            "book.pdf",
            [(image, [block("Text", "<p>Treść</p>")])],
            metadata=DocumentMetadata(title="Wygenerowany tytuł", author="Autor z tekstu", language="pl"),
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = export_documents(
                [document],
                root,
                "html",
                "book",
                metadata=DocumentMetadata(language="pl"),
            )
            html = target.read_text(encoding="utf-8")

        self.assertIn("<title>Wygenerowany tytuł</title>", html)
        self.assertIn('content="Autor z tekstu"', html)

    def test_explicit_cover_survives_reexport_without_document_metadata(self):
        image = Image.new("RGB", (120, 160), "white")
        document = ExportDocument("book.pdf", [(image, [block("Text", "<p>Treść</p>")])])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cover = root / "cover.png"
            Image.new("RGB", (200, 300), "red").save(cover)
            target = export_documents(
                [document],
                root,
                "html",
                "book",
                metadata=DocumentMetadata(cover=f"file:{cover}", title="Książka"),
            )
            html = target.read_text(encoding="utf-8")

        self.assertIn('class="cover-page"', html)
        self.assertIn("<title>Książka</title>", html)

    @unittest.skipIf(shutil.which("pandoc") is None, "pandoc is not installed")
    def test_explicit_cover_is_embedded_in_docx_and_odt(self):
        image = Image.new("RGB", (120, 160), "white")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cover = root / "cover.png"
            Image.new("RGB", (200, 300), "red").save(cover)
            for output_format, folder in (("docx", "word/media/"), ("odt", "Pictures/")):
                document = ExportDocument(
                    "book.pdf",
                    [(image, [block("Text", "<p>Treść</p>")])],
                    metadata=DocumentMetadata(cover=f"file:{cover}"),
                )
                target = export_document(document, root, output_format)
                with zipfile.ZipFile(target) as archive:
                    media = [name for name in archive.namelist() if name.startswith(folder)]
                self.assertTrue(media, output_format)

    def test_epub_cover_is_not_duplicated_in_the_body(self):
        image = Image.new("RGB", (120, 160), "white")
        document = ExportDocument("book.pdf", [(image, [block("Text", "<p>Treść</p>")])])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cover = root / "cover.png"
            Image.new("RGB", (200, 300), "red").save(cover)
            document.metadata = DocumentMetadata(cover=f"file:{cover}")
            with patch("skanllm_core.export.convert_html", return_value=root / "book.epub"):
                export_document(document, root, "epub")
            html = (root / "book.html").read_text(encoding="utf-8")

        self.assertNotIn('class="cover-page"', html)

    def test_cover_can_be_picked_from_a_file(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "okladka.png"
            Image.new("RGB", (300, 420), "blue").save(source)
            document = ExportDocument("book.pdf", [(Image.new("RGB", (1200, 1700), "white"), [])])
            metadata = DocumentMetadata(cover=f"file:{source}")

            cover = document_cover(metadata, [document])

            self.assertEqual(cover.size, (300, 420))
            self.assertEqual(cover_from_source(f"file:{source}").size, (300, 420))

    def test_missing_cover_file_is_reported(self):
        from skanllm_core.export import ExportError

        with self.assertRaises(ExportError):
            cover_from_source("file:/nonexistent/skanllm-cover.png")


class OcrFormatToggleTests(unittest.TestCase):
    def test_skips_html_and_doclang_when_disabled(self):
        document = ExportDocument("book.pdf", [(Image.new("RGB", (300, 400), "white"), [block("Text", "<p>Treść</p>")])])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def run(command, **kwargs):
                if "--output" not in command:
                    return _REAL_RUN(command, **kwargs)
                Path(command[command.index("--output") + 1]).write_bytes(b"epub")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with patch("skanllm_core.export._pandoc", return_value=("pandoc", None)), patch(
                "skanllm_core.export.subprocess.run", side_effect=run
            ):
                export_document(document, root, "epub", stem="book", keep_ocr_formats=False)

            self.assertTrue((root / "book.epub").is_file())
            self.assertFalse((root / "book.html").exists())
            self.assertFalse((root / "book.dclg").exists())


if __name__ == "__main__":
    unittest.main()

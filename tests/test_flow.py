import io
import json
import re
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from bs4 import BeautifulSoup
from PIL import Image

from skanllm_core.export import DocumentMetadata, ExportDocument, TocEntry, render_html
from skanllm_core.flow import (
    FlowEditor,
    FlowPaused,
    QWEN_MODEL,
    _sentence_case,
    document_markdown,
    document_toc,
    editor_model,
    fix_document_flow,
    fix_documents_flow,
)


class ReadOnlyBboxBlock(SimpleNamespace):
    @property
    def bbox(self):
        return list(self.box)


class FakeListValidator:
    def __init__(self, levels=None, error=None):
        self.levels = levels or {}
        self.error = error
        self.calls = []
        self.request_count = 0
        self.last_error = None

    def list_levels(self, groups):
        self.calls.append(groups)
        self.request_count += 1
        if self.error:
            self.last_error = self.error
            return {}
        return self.levels

    def order_page(self, page, blocks, size):
        return None

    def merge_pairs(self, candidates, pages):
        return set()


class FakeOrderValidator(FakeListValidator):
    def __init__(self, order):
        super().__init__()
        self.order = order
        self.order_calls = []

    def order_page(self, page, blocks, size):
        self.order_calls.append(page)
        return self.order


class FakeImageValidator(FakeListValidator):
    def __init__(self, decisions):
        super().__init__()
        self.decisions = decisions
        self.image_calls = []

    def image_breaks(self, groups):
        self.image_calls.append(groups)
        self.request_count += 1
        return self.decisions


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
        self.assertEqual([item.label for item in document.pages[0][1]], ["TOCPlaceholder", "SectionHeader", "Text"])
        self.assertIn("To jest zdanie które trwa.", document.pages[0][1][2].html)
        self.assertEqual([entry.text for entry in document.toc_entries], ["Rozdział 1"])

    def test_fixes_dict_disables_individual_corrections(self):
        image = Image.new("RGB", (1000, 1400), "white")
        pages = []
        for number in range(4):
            pages.append(
                (
                    image,
                    [
                        block("PageHeader", "<p>Powtarzany nagłówek</p>", 0, (100, 20, 900, 60)),
                        block("Text", "<p>Treść.</p>", 1),
                        block("PageFooter", f"<p>Strona {number + 1}</p>", 2, (100, 1340, 900, 1380)),
                    ],
                )
            )
        document = ExportDocument("test.pdf", pages)

        report = fix_document_flow(document, fixes={"page_furniture": False})

        self.assertEqual(report.repeated_removed, 0)
        self.assertEqual(len(document.pages[0][1]), 3)

    def test_dialogue_in_list_is_rendered_as_paragraphs(self):
        image = Image.new("RGB", (1000, 1400), "white")
        dialogue = (
            "<ul><li>– Co jest?</li>"
            "<li>– Nie wiem – powiedział Rumo.</li></ul>"
        )
        document = ExportDocument("dialog.pdf", [(image, [block("Text", dialogue, 0)])])

        report = fix_document_flow(document)
        html = render_html("dialog", [document])
        soup = BeautifulSoup(html, "html.parser")

        self.assertEqual(report.dialogue_unlisted, 1)
        self.assertIsNone(soup.find("ul"))
        self.assertIn("Co jest?", html)
        self.assertIn("powiedział Rumo", html)

    def test_imported_text_dialogue_list_is_unlisted(self):
        image = Image.new("RGB", (1000, 1400), "white")
        dialogue = (
            "<ul><li>Cześć – przemówiła istota.</li>"
            "<li>Trzy istoty. Wszystkie nieumyte.</li></ul>"
        )
        document = ExportDocument(
            "import.pdf",
            [(image, [block("Text", dialogue, 0, imported=True)])],
        )

        report = fix_document_flow(document)
        html = render_html("import", [document])
        soup = BeautifulSoup(html, "html.parser")

        self.assertGreaterEqual(report.dialogue_unlisted, 1)
        self.assertIsNone(soup.find("ul"))
        self.assertIn("Cześć – przemówiła istota.", html)
        self.assertIn("Trzy istoty. Wszystkie nieumyte.", html)

    def test_imported_text_single_item_list_is_unlisted(self):
        image = Image.new("RGB", (1000, 1400), "white")
        document = ExportDocument(
            "import.pdf",
            [(image, [block("Text", "<ul><li>Trzy istoty. Wszystkie nieumyte.</li></ul>", 0, imported=True)])],
        )

        report = fix_document_flow(document)
        html = render_html("import", [document])

        self.assertGreaterEqual(report.dialogue_unlisted, 1)
        self.assertIsNone(BeautifulSoup(html, "html.parser").find("ul"))
        self.assertIn("Trzy istoty. Wszystkie nieumyte.", html)

    def test_imported_catalogue_list_stays_a_list(self):
        image = Image.new("RGB", (1000, 1400), "white")
        catalogue = (
            "<ul><li>jabłka</li><li>gruszki</li><li>śliwki</li>"
            "<li>wiśnie</li><li>morele</li></ul>"
        )
        document = ExportDocument(
            "katalog.pdf",
            [(image, [block("ListGroup", catalogue, 0, imported=True)])],
        )

        report = fix_document_flow(document)
        soup = BeautifulSoup(render_html("katalog", [document]), "html.parser")

        self.assertEqual(report.dialogue_unlisted, 0)
        self.assertIsNotNone(soup.find("ul"))
        self.assertEqual(len(soup.find_all("li")), 5)

    def test_imported_dialogue_list_group_is_unlisted(self):
        image = Image.new("RGB", (1000, 1400), "white")
        dialogue = (
            "<ul><li>– Co jest?</li>"
            "<li>– Nie wiem – powiedział Rumo.</li>"
            "<li>– A ty?</li>"
            "<li>– Ja też nie.</li>"
            "<li>– Dobrze.</li></ul>"
        )
        document = ExportDocument(
            "import.pdf",
            [(image, [block("ListGroup", dialogue, 0, imported=True)])],
        )

        report = fix_document_flow(document)
        html = render_html("import", [document])

        self.assertGreaterEqual(report.dialogue_unlisted, 1)
        self.assertIsNone(BeautifulSoup(html, "html.parser").find("ul"))
        self.assertIn("powiedział Rumo", html)

    def test_imported_dialogue_paragraphs_get_a_leading_dash(self):
        image = Image.new("RGB", (1000, 1400), "white")
        dialogue = (
            "<ul><li>Cześć – przemówiła istota.</li>"
            "<li>Trzy istoty. Wszystkie nieumyte.</li></ul>"
        )
        document = ExportDocument(
            "import.pdf",
            [(image, [block("Text", dialogue, 0, imported=True)])],
        )

        report = fix_document_flow(document)
        soup = BeautifulSoup(render_html("import", [document]), "html.parser")
        paragraphs = [item.get_text(" ", strip=True) for item in soup.find_all("p") if item.get_text(strip=True)]

        self.assertGreaterEqual(report.dialogue_unlisted, 1)
        self.assertEqual(
            paragraphs,
            ["– Cześć – przemówiła istota.", "– Trzy istoty. Wszystkie nieumyte."],
        )

    def test_imported_narrative_item_is_unlisted_without_a_leading_dash(self):
        image = Image.new("RGB", (1000, 1400), "white")
        narrative = (
            "Trzy istoty stały w milczeniu na skraju lasu i patrzyły w stronę odległego miasta, "
            "które lśniło w porannym słońcu, jakby ktoś rozsypał na dachach tysiące drobnych "
            "szkiełek, a każdy z tych blasków przypominał o czymś, co wydarzyło się dawno temu "
            "i nigdy nie zostało należycie zapisane aż do samego końca tej historii, "
            "chociaż nikt z obecnych nie potrafiłby już wskazać, kto właściwie był jej bohaterem, "
            "ani dlaczego właśnie tego dnia postanowiono wyruszyć w drogę, z której nie ma powrotu."
        )
        self.assertGreater(len(narrative), 400)
        document = ExportDocument(
            "import.pdf",
            [(image, [block("Text", f"<ul><li>{narrative}</li></ul>", 0, imported=True)])],
        )

        report = fix_document_flow(document)
        soup = BeautifulSoup(render_html("import", [document]), "html.parser")
        paragraphs = [item.get_text(" ", strip=True) for item in soup.find_all("p") if item.get_text(strip=True)]

        self.assertGreaterEqual(report.dialogue_unlisted, 1)
        self.assertEqual(len(paragraphs), 1)
        self.assertEqual(paragraphs[0], narrative)
        self.assertFalse(paragraphs[0].startswith("– "))

    def test_existing_dash_is_not_doubled(self):
        image = Image.new("RGB", (1000, 1400), "white")
        dialogue = "<ul><li>– Co jest?</li><li>– Nie wiem – powiedział Rumo.</li></ul>"
        document = ExportDocument(
            "import.pdf",
            [(image, [block("Text", dialogue, 0, imported=True)])],
        )

        report = fix_document_flow(document)
        html = render_html("import", [document])
        soup = BeautifulSoup(html, "html.parser")
        paragraphs = [item.get_text(" ", strip=True) for item in soup.find_all("p") if item.get_text(strip=True)]

        self.assertGreaterEqual(report.dialogue_unlisted, 1)
        self.assertNotIn("– –", html)
        self.assertEqual(
            paragraphs,
            ["– Co jest?", "– Nie wiem – powiedział Rumo."],
        )

    def test_dialogue_and_exclamation_are_not_toc_headings(self):
        image = Image.new("RGB", (1000, 1400), "white")
        blocks = [
            block("SectionHeader", "<p>Jeszcze raz!</p>", 0, (100, 100, 900, 140)),
            block("SectionHeader", "<ul><li>– Co jest?</li><li>– Nie wiem – powiedział Rumo.</li></ul>", 1, (100, 160, 900, 220)),
            block("SectionHeader", "<p>Rozdział 1</p>", 2, (100, 240, 900, 280)),
        ]
        document = ExportDocument("dialog.pdf", [(image, blocks)])

        fix_document_flow(document)

        self.assertEqual([entry.text for entry in document.toc_entries], ["Rozdział 1"])

    def test_short_text_after_image_is_merged_before_the_image(self):
        image = Image.new("RGB", (1000, 1400), "white")
        blocks = [
            block("Text", "<p>To jest długi akapit akapit przed obrazem.</p>", 0, (100, 100, 900, 160)),
            block("Picture", "", 1, (100, 180, 900, 400), description="Ilustracja"),
            block("Text", "<p>i krótki tekst po obrazie.</p>", 2, (100, 420, 900, 460)),
        ]
        document = ExportDocument("obraz.pdf", [(image, blocks)])

        fix_document_flow(document)

        self.assertIn("krótki tekst po obrazie", document.pages[0][1][0].html)
        self.assertEqual(document.pages[0][1][2].html, "")

    def test_long_text_after_image_keeps_first_sentence_before_the_image(self):
        image = Image.new("RGB", (1000, 1400), "white")
        continuation = (
            "w tym miejscu. " + ("To jest dalszy długi tekst, który powinien pozostać po obrazie. " * 6)
        ).strip()
        blocks = [
            block("Text", "<p>To jest zdanie, które nie kończy się</p>", 0, (100, 100, 900, 160)),
            block("Picture", "", 1, (100, 180, 900, 400), description="Ilustracja"),
            block("Text", f"<p>{continuation}</p>", 2, (100, 420, 900, 560)),
        ]
        document = ExportDocument("obraz.pdf", [(image, blocks)])

        fix_document_flow(document)

        before = document.pages[0][1][0]
        after = document.pages[0][1][2]
        self.assertIn("w tym miejscu.", before.html)
        self.assertNotIn("dalszy długi tekst", before.html)
        self.assertIn("dalszy długi tekst", after.html)

    def test_editor_can_override_image_break_decision(self):
        image = Image.new("RGB", (1000, 1400), "white")
        blocks = [
            block("Text", "<p>Zakończony akapit przed obrazem.</p>", 0, (100, 100, 900, 160)),
            block("Picture", "", 1, (100, 180, 900, 400), description="Ilustracja"),
            block("Text", "<p>Osobny długi akapit po obrazie, który redaktor może połączyć z poprzednim.</p>", 2, (100, 420, 900, 500)),
        ]
        document = ExportDocument("obraz.pdf", [(image, blocks)])
        validator = FakeImageValidator({0: "merge"})

        report = fix_document_flow(document, validator=validator)

        self.assertTrue(validator.image_calls)
        self.assertEqual(report.model_requests, 1)
        self.assertIn("Osobny długi akapit", document.pages[0][1][0].html)
        self.assertEqual(document.pages[0][1][2].html, "")

    def test_single_column_order_is_validated_when_blocks_are_uncertain(self):
        image = Image.new("RGB", (1000, 1400), "white")
        blocks = [
            block("Text", f"<p>Unikalny blok numer {number}.</p>", number, (100, 100 + (5 - number) * 60, 900, 150 + (5 - number) * 60))
            for number in range(6)
        ]
        document = ExportDocument("kolejnosc.pdf", [(image, blocks)])
        validator = FakeOrderValidator(list(reversed(range(6))))

        report = fix_document_flow(document, validator=validator)

        self.assertEqual(validator.order_calls, [1])
        self.assertEqual(report.pages_reordered, 1)
        self.assertIn("numer 5", document.pages[0][1][0].html)
        self.assertEqual([item.reading_order for item in document.pages[0][1]], list(range(6)))

    def test_imported_html_order_validation_can_be_disabled(self):
        image = Image.new("RGB", (1000, 1400), "white")
        blocks = [
            block("Text", f"<p>Unikalny blok numer {number}.</p>", number, (100, 100 + (5 - number) * 60, 900, 150 + (5 - number) * 60))
            for number in range(6)
        ]
        document = ExportDocument("import.pdf", [(image, blocks)])
        validator = FakeOrderValidator(list(reversed(range(6))))

        fix_document_flow(document, validator=validator, validate_order=False)

        self.assertEqual(validator.order_calls, [])

    def test_duplicate_markdown_heading_keeps_structure_and_one_toc_entry(self):
        document = ExportDocument("dup.pdf", [], markdown_pages=["# Wstęp\n\nA\n\n# Wstęp\n\nB"])

        fix_document_flow(document)

        self.assertEqual([entry.text for entry in document.toc_entries], ["Wstęp"])
        self.assertEqual(document.markdown_pages[0].count("# Wstęp"), 1)
        self.assertEqual(document.markdown_pages[0].count("Wstęp"), 2)

    def test_toc_cleanroom_unifies_parts_and_demotes_false_headings(self):
        image = Image.new("RGB", (1000, 1400), "white")
        titles = [
            "Księga pierwsza Nadświat",
            "I Srebrna Nić",
            "Pożywienie cyklopów",
            "II Nieistniejący Maciupi",
            "III Wolperting",
            "Księga druga Podświat",
            "I Storr Żniwiarz",
            "II Hel",
            "Słowo od tłumacza",
        ]
        blocks = [
            block("SectionHeader", f"<p>{text}</p>", index, (100, 50 + index * 60, 900, 100 + index * 60))
            for index, text in enumerate(titles)
        ]
        document = ExportDocument("toc.pdf", [(image, blocks)])

        report = fix_document_flow(document)
        soup = BeautifulSoup(render_html("toc", [document]), "html.parser")

        self.assertEqual(
            [(entry.level, entry.text) for entry in document.toc_entries],
            [
                (1, "Księga pierwsza - Nadświat"),
                (2, "I. Srebrna Nić"),
                (2, "II. Nieistniejący Maciupi"),
                (2, "III. Wolperting"),
                (1, "Księga druga - Podświat"),
                (2, "I. Storr Żniwiarz"),
                (2, "II. Hel"),
            ],
        )
        self.assertEqual(report.headings, 7)
        toc_texts = [entry.text for entry in document.toc_entries]
        self.assertNotIn("Pożywienie cyklopów", toc_texts)
        self.assertNotIn("Słowo od tłumacza", toc_texts)
        for false_text in ("Pożywienie cyklopów", "Słowo od tłumacza"):
            self.assertFalse(
                [tag for tag in soup.find_all(["h1", "h2"]) if false_text in tag.get_text(" ", strip=True)]
            )

    def test_cross_page_merge_does_not_absorb_page_number(self):
        image = Image.new("RGB", (1000, 1400), "white")
        pages = [
            (
                image,
                [
                    block("Text", "<p>Poprzednie zdanie.</p>", 0, (100, 600, 900, 640)),
                    block("Text", "<p>12</p>", 1, (460, 700, 540, 740)),
                ],
            ),
            (
                image,
                [block("Text", "<p>ciąg dalszy zdania.</p>", 0, (100, 100, 900, 140))],
            ),
        ]
        document = ExportDocument("strony.pdf", pages)

        report = fix_document_flow(document)

        self.assertEqual(report.blocks_merged, 0)
        self.assertEqual(document.pages[1][1][0].html, "<p>ciąg dalszy zdania.</p>")

    def test_text_plus_labels_participate_in_image_break_merge(self):
        image = Image.new("RGB", (1000, 1400), "white")
        blocks = [
            block("Text+", "<p>Akapit przed obrazem.</p>", 0, (100, 100, 900, 160)),
            block("Picture+", "", 1, (100, 180, 900, 400), description="Ilustracja"),
            block("Text+", "<p>krótki tekst po obrazie.</p>", 2, (100, 420, 900, 460)),
        ]
        document = ExportDocument("obraz.pdf", [(image, blocks)])

        fix_document_flow(document)

        self.assertIn("krótki tekst po obrazie", document.pages[0][1][0].html)
        self.assertEqual(document.pages[0][1][2].html, "")

    def test_removes_scanned_toc_and_generates_new_headings(self):
        image = Image.new("RGB", (1000, 1400), "white")
        pages = [
            (
                image,
                [
                    block("TableOfContents", "<table><tr><td>Spis treści</td></tr></table>", 0),
                    block("Text", "<p>Rozdział 1 ........ 5</p>", 1),
                ],
            ),
            (
                image,
                [
                    block("SectionHeader", "<p>Rozdział 1</p>", 0),
                    block("Text", "<p>Treść rozdziału.</p>", 1),
                ],
            ),
        ]
        document = ExportDocument("test.pdf", pages)

        report = fix_document_flow(document)

        self.assertTrue(report.scanned_toc_removed)
        self.assertEqual([item.label for item in document.pages[0][1]], ["TOCPlaceholder"])
        self.assertEqual([item.label for item in document.pages[1][1]], ["SectionHeader", "Text"])
        self.assertEqual(len(document.toc_entries), 1)
        self.assertEqual(document.toc_entries[0].text, "Rozdział 1")
        self.assertIn('id="flow-0"', document.pages[1][1][0].html)

    def test_toc_toggle_keeps_scanned_toc_and_skips_generated_entries(self):
        image = Image.new("RGB", (1000, 1400), "white")
        pages = [
            (
                image,
                [
                    block("TableOfContents", "<table><tr><td>Spis treści</td></tr></table>", 0),
                    block("Text", "<p>Rozdział 1 ........ 5</p>", 1),
                ],
            ),
            (
                image,
                [
                    block("SectionHeader", "<p>Rozdział 1</p>", 0),
                    block("Text", "<p>Treść rozdziału.</p>", 1),
                ],
            ),
        ]
        document = ExportDocument("test.pdf", pages)

        report = fix_document_flow(document, fixes={"toc": False})

        self.assertFalse(report.scanned_toc_removed)
        self.assertEqual(
            [item.label for item in document.pages[0][1]],
            ["TableOfContents", "Text"],
        )
        self.assertNotIn(
            "TOCPlaceholder",
            [item.label for _, blocks in document.pages for item in blocks],
        )
        self.assertEqual(document.toc_entries, [])
        self.assertIn("Rozdział 1", document.pages[1][1][0].html)

    def test_pdf_toc_links_chapter_to_heading_near_outline_page(self):
        image = Image.new("RGB", (1000, 1400), "white")
        pages = [
            (image, [block("SectionHeader", "<h2>III. Wolperting</h2>", 0)]),
            (image, [block("Text", "<p>Zwykły akapit.</p>", 0)]),
            (image, [block("Text", "<p>Zwykły akapit.</p>", 0)]),
            (image, [block("SectionHeader", "<h3>III Wolperting</h3>", 0)]),
        ]
        document = ExportDocument("outline.pdf", pages)
        document.pdf_toc = [TocEntry(2, "III. Wolperting", "", 4)]

        fix_document_flow(document)

        self.assertEqual([entry.page for entry in document.toc_entries], [4])
        self.assertTrue(any('id="flow-1"' in item.html for item in document.pages[3][1]))
        self.assertIn('id="flow-0"', document.pages[0][1][0].html)

    def test_pdf_toc_prefers_heading_close_to_outline_page(self):
        image = Image.new("RGB", (1000, 1400), "white")
        pages = [(image, [block("Text", "<p>Strona tytułowa.</p>", 0)])]
        pages.append((image, [
            block("SectionHeader", "<h2>Księga druga Podświat</h2>", 0),
            block("Text", "<p>Spis treści.</p>", 1),
        ]))
        for index in range(2, 6):
            pages.append((image, [block("Text", f"<p>Akapit {index}.</p>", 0)]))
        pages.append((image, [block("SectionHeader", "<h1>Księga druga Podświat</h1>", 0)]))
        document = ExportDocument("outline.pdf", pages)
        document.pdf_toc = [TocEntry(1, "Księga druga – Podświat", "", 7)]

        fix_document_flow(document)

        self.assertEqual([entry.page for entry in document.toc_entries], [7])

    def test_imported_toc_page_leftovers_are_cleaned(self):
        image = Image.new("RGB", (1000, 1400), "white")
        placeholder = SimpleNamespace(
            label="TOCPlaceholder",
            html="",
            reading_order=0,
            bbox=[0.0, 0.0, 0.0, 0.0],
            polygon=[],
            skipped=False,
            error=False,
            page_width=0,
            page_height=0,
        )
        pages = [
            (image, [
                placeholder,
                block("SectionHeader", "<h3>Księga druga Podświat</h3>", 1),
                block("SectionHeader", "<h3>Księga pierwsza Nadświat</h3>", 2),
                block("Text", "<p>Srebrna Nić Nieistniejący Maciupi</p>", 3),
            ]),
            (image, [block("SectionHeader", "<h1>Księga pierwsza Nadświat</h1>", 0)]),
        ]
        document = ExportDocument("toc.pdf", pages)

        fix_document_flow(document)

        self.assertEqual([item.label for item in document.pages[0][1]], ["TOCPlaceholder"])
        self.assertEqual([entry.text for entry in document.toc_entries], ["Księga pierwsza - Nadświat"])

    def test_scanned_toc_leftovers_do_not_become_toc_entries(self):
        image = Image.new("RGB", (1000, 1400), "white")
        pages = [
            (image, [block("Text", "<p>Strona tytułowa.</p>", 0)]),
            (
                image,
                [
                    block("TableOfContents", "<p>Spis treści</p>", 0),
                    block("SectionHeader", "<h2>Księga pierwsza Nadświat</h2>", 1),
                    block("Text", "<p>Srebrna Nić Nieistniejący Maciupi</p>", 2),
                ],
            ),
            (image, [block("SectionHeader", "<h1>Księga pierwsza Nadświat</h1>", 0)]),
            (image, [block("SectionHeader", "<h2>I. Srebrna Nić</h2>", 0)]),
        ]
        document = ExportDocument("toc.pdf", pages)

        fix_document_flow(document)

        self.assertEqual([entry.text for entry in document.toc_entries], ["Księga pierwsza - Nadświat", "I. Srebrna Nić"])
        self.assertEqual([entry.page for entry in document.toc_entries], [3, 4])

    def test_scanned_toc_pages_keep_original_page_numbers(self):
        image = Image.new("RGB", (1000, 1400), "white")
        pages = [
            (image, [block("TableOfContents", "<p>Spis treści</p>", 0)]),
            (image, [block("TableOfContents", "<p>Ciąg dalszy spisu.</p>", 0)]),
            (image, [block("SectionHeader", "<p>Księga pierwsza Wstęp</p>", 0)]),
            (image, [block("SectionHeader", "<p>I. Rozdział</p>", 0)]),
        ]
        document = ExportDocument("test.pdf", pages)

        fix_document_flow(document)

        self.assertEqual([entry.page for entry in document.toc_entries], [3, 4])

    def test_toc_is_inserted_before_first_part_when_document_has_none(self):
        image = Image.new("RGB", (1000, 1400), "white")
        pages = [
            (image, [block("Text", "<p>Strona tytułowa.</p>", 0)]),
            (image, [block("SectionHeader", "<p>Księga pierwsza Wstęp</p>", 0)]),
            (image, [block("SectionHeader", "<p>I. Rozdział</p>", 0)]),
        ]
        document = ExportDocument("test.pdf", pages)

        fix_document_flow(document)
        html = render_html("test", [document])
        soup = BeautifulSoup(html, "html.parser")
        nav = soup.find("nav", class_="skanllm-toc")

        self.assertEqual([entry.text for entry in document.toc_entries], ["Księga pierwsza - Wstęp", "I. Rozdział"])
        self.assertIsNotNone(nav)
        self.assertEqual(nav.find_parent("section").get("data-page"), "2")

    def test_model_special_tokens_are_stripped(self):
        image = Image.new("RGB", (1000, 1400), "white")
        document = ExportDocument("tokens.pdf", [(image, [
            block("SectionHeader", "<p><|Section-Header|>Rozdział 1</p>", 0, (100, 100, 900, 140)),
            block("Text", "<p>Treść <|71|> rozdziału.</p>", 1, (100, 160, 900, 200)),
        ])])

        fix_document_flow(document)

        html = " ".join(item.html for item in document.pages[0][1])
        self.assertNotIn("<|", html)
        self.assertIn("Rozdział 1", html)
        self.assertIn("Treść rozdziału.", " ".join(html.split()))

    def test_running_head_with_changing_date_is_removed(self):
        image = Image.new("RGB", (1000, 1400), "white")
        pages = []
        for index, day in enumerate(("January 8 2025", "January 9 2025", "January 10 2025"), start=1):
            pages.append((image, [
                block("Text", f"<p>THE TIMES Wednesday {day}</p>", 0, (100, 40, 900, 80)),
                block("Text", f"<p>Akapit {index}.</p>", 1, (100, 400, 900, 460)),
            ]))
        document = ExportDocument("times.pdf", pages)

        fix_document_flow(document)

        remaining = " ".join(item.html for _, blocks in document.pages for item in blocks)
        self.assertNotIn("THE TIMES", remaining)
        self.assertIn("Akapit 3.", remaining)

    def test_editor_can_demote_numbered_headings_to_text(self):
        image = Image.new("RGB", (1000, 1400), "white")
        document = ExportDocument("headings.pdf", [(image, [
            block("SectionHeader", "<p>Introduction</p>", 0, (100, 100, 900, 140)),
            block("SectionHeader", "<p>Emma Taggart</p>", 1, (100, 160, 900, 200)),
            block("Text", "<p>Treść rozdziału.</p>", 2, (100, 220, 900, 260)),
        ])])

        class Editor:
            last_error = None

            def headings(self, blocks):
                return {0: 2}

        fix_document_flow(document, validator=Editor())

        html = " ".join(item.html for item in document.pages[0][1])
        self.assertEqual([entry.text for entry in document.toc_entries], ["Introduction"])
        self.assertEqual([entry.level for entry in document.toc_entries], [2])
        self.assertTrue(any("<h2" in item.html for item in document.pages[0][1]))
        self.assertIn("<p>Emma Taggart</p>", html)

    def test_markdown_running_head_with_changing_date_is_removed(self):
        document = ExportDocument("times.pdf", [], markdown_pages=[
            "THE TIMES Wednesday January 8 2025\n\nTreść pierwsza.",
            "THE TIMES Wednesday January 9 2025\n\nTreść druga.",
            "THE TIMES Wednesday January 10 2025\n\nTreść trzecia.",
        ])

        fix_document_flow(document)

        joined = "\n".join(document.markdown_pages)
        self.assertNotIn("THE TIMES", joined)
        self.assertIn("Treść trzecia.", joined)

    def test_runs_of_numbered_headings_become_text(self):
        image = Image.new("RGB", (1000, 2200), "white")
        document = ExportDocument("list.pdf", [(image, [
            block("SectionHeader", "<h5>1. Intentional Torts</h5>", 0, (165, 1186, 376, 1219)),
            block("SectionHeader", "<h5>2. Negligence</h5>", 1, (165, 1525, 323, 1562)),
            block("SectionHeader", "<h5>3. Damages</h5>", 2, (165, 1881, 376, 1916)),
            block("Text", "<p>Treść rozdziału.</p>", 3, (100, 400, 900, 460)),
        ])])

        fix_document_flow(document)

        html = " ".join(item.html for item in document.pages[0][1])
        self.assertNotIn("<h5>1.", html)
        self.assertNotIn("<h5>2.", html)
        self.assertNotIn("1. Intentional Torts", [entry.text for entry in document.toc_entries])
        self.assertIn("Intentional Torts", html)

    def test_demoted_numbered_run_is_not_rendered_as_heading(self):
        image = Image.new("RGB", (1000, 2200), "white")
        document = ExportDocument("list.pdf", [(image, [
            block("SectionHeader", "<h5>1. Intentional Torts</h5>", 0, (165, 1186, 376, 1219)),
            block("SectionHeader", "<h5>2. Negligence</h5>", 1, (165, 1525, 323, 1562)),
            block("Text", "<p>Treść rozdziału.</p>", 2, (100, 400, 900, 460)),
        ])])

        fix_document_flow(document)
        markdown = document_markdown(document)

        self.assertNotIn("## 1. Intentional Torts", markdown)
        self.assertNotIn("## 2. Negligence", markdown)
        self.assertIn("Intentional Torts", markdown)
        self.assertEqual(document.toc_entries, [])

    def test_numbered_line_before_lettered_list_is_demoted(self):
        image = Image.new("RGB", (1000, 2200), "white")
        document = ExportDocument("intro.pdf", [(image, [
            block("SectionHeader", "<h2>1. Intentional Torts</h2>", 0, (165, 1186, 376, 1219)),
            block("Text", "<p>a. Assault and battery</p>", 1, (165, 1250, 500, 1280)),
        ])])

        fix_document_flow(document)

        self.assertEqual(document.toc_entries, [])
        self.assertNotIn("## 1. Intentional Torts", document_markdown(document))

    def test_numbered_headings_with_a_paragraph_between_stay_headings(self):
        image = Image.new("RGB", (1000, 2200), "white")
        document = ExportDocument("chapters.pdf", [(image, [
            block("SectionHeader", "<h4>1. Chapter One</h4>", 0, (165, 300, 700, 340)),
            block("Text", "<p>Akapit wprowadzający.</p>", 1, (100, 400, 900, 460)),
            block("SectionHeader", "<h4>2. Chapter Two</h4>", 2, (165, 600, 700, 640)),
        ])])

        fix_document_flow(document)

        self.assertEqual(
            [entry.text for entry in document.toc_entries],
            ["1. Chapter One", "2. Chapter Two"],
        )

    def test_word_starting_with_roman_letters_is_not_numbered(self):
        image = Image.new("RGB", (1000, 2200), "white")
        document = ExportDocument("dc.pdf", [(image, [
            block("SectionHeader", "<h3>DC Date Accessioned</h3>", 0, (117, 1661, 531, 1705)),
            block("SectionHeader", "<h3>DC Date Available</h3>", 1, (117, 1824, 463, 1871)),
            block("Text", "<p>Treść.</p>", 2, (100, 400, 900, 460)),
        ])])

        fix_document_flow(document)

        self.assertEqual(len(document.toc_entries), 2)

    def test_numbered_heading_after_lettered_list_is_demoted(self):
        image = Image.new("RGB", (1000, 2200), "white")
        document = ExportDocument("outline.pdf", [(image, [
            block("SectionHeader", "<h5>1. Intentional Torts</h5>", 0, (165, 1186, 376, 1219)),
            block("ListGroup", "<ol><li>a. Assault</li><li>f. Conversion</li></ol>", 1, (165, 1240, 500, 1450)),
            block("SectionHeader", "<h5>2. Negligence</h5>", 2, (165, 1525, 323, 1562)),
            block("Text", "<p>Akapit po liście.</p>", 3, (165, 1600, 700, 1660)),
        ])])

        fix_document_flow(document)

        self.assertEqual(document.toc_entries, [])
        self.assertNotIn("## 2. Negligence", document_markdown(document))

    def test_numbered_heading_after_indented_list_is_demoted(self):
        image = Image.new("RGB", (1000, 2200), "white")
        document = ExportDocument("outline.pdf", [(image, [
            block("SectionHeader", "<h5>1. Intentional Torts</h5>", 0, (165, 1186, 376, 1219)),
            block("ListGroup", "<ol><li>a. Assault</li><li>f. Conversion</li></ol>", 1, (212, 1234, 462, 1511)),
            block("SectionHeader", "<h5>2. Negligence</h5>", 2, (165, 1525, 323, 1562)),
            block("Text", "<p>Akapit po liście.</p>", 3, (165, 1600, 700, 1660)),
        ])])

        fix_document_flow(document)

        self.assertEqual(document.toc_entries, [])

    def test_isolated_numbered_heading_stays_a_heading(self):
        image = Image.new("RGB", (1000, 2200), "white")
        document = ExportDocument("chapter.pdf", [(image, [
            block("SectionHeader", "<h5>1. Chapter One</h5>", 0, (165, 200, 700, 260)),
            block("Text", "<p>Treść rozdziału.</p>", 1, (100, 400, 900, 460)),
        ])])

        fix_document_flow(document)

        self.assertEqual([entry.text for entry in document.toc_entries], ["1. Chapter One"])

    def test_newspaper_layout_reads_article_by_article(self):
        image = Image.new("RGB", (1798, 2289), "white")
        document = ExportDocument("times.pdf", [(image, [
            block("Table", "<table><tr><td>Budżet</td></tr></table>", 0, (49, 100, 712, 300)),
            block("Text", "<p>A1</p>", 1, (59, 400, 264, 800)),
            block("Text", "<p>A2</p>", 2, (282, 400, 491, 800)),
            block("Text", "<p>A3</p>", 3, (509, 400, 708, 800)),
            block("SectionHeader", "<h2>B</h2>", 4, (743, 320, 1041, 380)),
            block("Text", "<p>B1</p>", 5, (743, 400, 1061, 800)),
            block("Text", "<p>C1</p>", 6, (59, 1000, 1063, 1200)),
            block("Text", "<p>D1</p>", 7, (1084, 400, 1737, 1400)),
        ])])

        fix_document_flow(document)

        texts = [BeautifulSoup(item.html, "html.parser").get_text(" ", strip=True) for item in document.pages[0][1]]
        order = {text: index for index, text in enumerate(texts)}
        self.assertLess(order["A1"], order["A2"])
        self.assertLess(order["A2"], order["A3"])
        self.assertLess(order["A3"], order["B"])
        self.assertLess(order["B"], order["C1"])
        self.assertLess(order["A3"], order["C1"])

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
            ["<p>Lewa 1</p>", "<p>Lewa 2</p>", "<p>Prawa 1</p>", "<p>Prawa 2</p>"],
        )

    def test_sidebar_page_keeps_existing_column_order(self):
        image = Image.new("RGB", (1000, 2000), "white")
        blocks = [
            block("Text", "<p>Main A</p>", 0, (100, 100, 600, 400)),
            block("Text", "<p>Main B</p>", 1, (100, 450, 600, 900)),
            block("SectionHeader", "<h2>Main C</h2>", 2, (100, 950, 600, 1000)),
            block("Text", "<p>Main D</p>", 3, (100, 1050, 600, 1400)),
            block("Text", "<p>Side A</p>", 4, (700, 120, 950, 250)),
            block("Text", "<p>Side B</p>", 5, (700, 300, 950, 450)),
            block("Text", "<p>Side C</p>", 6, (700, 500, 950, 700)),
            block("Text", "<p>Side D</p>", 7, (700, 750, 950, 900)),
        ]
        document = ExportDocument("sidebar.pdf", [(image, blocks)])

        report = fix_document_flow(document)

        self.assertEqual(report.pages_reordered, 0)
        kept = [
            BeautifulSoup(item.html, "html.parser").get_text(" ", strip=True)
            for item in document.pages[0][1]
            if str(getattr(item, "label", "")).lower() != "tocplaceholder"
        ]
        self.assertEqual(kept, [f"Main {name}" for name in "ABCD"] + [f"Side {name}" for name in "ABCD"])

    def test_numbered_list_with_question_is_not_dialogue(self):
        image = Image.new("RGB", (1000, 2000), "white")
        document = ExportDocument("questions.pdf", [(image, [
            block("ListGroup", (
                "<ol><li>1. What is the first question?</li>"
                "<li>2. What is the second question?</li>"
                "<li>3. What is the third question?</li></ol>"
            ), 0, (100, 200, 900, 500)),
        ])])

        fix_document_flow(document)

        html = document.pages[0][1][0].html
        self.assertIn("<ol", html)
        self.assertEqual(html.count("<li>"), 3)
        self.assertNotIn("<p>1.", html)

    def test_markdown_starts_with_document_metadata_frontmatter(self):
        metadata = DocumentMetadata(kind="book", title="Rumo", author="Walter Moers", year="2008", language="pl")
        document = ExportDocument("rumo.pdf", [], markdown_pages=["Treść"], metadata=metadata)

        markdown = document_markdown(document)

        self.assertTrue(markdown.startswith('---\ntype: "book"\ntitle: "Rumo"\n'))
        self.assertIn('author: "Walter Moers"', markdown)
        self.assertIn('date: "2008"', markdown)
        self.assertIn("# rumo.pdf", markdown)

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
        validator = FlowEditor("http://127.0.0.1:8082/v1", QWEN_MODEL, "Qwen3.5 9B Q4_K_M")
        blocks = [
            block("Text", "<p>Lewa</p>", 0, (100, 100, 450, 300)),
            block("Text", "<p>Prawa</p>", 1, (550, 100, 900, 300)),
        ]

        with patch("skanllm_core.llm.urlopen", return_value=response) as request:
            order = validator.order_page(1, blocks, (1000, 800))

        self.assertEqual(order, [1, 0])
        payload = json.loads(request.call_args.args[0].data)
        self.assertEqual(payload["model"], "unsloth/Qwen3.5-9B-GGUF")
        self.assertEqual(payload["temperature"], 0.2)
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})
    def test_qwen_validator_keeps_clear_continuations_unless_rejected(self):
        response = io.BytesIO(json.dumps({"choices": [{"message": {"content": '{"reject":[]}'}}]}).encode("utf-8"))
        validator = FlowEditor("http://127.0.0.1:8082/v1", QWEN_MODEL, "Qwen3.5 9B Q4_K_M")
        blocks = [
            block("Text", "<p>Początek</p>", 0),
            block("Text", "<p>kontynuacja</p>", 1),
        ]
        pages = [(None, blocks)]

        with patch("skanllm_core.llm.urlopen", return_value=response):
            selected = validator.merge_pairs([(0, 0, 0, 1)], pages)

        self.assertEqual(selected, {0})

    def test_bullet_and_dash_list_is_nested_without_model(self):
        page = (
            "• wstępne szkolenia praktyczne z chirurgii:\n\n"
            "– w pierwszej kolejności na tkankach ludzkich w prosektoriach;\n\n"
            "– w drugiej kolejności na zwierzętach;\n\n"
            "• równolegle do ww. szkoleń – szkolenie symulacyjne;"
        )
        document = ExportDocument("test.pdf", [], markdown_pages=[page])
        validator = FakeListValidator({0: [1, 2, 2, 1]})

        report = fix_document_flow(document, validator=validator)

        self.assertEqual(validator.calls, [])
        self.assertEqual(report.model_requests, 0)
        self.assertEqual(
            document.markdown_pages[0],
            "- wstępne szkolenia praktyczne z chirurgii:\n\n"
            "    - w pierwszej kolejności na tkankach ludzkich w prosektoriach;\n\n"
            "    - w drugiej kolejności na zwierzętach;\n\n"
            "- równolegle do ww. szkoleń – szkolenie symulacyjne;",
        )

    def test_same_marker_list_uses_qwen_levels(self):
        page = "- Rodzaje szkoleń:\n- pierwszy rodzaj\n- drugi rodzaj"
        document = ExportDocument("test.pdf", [], markdown_pages=[page])
        validator = FakeListValidator({0: [1, 2, 2]})

        report = fix_document_flow(document, validator=validator)

        self.assertEqual(len(validator.calls), 1)
        self.assertEqual(validator.calls[0][0]["items"], ["Rodzaje szkoleń:", "pierwszy rodzaj", "drugi rodzaj"])
        self.assertEqual(report.model_requests, 1)
        self.assertEqual(
            document.markdown_pages[0],
            "- Rodzaje szkoleń:\n    - pierwszy rodzaj\n    - drugi rodzaj",
        )

    def test_malformed_qwen_levels_keep_deterministic_list(self):
        page = "• Rodzaje szkoleń:\n• pierwszy rodzaj\n• drugi rodzaj"
        document = ExportDocument("test.pdf", [], markdown_pages=[page])
        validator = FakeListValidator(error="Qwen3.5-9B zwrócił nieprawidłowe poziomy listy.")

        report = fix_document_flow(document, validator=validator)

        self.assertEqual(report.model_requests, 1)
        self.assertIn("nieprawidłowe poziomy", validator.last_error)
        self.assertEqual(
            document.markdown_pages[0],
            "- Rodzaje szkoleń:\n- pierwszy rodzaj\n- drugi rodzaj",
        )

    def test_explicit_list_hierarchy_makes_no_model_request(self):
        page = "• Rodzice:\n    – dziecko\n• następny rodzic"
        document = ExportDocument("test.pdf", [], markdown_pages=[page])
        validator = FakeListValidator({0: [1, 1, 1]})

        report = fix_document_flow(document, validator=validator)

        self.assertEqual(validator.calls, [])
        self.assertEqual(report.model_requests, 0)
        self.assertIn("    - dziecko", document.markdown_pages[0])

    def test_html_nested_list_is_preserved_for_export(self):
        image = Image.new("RGB", (1000, 1400), "white")
        nested = "<ul><li>• Rodzic<ul><li>– Dziecko</li></ul></li><li>• Drugi</li></ul>"
        document = ExportDocument("listy.pdf", [(image, [block("ListGroup", nested)])])

        fix_document_flow(document)
        html = render_html("listy", [document])
        soup = BeautifulSoup(html, "html.parser")

        items = soup.find_all("li")
        self.assertEqual(len(items), 3)
        self.assertIsNotNone(items[0].find("ul"))
        self.assertEqual(items[0].find("ul").find("li").get_text(strip=True), "Dziecko")

    def test_separate_paragraph_list_blocks_use_geometry_as_nesting(self):
        image = Image.new("RGB", (1000, 1400), "white")
        blocks = [
            block("Text", "<p>• Rodzic</p>", 0, box=(50, 200, 450, 240)),
            block("Text", "<p>– Dziecko</p>", 1, box=(80, 250, 450, 290)),
            block("Text", "<p>• Drugi rodzic</p>", 2, box=(50, 300, 450, 340)),
        ]
        document = ExportDocument("listy.pdf", [(image, blocks)])

        fix_document_flow(document)
        html = render_html("listy", [document])
        items = BeautifulSoup(html, "html.parser").find_all("li")

        self.assertEqual(len(items), 3)
        self.assertEqual(items[0].find("ul").find("li").get_text(strip=True), "Dziecko")

    def test_separate_paragraph_list_blocks_use_dash_semantics_without_geometry(self):
        image = Image.new("RGB", (1000, 1400), "white")
        blocks = [
            block("Text", "<p>• Rodzic</p>", 0, box=(50, 200, 450, 240)),
            block("Text", "<p>– Dziecko</p>", 1, box=(50, 250, 450, 290)),
            block("Text", "<p>• Drugi rodzic</p>", 2, box=(50, 300, 450, 340)),
        ]
        document = ExportDocument("listy.pdf", [(image, blocks)])

        fix_document_flow(document)
        html = render_html("listy", [document])
        items = BeautifulSoup(html, "html.parser").find_all("li")

        self.assertEqual(len(items), 3)
        self.assertEqual(items[0].find("ul").find("li").get_text(strip=True), "Dziecko")
        self.assertEqual(document.pages[0][1][0].label, "ListGroup")

    def test_block_with_read_only_bbox_can_form_a_list_group(self):
        image = Image.new("RGB", (1000, 1400), "white")
        base = block("Text", "", 0)
        fields = {key: value for key, value in vars(base).items() if key != "bbox"}
        blocks = [
            ReadOnlyBboxBlock(**{**fields, "html": "<p>• Rodzic</p>", "box": [50, 200, 450, 240], "reading_order": 0}),
            ReadOnlyBboxBlock(**{**fields, "html": "<p>– Dziecko</p>", "box": [50, 250, 450, 290], "reading_order": 1}),
        ]
        document = ExportDocument("listy.pdf", [(image, blocks)])

        fix_document_flow(document)
        html = render_html("listy", [document])

        self.assertIn("Dziecko", html)
        self.assertEqual(document.pages[0][1][0].label, "ListGroup")

    def test_block_list_geometry_skips_qwen(self):
        image = Image.new("RGB", (1000, 1400), "white")
        blocks = [
            block("Text", "<p>• Rodzic</p>", 0, box=(50, 200, 450, 240)),
            block("Text", "<p>• Dziecko</p>", 1, box=(80, 250, 450, 290)),
            block("Text", "<p>• Drugi rodzic</p>", 2, box=(50, 300, 450, 340)),
        ]
        document = ExportDocument("listy.pdf", [(image, blocks)])
        validator = FakeListValidator({0: [1, 1, 1]})

        report = fix_document_flow(document, validator=validator)
        html = render_html("listy", [document])
        items = BeautifulSoup(html, "html.parser").find_all("li")

        self.assertEqual(validator.calls, [])
        self.assertEqual(report.model_requests, 0)
        self.assertEqual(items[0].find("ul").find("li").get_text(strip=True), "Dziecko")

    def test_table_6_2_continuation_is_merged(self):
        header = "| Temat z programu nauczania | Wyjaśnienie i przykłady |\n| --- | --- |"
        page18 = (
            "Wprowadzenie do tabeli.\n\n"
            "**Tabela 6.2.** Rozumowanie kliniczne według projektu edukacyjnego DID-ACT\n\n"
            f"{header}\n"
            "| **Teorie rozumowania klinicznego** | Opis teorii |\n"
            "| **Zbieranie informacji** | Opis zbierania |"
        )
        page19 = (
            "cd. tabeli 6.2\n\n"
            f"{header}\n"
            "| **Błędy i strategie ich unikania** | Opis błędów |\n"
            "| **Podejmowanie decyzji** | Opis decyzji |\n\n"
            "Na podstawie: DID-ACT. Źródło."
        )
        document = ExportDocument("test.pdf", [], markdown_pages=[page18, page19])

        report = fix_document_flow(document)
        merged = document.markdown_pages[0]

        self.assertEqual(report.blocks_merged, 1)
        self.assertIn("**Tabela 6.2.**", merged)
        self.assertEqual(merged.count("| Temat z programu nauczania |"), 1)
        self.assertLess(merged.index("Zbieranie"), merged.index("Błędy"))
        self.assertLess(merged.index("Błędy"), merged.index("Podejmowanie"))
        self.assertNotIn("cd. tabeli", "\n".join(document.markdown_pages))
        self.assertIn("Na podstawie: DID-ACT.", "\n".join(document.markdown_pages))

    def test_unlabeled_identical_header_continuation_is_merged(self):
        header = "| Kolumna A | Kolumna B |\n| --- | --- |"
        document = ExportDocument(
            "test.pdf",
            [],
            markdown_pages=[
                f"Tabela.\n\n{header}\n| 1 | jeden |",
                f"{header}\n| 2 | dwa |",
            ],
        )

        fix_document_flow(document)

        self.assertEqual(document.markdown_pages[0].count("| Kolumna A |"), 1)
        self.assertIn("| 1 | jeden |\n| 2 | dwa |", document.markdown_pages[0])
        self.assertEqual(document.markdown_pages[1], "")
        self.assertNotIn("## Strona 2", document_markdown(document))

    def test_different_table_header_is_not_merged(self):
        document = ExportDocument(
            "test.pdf",
            [],
            markdown_pages=[
                "Tabela.\n\n| Kolumna A | Kolumna B |\n| --- | --- |\n| 1 | jeden |",
                "| Inna kolumna | Inny opis |\n| --- | --- |\n| 2 | dwa |",
            ],
        )

        fix_document_flow(document)

        self.assertIn("| Inna kolumna | Inny opis |", document.markdown_pages[1])
        self.assertIn("| Kolumna A | Kolumna B |", document.markdown_pages[0])
        self.assertNotIn("Inna kolumna", document.markdown_pages[0])

    def test_three_page_table_continuation_is_merged(self):
        header = "| Temat | Opis |\n| --- | --- |"
        document = ExportDocument(
            "test.pdf",
            [],
            markdown_pages=[
                f"**Tabela 6.2.** Test\n\n{header}\n| A | a |",
                f"cd. tabeli 6.2\n\n{header}\n| B | b |",
                f"tabela 6.2 (cd.)\n\n{header}\n| C | c |\n\nNa podstawie: źródło.",
            ],
        )

        report = fix_document_flow(document)
        merged = document.markdown_pages[0]

        self.assertEqual(report.blocks_merged, 2)
        self.assertEqual(merged.count("| Temat | Opis |"), 1)
        self.assertLess(merged.index("| A |"), merged.index("| B |"))
        self.assertLess(merged.index("| B |"), merged.index("| C |"))
        self.assertEqual(document.markdown_pages[1], "")
        self.assertIn("Na podstawie: źródło.", document.markdown_pages[2])

    def test_repeated_continuation_cue_survives_repeated_line_removal(self):
        first_header = "| Temat | Opis |\n| --- | --- |"
        changed_header = "| Temat | Opis szczegółowy |\n| --- | --- |"
        document = ExportDocument(
            "test.pdf",
            [],
            markdown_pages=[
                f"**Tabela 6.2.** Test\n\n{first_header}\n| A | a |",
                f"cd. tabeli 6.2\n\n{first_header}\n| B | b |",
                f"cd. tabeli 6.2\n\n{changed_header}\n| C | c |",
            ],
        )

        report = fix_document_flow(document)

        self.assertEqual(report.blocks_merged, 2)
        merged = document.markdown_pages[0]
        self.assertEqual(merged.count("| --- | --- |"), 1)
        self.assertLess(merged.index("| B |"), merged.index("| C |"))
        self.assertNotIn("cd. tabeli", "\n".join(document.markdown_pages))

    def test_html_table_blocks_merge_across_pages(self):
        header = "<tr><th>Temat</th><th>Opis</th></tr>"
        first = f"<table>{header}<tr><td>A</td><td>a</td></tr></table>"
        second = f"<table>{header}<tr><td>B</td><td>b</td></tr></table>"
        document = ExportDocument(
            "test.pdf",
            [
                (None, [block("Text", "<p>Wprowadzenie.</p>", 0), block("Table", first, 1)]),
                (
                    None,
                    [
                        block("Text", "<p>cd. tabeli 6.2</p>", 0),
                        block("Table", second, 1),
                        block("Text", "<p>Na podstawie: źródło.</p>", 2),
                    ],
                ),
            ],
        )

        report = fix_document_flow(document)
        html = render_html("tabele", [document])

        self.assertEqual(report.blocks_merged, 1)
        self.assertEqual(html.count("<th>Temat</th>"), 1)
        self.assertLess(html.index("<td>A</td>"), html.index("<td>B</td>"))
        self.assertNotIn("cd. tabeli", html)
        self.assertIn("Na podstawie: źródło.", html)
        self.assertEqual([item.label for item in document.pages[1][1]], ["Text"])

    def test_table_rows_and_list_items_are_not_joined_into_paragraphs(self):
        document = ExportDocument(
            "test.pdf",
            [],
            markdown_pages=[
                "| A | a |\n| --- | --- |\n| B | b |\n"
                "zwykły tekst po tabeli\n\n"
                "• pierwszy punkt\n"
                "kontynuacja punktu, która nie może zostać doklejona"
            ],
        )

        fix_document_flow(document)
        page = document.markdown_pages[0]

        self.assertIn("| B | b |\nzwykły tekst po tabeli", page)
        self.assertIn("- pierwszy punkt\nkontynuacja punktu, która nie może zostać doklejona", page)
        self.assertNotIn("| B | b | zwykły", page)

    def test_nanbeige_is_available_as_an_editor_model(self):
        spec = editor_model("nanbeige-4.3-3b")

        self.assertEqual(spec.label, "Nanbeige 4.3 3B Q4_K_M")
        self.assertIn("Nanbeige4.3-3B-GGUF", spec.reference)
        self.assertEqual(spec.ctx_size, 16384)

    def test_editor_thinking_mode_is_sent_in_chat_template(self):
        response = io.BytesIO(
            json.dumps(
                {
                    "choices": [
                        {
                            "message": {
                                "content": '{"order":[0]}',
                                "reasoning_content": "Sprawdzam kolejność bloków.",
                            }
                        }
                    ]
                }
            ).encode("utf-8")
        )
        validator = FlowEditor("http://127.0.0.1:8082/v1", QWEN_MODEL, "Test", thinking=True)
        block = SimpleNamespace(label="Text", html="<p>x</p>", reading_order=0, bbox=[0, 0, 10, 10], polygon=[])

        with patch("skanllm_core.llm.urlopen", return_value=response) as request:
            validator.order_page(1, [block], (100, 100))

        payload = json.loads(request.call_args.args[0].data)
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": True})
        self.assertEqual(payload["max_tokens"], 1024 + 4096)

    def test_editor_thinking_budget_is_capped_by_model_context(self):
        response = io.BytesIO(
            json.dumps({"choices": [{"message": {"content": '{"title":""}'}}]}).encode("utf-8")
        )
        spec = editor_model("nanbeige-4.3-3b")
        validator = FlowEditor("http://127.0.0.1:8082/v1", spec.reference, spec.label, spec=spec, thinking=True)

        with patch("skanllm_core.llm.urlopen", return_value=response) as request:
            validator.metadata("x" * 40000)

        payload = json.loads(request.call_args.args[0].data)
        self.assertLess(payload["max_tokens"], 256 + 4096)
        self.assertGreaterEqual(payload["max_tokens"], 256)

    def test_lfm3_editor_uses_its_own_sampling_settings(self):
        response = io.BytesIO(
            json.dumps(
                {"choices": [{"message": {"content": '{"groups":[{"id":0,"levels":[1,2,2]}]}'}}]}
            ).encode("utf-8")
        )
        spec = editor_model("lfm3-1.7b")
        validator = FlowEditor("http://127.0.0.1:8082/v1", spec.reference, spec.label, spec=spec)

        with patch("skanllm_core.llm.urlopen", return_value=response) as request:
            levels = validator.list_levels([{"id": 0, "items": ["a", "b", "c"]}])

        self.assertEqual(levels, {0: [1, 2, 2]})
        payload = json.loads(request.call_args.args[0].data)
        self.assertEqual(payload["model"], "LiquidAI/LFM3-1.7B-GGUF")
        self.assertEqual(payload["temperature"], 0.1)
        self.assertEqual(payload["top_k"], 50)
        self.assertEqual(payload["repetition_penalty"], 1.1)
        self.assertNotIn("top_p", payload)

    def test_editor_request_budget_stops_further_calls(self):
        validator = FlowEditor("http://127.0.0.1:8082/v1", QWEN_MODEL, "Test", max_requests=0)
        block = SimpleNamespace(label="Text", html="<p>Tekst</p>", reading_order=0, bbox=[0, 0, 10, 10], polygon=[])

        result = validator.order_page(1, [block], (100, 100))

        self.assertIsNone(result)
        self.assertIn("limit", validator.last_error)

    def test_image_break_actions_are_parsed(self):
        response = io.BytesIO(
            json.dumps(
                {"choices": [{"message": {"content": '{"actions":[{"id":0,"action":"merge"},{"id":1,"action":"bogus"}]}'}}]}
            ).encode("utf-8")
        )
        spec = editor_model("lfm3-1.7b")
        validator = FlowEditor("http://127.0.0.1:8082/v1", spec.reference, spec.label, spec=spec)

        with patch("skanllm_core.llm.urlopen", return_value=response):
            result = validator.image_breaks(
                [
                    {"id": 0, "before": "akapit", "after": "dokończenie"},
                    {"id": 1, "before": "inny", "after": "tekst"},
                ]
            )

        self.assertEqual(result, {0: "merge"})
        self.assertEqual(validator.request_count, 1)

    def test_image_break_ids_outside_the_batch_are_ignored(self):
        response = io.BytesIO(
            json.dumps(
                {"choices": [{"message": {"content": '{"actions":[{"id":99,"action":"merge"},{"id":-1,"action":"split"}]}'}}]}
            ).encode("utf-8")
        )
        validator = FlowEditor("http://127.0.0.1:8082/v1", QWEN_MODEL, "Qwen3.5 9B Q4_K_M")

        with patch("skanllm_core.llm.urlopen", return_value=response):
            result = validator.image_breaks([{"id": 0, "before": "akapit", "after": "dokończenie"}])

        self.assertEqual(result, {})
        self.assertIsNone(validator.last_error)

    def test_editor_total_request_budget_is_not_reset_between_calls(self):
        response = io.BytesIO(
            json.dumps(
                {"choices": [{"message": {"content": '{"actions":[{"id":0,"action":"merge"}]}'}}]}
            ).encode("utf-8")
        )
        validator = FlowEditor("http://127.0.0.1:8082/v1", QWEN_MODEL, "Qwen3.5 9B Q4_K_M", max_requests=1)
        candidates = [{"id": 0, "before": "akapit", "after": "dokończenie"}]

        with patch("skanllm_core.llm.urlopen", return_value=response) as request:
            first = validator.image_breaks(candidates)
            second = validator.image_breaks(candidates)

        self.assertEqual(first, {0: "merge"})
        self.assertEqual(second, {})
        self.assertIn("limit", validator.last_error)
        self.assertEqual(validator.total_requests, 1)
        self.assertEqual(request.call_count, 1)

    def test_qwen_list_levels_payload_and_validation(self):
        response = io.BytesIO(
            json.dumps(
                {"choices": [{"message": {"content": '{"groups":[{"id":0,"levels":[1,2,2]}]}'}}]}
            ).encode("utf-8")
        )
        validator = FlowEditor("http://127.0.0.1:8082/v1", QWEN_MODEL, "Qwen3.5 9B Q4_K_M")

        with patch("skanllm_core.llm.urlopen", return_value=response) as request:
            levels = validator.list_levels([{"id": 0, "items": ["a", "b", "c"]}])

        self.assertEqual(levels, {0: [1, 2, 2]})
        self.assertEqual(validator.request_count, 1)
        payload = json.loads(request.call_args.args[0].data)
        self.assertEqual(payload["temperature"], 0.2)
        self.assertEqual(payload["top_p"], 0.8)
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})
        self.assertIn('"levels"', payload["messages"][0]["content"])

    def test_qwen_rejects_levels_that_jump_more_than_one(self):
        response = io.BytesIO(
            json.dumps(
                {"choices": [{"message": {"content": '{"groups":[{"id":0,"levels":[1,3,2]}]}'}}]}
            ).encode("utf-8")
        )
        validator = FlowEditor("http://127.0.0.1:8082/v1", QWEN_MODEL, "Qwen3.5 9B Q4_K_M")

        with patch("skanllm_core.llm.urlopen", return_value=response):
            levels = validator.list_levels([{"id": 0, "items": ["a", "b", "c"]}])

        self.assertEqual(levels, {})
        self.assertIn("nieprawidłowe poziomy", validator.last_error)

    def test_editor_parses_first_json_object_with_trailing_text(self):
        contents = [
            '{"groups":[{"id":0,"levels":[1,1]}]} {"extra":1}',
            '{"groups":[{"id":0,"levels":[1,1]}]}<|im_end|>',
        ]
        for content in contents:
            with self.subTest(content=content):
                response = io.BytesIO(
                    json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8")
                )
                validator = FlowEditor("http://127.0.0.1:8082/v1", QWEN_MODEL, "Qwen3.5 9B Q4_K_M")

                with patch("skanllm_core.llm.urlopen", return_value=response):
                    levels = validator.list_levels([{"id": 0, "items": ["a", "b"]}])

                self.assertEqual(levels, {0: [1, 1]})
                self.assertIsNone(validator.last_error)

    def test_toc_infers_ksiega_parts_and_roman_chapters(self):
        image = Image.new("RGB", (1000, 1400), "white")
        titles = [
            "Księga pierwsza Nadświat",
            "I Pierwsza opowieść",
            "II Druga opowieść",
            "Wtrącenie bez numeru",
            "Księga druga Podświat",
            "I Nowy początek",
        ]
        blocks = [
            block("SectionHeader", f"<p>{title}</p>", index, (100, 50 + index * 60, 900, 100 + index * 60))
            for index, title in enumerate(titles)
        ]
        document = ExportDocument("ksiegi.pdf", [(image, blocks)])

        fix_document_flow(document)

        self.assertEqual(
            [(entry.level, entry.text) for entry in document.toc_entries],
            [
                (1, "Księga pierwsza - Nadświat"),
                (2, "I. Pierwsza opowieść"),
                (2, "II. Druga opowieść"),
                (1, "Księga druga - Podświat"),
                (2, "I. Nowy początek"),
            ],
        )
        self.assertEqual({entry.level for entry in document.toc_entries}, {1, 2})

    def test_toc_infers_czesc_parts_arabic_chapters_and_subsections(self):
        image = Image.new("RGB", (1000, 1400), "white")
        blocks = [
            block("PageHeader", "<h1>1. BIEGĄCY NAGŁÓWEK</h1>", 0, (100, 20, 900, 60)),
            block("SectionHeader", "<h1><b>Część I.</b></h1>", 1, (100, 100, 900, 150)),
            block("Text", "<p><b>Wprowadzenie</b></p>", 2, (100, 160, 900, 200)),
            block("SectionHeader", "<h1>1</h1>", 3, (100, 220, 900, 260)),
            block("SectionHeader", "<h2><b>PIERWSZY ROZDZIAŁ</b></h2>", 4, (100, 280, 900, 330)),
            block("SectionHeader", "<h3>1.1. Podrozdział</h3>", 5, (100, 350, 900, 390)),
            block("SectionHeader", "<h3>1.2. Inny podrozdział</h3>", 6, (100, 410, 900, 450)),
            block("SectionHeader", "<h1><b>Cześć II.</b></h1>", 7, (100, 480, 900, 530)),
            block("Text", "<p><b>Druga część</b></p>", 8, (100, 540, 900, 580)),
            block("SectionHeader", "<h1>2</h1>", 9, (100, 600, 900, 640)),
            block("SectionHeader", "<h2><b>DRUGI ROZDZIAŁ: EKG I CT</b></h2>", 10, (100, 660, 900, 710)),
            block("SectionHeader", "<h1>SKOROWIDZ</h1>", 11, (100, 730, 900, 770)),
        ]
        document = ExportDocument("podrecznik.pdf", [(image, blocks)])

        report = fix_document_flow(document)

        self.assertEqual(
            [(entry.level, entry.text) for entry in document.toc_entries],
            [
                (1, "Część I. Wprowadzenie"),
                (2, "1. Pierwszy rozdział"),
                (3, "1.1. Podrozdział"),
                (3, "1.2. Inny podrozdział"),
                (1, "Część II. Druga część"),
                (2, "2. Drugi rozdział: EKG i CT"),
                (1, "SKOROWIDZ"),
            ],
        )
        self.assertEqual(report.headings, 7)
        self.assertEqual({entry.level for entry in document.toc_entries}, {1, 2, 3})
        self.assertNotIn("BIEGĄCY NAGŁÓWEK", [entry.text for entry in document.toc_entries])

    def test_toc_guidelines_ignore_page_furniture_even_with_headings(self):
        image = Image.new("RGB", (1000, 1400), "white")
        header = block("PageHeader", "<h1>1. BIEGĄCY NAGŁÓWEK</h1>", 0, (100, 20, 900, 60))
        footer = block("PageFooter", "<h2>Stopka</h2>", 1, (100, 1340, 900, 1380))
        scanned = block("TableOfContents", "<h1>Spis treści</h1>", 2, (100, 100, 900, 140))
        content = block("SectionHeader", "<p>Rozdział 1</p>", 3, (100, 200, 900, 240))
        document = ExportDocument("furniture.pdf", [(image, [header, footer, scanned, content])])

        entries = document_toc(document)

        self.assertEqual([entry.text for entry in entries], ["Rozdział 1"])
        for furniture in (header, footer, scanned):
            self.assertNotIn("<h1", furniture.html)
            self.assertNotIn("<h2", furniture.html)

    def test_sentence_case_keeps_short_acronyms_and_numbered_parts(self):
        self.assertEqual(
            _sentence_case("CZĘŚĆ I. ZASADY BEZPIECZEŃSTWA I EKG"),
            "Część I. Zasady bezpieczeństwa i EKG",
        )
        self.assertEqual(_sentence_case("CHOROBY NACZYŃ A CT I MR"), "Choroby naczyń a CT i MR")
        self.assertEqual(_sentence_case("WHO ORAZ USG"), "WHO oraz USG")

    def test_pdf_toc_is_authoritative_and_matched_to_body_headings(self):
        image = Image.new("RGB", (1000, 1400), "white")
        heading = block("SectionHeader", "<h2>PIERWSZY ROZDZIAŁ</h2>", 0, (100, 100, 900, 140))
        body = block("Text", "<p>Treść rozdziału.</p>", 1, (100, 160, 900, 200))
        document = ExportDocument("outline.pdf", [(image, [heading, body])])
        document.pdf_toc = [
            TocEntry(1, "Część I. Wstęp", "", 1),
            TocEntry(2, "1. Pierwszy rozdział", "", 1),
            TocEntry(2, "2. Rozdział bez nagłówka", "", 1),
        ]

        report = fix_document_flow(document)
        html = render_html("outline", [document])

        self.assertEqual(
            [(entry.level, entry.text) for entry in document.toc_entries],
            [(1, "Część I. Wstęp"), (2, "1. Pierwszy rozdział"), (2, "2. Rozdział bez nagłówka")],
        )
        self.assertEqual(report.headings, 3)
        self.assertTrue(all(entry.anchor for entry in document.toc_entries))
        self.assertEqual(len({entry.anchor for entry in document.toc_entries}), 3)
        self.assertIn("1. Pierwszy rozdział", heading.html)
        for entry in document.toc_entries:
            self.assertIn(f'id="{entry.anchor}"', html)


    def test_editing_reports_page_progress_and_document_progress(self):
        image = Image.new("RGB", (1000, 1400), "white")
        pages = [
            (image, [block("Text", f"<p>Strona {number}</p>", 0, (100, 100, 900, 160))])
            for number in range(8)
        ]
        document = ExportDocument("postep.pdf", pages)
        events = []

        report = fix_document_flow(
            document,
            progress=lambda stage, current, total: events.append((stage, current, total)),
            fixes={"toc": False, "page_furniture": False},
        )

        self.assertFalse(report.llm_skipped)
        self.assertIn(("Redaguję nagłówki", 1, 8), events)
        self.assertIn(("Redaguję nagłówki", 8, 8), events)
        self.assertIn(("Porządkuję kolejność bloków", 1, 8), events)

    def test_toc_off_does_not_ask_editor_for_heading_levels(self):
        image = Image.new("RGB", (1000, 1400), "white")
        document = ExportDocument(
            "bez-spisu.pdf",
            [(image, [block("SectionHeader", "<p>Rozdział</p>", 0, (100, 100, 900, 160))])],
        )

        class FakeHeadingValidator(FakeListValidator):
            def __init__(self):
                super().__init__()
                self.heading_calls = []

            def headings(self, blocks):
                self.heading_calls.append(blocks)
                return {0: 1}

        validator = FakeHeadingValidator()
        report = fix_document_flow(
            document,
            validator=validator,
            fixes={"toc": False, "llm_headings": True},
        )

        self.assertEqual(validator.heading_calls, [])
        self.assertFalse(report.llm_skipped)
        self.assertEqual(document.toc_entries, [])

    def test_pause_stops_editing_before_the_next_page(self):
        image = Image.new("RGB", (1000, 1400), "white")
        pages = [
            (image, [block("Text", f"<p>Strona {number}</p>", 0, (100, 100, 900, 160))])
            for number in range(4)
        ]
        document = ExportDocument("pauza.pdf", pages)

        with self.assertRaises(FlowPaused):
            fix_document_flow(
                document,
                should_pause=lambda: True,
                fixes={"toc": False, "page_furniture": False},
            )

    def test_large_document_edits_in_page_chunks(self):
        image = Image.new("RGB", (1000, 1400), "white")
        pages = [
            (
                image,
                [
                    block("Text", "<p>Zdanie bez</p>", 0, (100, 100, 900, 160)),
                    block("Text", "<p>kropki na końcu</p>", 1, (100, 200, 900, 260)),
                ],
            )
            for _ in range(301)
        ]
        document = ExportDocument("duzy.pdf", pages)

        class FakeChunkValidator(FakeListValidator):
            def __init__(self):
                super().__init__()
                self.page_counts = []

            def merge_pairs(self, candidates, pages):
                self.page_counts.append(len(pages))
                self.request_count += 1
                return set()

        validator = FakeChunkValidator()
        report = fix_document_flow(
            document,
            validator=validator,
            fixes={"toc": False, "page_furniture": False},
        )

        self.assertFalse(report.llm_skipped)
        self.assertGreater(len(validator.page_counts), 1)
        self.assertLessEqual(max(validator.page_counts), 301)

    def test_chunked_merge_joins_sentences_across_the_border(self):
        image = Image.new("RGB", (1000, 1400), "white")
        pages = [
            (image, [block("Text", f"<p>Strona {number}.</p>", 0, (100, 100, 900, 160))])
            for number in range(300)
        ]
        pages[299] = (image, [block("Text", "<p>Zdanie bez</p>", 0, (100, 100, 900, 160))])
        pages.append((image, [block("Text", "<p>kropki na końcu</p>", 0, (100, 100, 900, 160))]))
        document = ExportDocument("granica.pdf", pages)

        class MergeAllValidator(FakeListValidator):
            def merge_pairs(self, candidates, pages):
                self.request_count += 1
                return set(range(len(candidates)))

        fix_document_flow(
            document,
            validator=MergeAllValidator(),
            fixes={"toc": False, "page_furniture": False},
        )

        self.assertEqual(len(document.pages), 300)
        self.assertIn("kropki na końcu", document.pages[299][1][0].html)
        self.assertIn("Zdanie bez", document.pages[299][1][0].html)

    def test_zero_page_limit_disables_llm_editing(self):
        image = Image.new("RGB", (1000, 1400), "white")
        document = ExportDocument(
            "bez-llm.pdf",
            [(image, [block("SectionHeader", "<p>Rozdział</p>", 0, (100, 100, 900, 160))])],
        )

        class FakeHeadingValidator(FakeListValidator):
            def __init__(self):
                super().__init__()
                self.heading_calls = []

            def headings(self, blocks):
                self.heading_calls.append(blocks)
                return {0: 1}

        validator = FakeHeadingValidator()
        with patch("skanllm_core.flow.MAX_LLM_PAGES", 0):
            report = fix_document_flow(document, validator=validator)

        self.assertTrue(report.llm_skipped)
        self.assertEqual(validator.heading_calls, [])
        self.assertEqual(validator.calls, [])

    def test_heading_requests_are_batched(self):
        validator = FlowEditor("http://127.0.0.1:8082/v1", QWEN_MODEL, "Test")
        blocks = [{"id": index, "text": f"Rozdział {index}"} for index in range(60)]
        batches = []

        def fake_request(payload):
            prompt = payload["messages"][0]["content"]
            found = [item["id"] for item in blocks if f'"Rozdział {item["id"]}"' in prompt]
            batches.append(len(found))
            return {"headings": [{"id": value, "level": 1} for value in found]}

        with patch.object(validator, "_request", side_effect=fake_request):
            levels = validator.headings(blocks)

        self.assertEqual(sum(batches), 60)
        self.assertLessEqual(max(batches), 24)
        self.assertGreater(len(batches), 1)
        self.assertEqual(sorted(levels), list(range(60)))


if __name__ == "__main__":
    unittest.main()

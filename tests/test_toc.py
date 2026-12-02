import json
import tempfile
import unittest
from pathlib import Path

from pypdf import PdfWriter

from skanllm_core.export import TocEntry
from skanllm_core.toc import PdfTocEntry, assign_anchors, extract_pdf_toc, looks_like_file_id, toc_from_json, toc_to_json


def build_pdf(path: Path) -> None:
    writer = PdfWriter()
    for _ in range(5):
        writer.add_blank_page(width=612, height=792)

    part_one = writer.add_outline_item("  Part   One  ", 0)
    writer.add_outline_item("Chapter 1", 1, parent=part_one)
    writer.add_outline_item("Chapter 2", 2, parent=part_one)
    writer.add_outline_item("Part Two", 3)
    writer.add_outline_item("Index", 4)
    with path.open("wb") as handle:
        writer.write(handle)


class FileIdTitleTests(unittest.TestCase):
    def test_scan_file_names_are_not_toc_entries(self):
        self.assertTrue(looks_like_file_id("001_101756831"))
        self.assertTrue(looks_like_file_id("001_101756831.jpg"))
        self.assertFalse(looks_like_file_id("Rozdział I"))
        self.assertFalse(looks_like_file_id("1922"))

    def test_saved_outline_drops_scan_file_names(self):
        payload = json.dumps(
            [
                {"level": 1, "title": "001_101756831", "page": 1},
                {"level": 1, "title": "Wstęp", "page": 2},
            ]
        )

        entries = toc_from_json(payload)

        self.assertEqual([entry.title for entry in entries], ["Wstęp"])


class ExtractPdfTocTests(unittest.TestCase):
    def test_reads_nested_outline(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "outline.pdf"
            build_pdf(path)

            entries = extract_pdf_toc(path)

        self.assertEqual(
            entries,
            [
                PdfTocEntry(1, "Part One", 1),
                PdfTocEntry(2, "Chapter 1", 2),
                PdfTocEntry(2, "Chapter 2", 3),
                PdfTocEntry(1, "Part Two", 4),
                PdfTocEntry(1, "Index", 5),
            ],
        )

    def test_pdf_without_outline_is_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "plain.pdf"
            writer = PdfWriter()
            writer.add_blank_page(width=612, height=792)
            with path.open("wb") as handle:
                writer.write(handle)

            self.assertEqual(extract_pdf_toc(path), [])


class JsonTests(unittest.TestCase):
    def test_round_trip(self):
        entries = [
            PdfTocEntry(1, "Wstęp", 1),
            PdfTocEntry(2, "Rozdział", None),
        ]

        encoded = toc_to_json(entries)

        self.assertEqual(
            json.loads(encoded),
            [{"level": 1, "title": "Wstęp", "page": 1}, {"level": 2, "title": "Rozdział", "page": None}],
        )
        self.assertEqual(toc_from_json(encoded), entries)
        self.assertEqual(toc_from_json(encoded.encode("utf-8")), entries)

    def test_empty_and_invalid_input(self):
        for value in (None, "", b"", "not json", "{}", "42", "[1, 2]", '{"level": 1}'):
            self.assertEqual(toc_from_json(value), [])

    def test_round_trip_of_empty_list(self):
        self.assertEqual(toc_to_json([]), "[]")
        self.assertEqual(toc_from_json("[]"), [])


class AssignAnchorsTests(unittest.TestCase):
    def test_sequential_anchors_preserve_data(self):
        entries = [
            PdfTocEntry(1, "Part One", 1),
            PdfTocEntry(2, "Chapter 1", 2),
            PdfTocEntry(2, "Chapter 2", 3),
            PdfTocEntry(1, "Index", 5),
        ]

        anchors = assign_anchors(entries)

        self.assertEqual([entry.anchor for entry in anchors], ["pdf-0", "pdf-1", "pdf-2", "pdf-3"])
        self.assertTrue(all(isinstance(entry, TocEntry) for entry in anchors))
        self.assertEqual(
            [(entry.level, entry.text, entry.page) for entry in anchors],
            [(entry.level, entry.title, entry.page) for entry in entries],
        )

    def test_custom_prefix(self):
        anchors = assign_anchors([PdfTocEntry(1, "Part One", 1)], prefix="toc-")
        self.assertEqual(anchors[0].anchor, "toc-0")


if __name__ == "__main__":
    unittest.main()

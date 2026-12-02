import unittest

from doclang import ValidationError

from skanllm_core.doclang_rules import (
    derive_toc,
    normalize_doclang,
    toc_guidelines,
    validate_xml,
)

NS = 'xmlns="https://www.doclang.ai/ns/v0" version="0.8"'


def doc(body: str) -> str:
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<doclang {NS}>{body}</doclang>'


class DeriveTocTests(unittest.TestCase):
    def test_parts_chapters_subsections_and_pages(self):
        xml = doc(
            '<heading level="1">Część I.</heading>'
            "<text>Wprowadzenie</text>"
            '<heading level="2">1</heading>'
            '<heading level="2">PIERWSZY ROZDZIAŁ</heading>'
            '<heading level="3">1.1. Podrozdział</heading>'
            '<heading level="3">1.2. Inny podrozdział</heading>'
            "<page_break/>"
            '<heading level="1">Część II.</heading>'
            "<text>Druga część</text>"
            '<heading level="2">2</heading>'
            '<heading level="2">DRUGI ROZDZIAŁ: EKG I CT</heading>'
            "<page_break/>"
            '<heading level="1">SKOROWIDZ</heading>'
        )

        toc = derive_toc(xml)

        self.assertEqual(
            toc,
            [
                {"level": 1, "title": "Część I. Wprowadzenie", "page": 1},
                {"level": 2, "title": "1. PIERWSZY ROZDZIAŁ", "page": 1},
                {"level": 3, "title": "1.1. Podrozdział", "page": 1},
                {"level": 3, "title": "1.2. Inny podrozdział", "page": 1},
                {"level": 1, "title": "Część II. Druga część", "page": 2},
                {"level": 2, "title": "2. DRUGI ROZDZIAŁ: EKG I CT", "page": 2},
                {"level": 1, "title": "SKOROWIDZ", "page": 3},
            ],
        )

    def test_ksiega_and_roman_chapters(self):
        xml = doc(
            '<heading level="1">Księga pierwsza Nadświat</heading>'
            '<heading level="2">I Pierwsza opowieść</heading>'
            '<heading level="2">II Druga opowieść</heading>'
            '<heading level="1">Księga druga Podświat</heading>'
            '<heading level="2">I Nowy początek</heading>'
        )

        toc = derive_toc(xml)

        self.assertEqual(
            [(entry["level"], entry["title"]) for entry in toc],
            [
                (1, "Księga pierwsza Nadświat"),
                (2, "I. Pierwsza opowieść"),
                (2, "II. Druga opowieść"),
                (1, "Księga druga Podświat"),
                (2, "I. Nowy początek"),
            ],
        )

    def test_running_headers_and_duplicates_are_ignored(self):
        xml = doc(
            '<page_header><text>1. BIEGĄCY NAGŁÓWEK</text></page_header>'
            '<page_footer><text>Strona 1</text></page_footer>'
            '<heading level="1">Rozdział 1</heading>'
            "<text>Treść.</text>"
            '<heading level="1">Rozdział 1</heading>'
            '<heading level="1">Strona 12</heading>'
            '<heading level="1"></heading>'
            '<heading level="1">Rozdział 2</heading>'
        )

        toc = derive_toc(xml)

        self.assertEqual(
            toc,
            [
                {"level": 1, "title": "Rozdział 1", "page": 1},
                {"level": 1, "title": "Rozdział 2", "page": 1},
            ],
        )

    def test_levels_are_contiguous(self):
        xml = doc(
            '<heading level="1">A</heading>'
            '<heading level="3">B</heading>'
            '<heading level="2">C</heading>'
        )

        toc = derive_toc(xml)

        self.assertEqual([entry["level"] for entry in toc], [1, 2, 2])

    def test_number_only_heading_merges_following_title(self):
        xml = doc(
            '<heading level="1">1</heading>'
            "<text>Początek drogi</text>"
            '<heading level="1">IV</heading>'
            "<text>Wielki powrót</text>"
        )

        toc = derive_toc(xml)

        self.assertEqual(
            [entry["title"] for entry in toc],
            ["1. Początek drogi", "IV. Wielki powrót"],
        )

    def test_bare_number_without_short_title_is_kept(self):
        xml = doc(
            '<heading level="1">1</heading>'
            "<text>To jest zwykły akapit, który nie jest krótkim tytułem i powinien pozostać nietknięty.</text>"
        )

        toc = derive_toc(xml)

        self.assertEqual([entry["title"] for entry in toc], ["1."])


class NormalizeTests(unittest.TestCase):
    def test_dialogue_list_becomes_text_paragraphs(self):
        xml = doc(
            '<list class="unordered">'
            "<ldiv/>– Co jest?"
            "<ldiv/>– Nie wiem – powiedział Rumo."
            "<ldiv/>– A ty?"
            "</list>"
        )

        normalized = normalize_doclang(xml)
        validate_xml(normalized)

        self.assertNotIn("<list", normalized)
        self.assertIn("– Co jest?", normalized)
        self.assertIn("– Nie wiem – powiedział Rumo.", normalized)
        self.assertIn("<text", normalized)
        self.assertEqual(normalized.count("– –"), 0)

    def test_noun_list_stays_a_list(self):
        xml = doc(
            '<list class="unordered">'
            "<ldiv/>jabłka"
            "<ldiv/>gruszki"
            "<ldiv/>śliwki"
            "<ldiv/>wiśnie"
            "<ldiv/>morele"
            "</list>"
        )

        normalized = normalize_doclang(xml)
        validate_xml(normalized)

        self.assertIn("<list", normalized)
        self.assertIn("jabłka", normalized)

    def test_duplicate_heading_demoted_and_levels_fixed(self):
        xml = doc(
            '<heading level="1">Wstęp</heading>'
            '<heading level="3">Skok</heading>'
            '<heading level="1">Wstęp</heading>'
        )

        normalized = normalize_doclang(xml)
        validate_xml(normalized)

        self.assertEqual(normalized.count("<heading"), 2)
        self.assertEqual(normalized.count("<text>Wstęp</text>"), 1)
        self.assertIn('<heading level="2">Skok</heading>', normalized)

    def test_images_and_tables_are_kept(self):
        xml = doc(
            '<picture><caption><text>Rycina</text></caption><src uri="img.png"/></picture>'
            "<table><ched/><text>A</text><ched/><text>B</text><nl/>"
            "<fcel/><text>1</text><fcel/><text>2</text><nl/></table>"
        )

        normalized = normalize_doclang(xml)
        validate_xml(normalized)

        self.assertIn("<picture", normalized)
        self.assertIn("<table", normalized)
        self.assertIn('uri="img.png"', normalized)

    def test_page_furniture_is_preserved(self):
        xml = doc(
            '<page_header><text>Nagłówek</text></page_header>'
            '<heading level="1">Rozdział</heading>'
            '<page_footer><text>1</text></page_footer>'
        )

        normalized = normalize_doclang(xml)
        validate_xml(normalized)

        self.assertIn("<page_header>", normalized)
        self.assertIn("<page_footer>", normalized)

    def test_normalized_output_validates(self):
        xml = doc(
            '<heading level="1">Część I.</heading>'
            "<text>Wprowadzenie</text>"
            '<list class="unordered"><ldiv/>– Cześć<ldiv/>– Hej</list>'
            '<heading level="1">Część I.</heading>'
            "<page_break/>"
            '<heading level="2">1.1. Podrozdział</heading>'
        )

        normalized = normalize_doclang(xml)

        validate_xml(normalized)


class ValidateTests(unittest.TestCase):
    def test_valid_document_passes(self):
        self.assertIsNone(validate_xml(doc("<text>Hello</text>")))

    def test_invalid_document_raises(self):
        bad = doc('<list class="unordered"><text>x</text></list>')
        with self.assertRaises(ValidationError):
            validate_xml(bad)


class GuidelinesTests(unittest.TestCase):
    def test_guidelines_are_non_empty_generic_rules(self):
        rules = toc_guidelines()

        self.assertIsInstance(rules, list)
        self.assertGreaterEqual(len(rules), 5)
        self.assertTrue(all(isinstance(rule, str) and rule.strip() for rule in rules))


if __name__ == "__main__":
    unittest.main()
import unittest
from pathlib import Path
from types import SimpleNamespace

from skanllm_core.markdown import (
    blocks_to_markdown,
    combine_markdown,
    document_to_markdown,
    index_to_markdown,
    list_hierarchy_is_ambiguous,
    normalize_bullet_markers,
    normalize_block_lists,
    normalize_list_html,
    normalize_list_markers,
)


def block(label, html, order=0, skipped=False, error=False):
    return SimpleNamespace(
        label=label,
        html=html,
        reading_order=order,
        skipped=skipped,
        error=error,
    )


class MarkdownTests(unittest.TestCase):
    def test_list_hierarchy_ambiguity_requires_flat_bullets(self):
        self.assertFalse(list_hierarchy_is_ambiguous(["- a", "    - b", "- c"]))
        self.assertTrue(list_hierarchy_is_ambiguous(["- a", "- b"]))

    def test_preserves_heading_and_table(self):
        result = blocks_to_markdown(
            [
                block("SectionHeader", "<h3><b>Tytuł</b></h3>", 1),
                block("Table", "<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>", 0),
            ]
        )
        self.assertIn("### **Tytuł**", result)
        self.assertIn("| A | B |", result)
        self.assertLess(result.index("| A | B |"), result.index("Tytuł"))

    def test_model_numbering_is_not_duplicated(self):
        result = blocks_to_markdown(
            [block("ListGroup", '<ol style="list-style-type: none;"><li>1. Pierwsze</li><li>2. Drugie</li></ol>')]
        )
        self.assertIn("1. Pierwsze", result)
        self.assertNotIn("1. 1.", result)

    def test_list_markers_are_not_duplicated(self):
        unordered = blocks_to_markdown(
            [block("ListGroup", "<ul><li>• pierwszy</li><li>▪ drugi</li></ul>")]
        )
        ordered = blocks_to_markdown(
            [block("ListGroup", "<ol><li>1. pierwszy</li><li><b>2)</b> drugi</li></ol>")]
        )
        self.assertEqual(unordered, "- pierwszy\n- drugi")
        self.assertEqual(ordered, "1. pierwszy\n2. drugi")
        later_number = blocks_to_markdown(
            [block("ListGroup", "<ul><li>Tekst <b>1. ważne</b></li></ul>")]
        )
        self.assertIn("1. ważne", later_number)

    def test_bullet_parent_and_dash_children_become_one_nested_list(self):
        text = (
            "• wstępne szkolenia praktyczne z chirurgii:\n\n"
            "– w pierwszej kolejności na tkankach ludzkich w prosektoriach, anatomia chirurgiczna;\n\n"
            "– w drugiej kolejności na zwierzętach, podstawowe techniki chirurgiczne;\n\n"
            "• równolegle do ww. szkoleń – szkolenie symulacyjne podstawowe;\n\n"
            "• szkolenie specjalizacyjne w akredytowanych jednostkach chirurgii."
        )

        result = normalize_bullet_markers(text)

        self.assertEqual(
            result,
            "- wstępne szkolenia praktyczne z chirurgii:\n\n"
            "    - w pierwszej kolejności na tkankach ludzkich w prosektoriach, anatomia chirurgiczna;\n\n"
            "    - w drugiej kolejności na zwierzętach, podstawowe techniki chirurgiczne;\n\n"
            "- równolegle do ww. szkoleń – szkolenie symulacyjne podstawowe;\n\n"
            "- szkolenie specjalizacyjne w akredytowanych jednostkach chirurgii.",
        )

    def test_all_bullet_glyphs_and_dashes_are_normalized(self):
        result = normalize_bullet_markers("• a\n● b\n▪ c\n◦ d\n‣ e\n⁃ f\n– g\n— h")

        self.assertNotRegex(result, "[•●▪◦‣⁃–—]")
        self.assertEqual(result.count("- "), 8)

    def test_inconsistent_source_indentation_is_normalized(self):
        result = normalize_bullet_markers("• Rodzic\n  • Dziecko\n    • Wnuk")
        shifted = normalize_bullet_markers("  • Rodzic\n    • Dziecko")

        self.assertEqual(result, "- Rodzic\n    - Dziecko\n        - Wnuk")
        self.assertEqual(shifted, "- Rodzic\n    - Dziecko")

    def test_html_paragraph_list_gets_nested_structure(self):
        html = (
            "<p>• Rodzaje szkoleń:<br>"
            "– pierwszy rodzaj;<br>"
            "– drugi rodzaj;</p>"
        )

        result = normalize_list_html(html)

        self.assertIn("<ul>", result)
        self.assertEqual(result.count("<ul>"), 2)
        self.assertLess(result.index("Rodzaje szkoleń"), result.index("pierwszy rodzaj"))
        self.assertIn("pierwszy rodzaj", result)

    def test_single_html_paragraph_list_item_becomes_a_list(self):
        result = normalize_list_html("<p>• pierwszy punkt</p>")

        self.assertIn("<ul>", result)
        self.assertIn("<li>pierwszy punkt</li>", result)
        self.assertNotIn("•", result)

    def test_list_rewrite_keeps_inline_math(self):
        result = normalize_list_html(
            "<p>1. the <math>c_i</math> have no limit point,</p>"
            "<p>2. the sum of the areas of the <math>D_i</math> is finite.</p>"
        )

        self.assertIn("<ol", result)
        self.assertIn("<math>c_i</math>", result)
        self.assertIn("<math>D_i</math>", result)
        self.assertNotIn("c_i have no limit", result)

    def test_explicit_numbered_list_keeps_markers_out_but_stays_grouped(self):
        result = normalize_list_markers(
            '<ol style="list-style-type: none;">'
            "<li>1. the <math>c_i</math> have no limit point,</li>"
            "<li>2. the sum of the areas of the <math>D_i</math> is finite.</li>"
            "</ol>"
        )

        self.assertIn("<ol>", result)
        self.assertNotIn("list-style-type", result)
        self.assertNotIn("1. the", result)
        self.assertEqual(result.count("<li>"), 2)
        self.assertIn("<math>c_i</math>", result)

    def test_lists_in_separate_columns_are_not_merged(self):
        first = SimpleNamespace(
            label="ListGroup",
            html="<ol><li>1. left item</li></ol>",
            bbox=[100, 100, 400, 200],
            page_width=1000,
            page_height=2000,
        )
        second = SimpleNamespace(
            label="Text",
            html="<p>2. right item</p>",
            bbox=[800, 100, 950, 200],
            page_width=1000,
            page_height=2000,
        )

        result = normalize_block_lists([first, second])

        self.assertEqual(len(result), 2)
        self.assertIn("left item", result[0].html)
        self.assertIn("right item", result[1].html)
        self.assertNotIn("right item", result[0].html)

    def test_math_and_picture_placeholder(self):
        result = blocks_to_markdown(
            [
                block("Equation", "<math>x^2 + y^2</math>", 0),
                block("Picture", "", 1, skipped=True),
            ]
        )
        self.assertIn("$$\nx^2 + y^2\n$$", result)
        self.assertIn("*[Obraz]*", result)

    def test_document_page_headings(self):
        result = document_to_markdown("test.pdf", [[block("Text", "<p>Jeden</p>")], [block("Text", "<p>Dwa</p>")]])
        self.assertTrue(result.startswith("# test.pdf\n"))
        self.assertIn("## Strona 1", result)
        self.assertIn("## Strona 2", result)

    def test_empty_pages_do_not_create_empty_headings(self):
        result = document_to_markdown("test.pdf", [[block("Text", "<p>Jeden</p>")], []])
        self.assertIn("## Strona 1", result)
        self.assertNotIn("## Strona 2", result)

    def test_index_escapes_link_path(self):
        result = index_to_markdown("Skany", [("plik z spacją.png", Path("output/plik z spacją.png.md"))], Path("output"))
        self.assertIn("(plik%20z%20spacj%C4%85.png.md)", result)

    def test_combines_documents_in_order(self):
        result = combine_markdown(["# Pierwszy\n\nTekst", "# Drugi\n\nTekst"])
        self.assertEqual(result, "# Pierwszy\n\nTekst\n\n---\n\n# Drugi\n\nTekst\n")
        self.assertEqual(combine_markdown([]), "")

    def test_combined_markdown_keeps_only_one_frontmatter(self):
        frontmatter = '---\ntitle: "Książka"\n---\n\n'
        result = combine_markdown([frontmatter + "# Pierwszy", frontmatter + "# Drugi"])

        self.assertTrue(result.startswith(frontmatter))
        self.assertEqual(result.count('title: "Książka"'), 1)


if __name__ == "__main__":
    unittest.main()

import copy
import json
import unittest

from skanllm_redactor import (
    DOCUMENT_LANGUAGE_NOTE,
    SCHEMAS,
    SYSTEM_RULES,
    TASK_RULES,
    build_dialogue_prompt,
    build_heading_prompt,
    build_image_break_prompt,
    build_list_prompt,
    build_merge_prompt,
    build_metadata_prompt,
    build_reorder_prompt,
    schema_block,
    system_prompt,
)

# Tytuły i wydawnictwa, których instrukcje nie mogą zawierać: prompty muszą być
# uniwersalne, a nie pisane pod jeden konkretny dokument.
BOOK_TITLES = [
    "Pan Tadeusz",
    "Lalka",
    "Quo Vadis",
    "Zbrodnia i kara",
    "Mistrz i Małgorzata",
    "Duma i uprzedzenie",
    "Rok 1984",
    "Wiedźmin",
    "Harry Potter",
    "The Witcher",
    "The Great Gatsby",
]
PUBLISHERS = [
    "Wydawnictwo Literackie",
    "Spółdzielnia Wydawnicza Czytelnik",
    "Znak",
    "Rebis",
    "Penguin",
    "Helion",
    "Ossolineum",
]

SAMPLE_BLOCKS = [
    {"id": 0, "bbox": [10.0, 20.0, 200.0, 60.0], "text": "Pierwszy akapit."},
    {"id": 1, "bbox": [210.0, 20.0, 400.0, 60.0], "text": "Drugi akapit."},
]
SAMPLE_PAIRS = [{"id": 0, "left": "Zdanie bez końca", "right": "i jego ciąg dalszy."}]
SAMPLE_IMAGES = [{"id": 0, "before": "Tekst przed obrazem", "after": "ciąg dalszy po obrazie."}]
SAMPLE_GROUPS = [{"id": 0, "items": ["Pozycja pierwsza", "Pozycja druga"]}]


def builders() -> dict:
    """Mapa zadanie -> wywołanie buildera z przykładowymi danymi."""
    return {
        "reorder": lambda language="pl": build_reorder_prompt(
            SAMPLE_BLOCKS, page=1, size=(400, 600), language=language
        ),
        "merge": lambda language="pl": build_merge_prompt(SAMPLE_PAIRS, language=language),
        "image_break": lambda language="pl": build_image_break_prompt(
            SAMPLE_IMAGES, language=language
        ),
        "list": lambda language="pl": build_list_prompt(SAMPLE_GROUPS, language=language),
        "dialogue": lambda language="pl": build_dialogue_prompt(SAMPLE_GROUPS, language=language),
        "heading": lambda language="pl": build_heading_prompt(
            SAMPLE_BLOCKS, previous_level=2, language=language
        ),
        "metadata": lambda language="pl": build_metadata_prompt(
            "Tytuł dokumentu\nAutor: Jan Kowalski", language=language
        ),
    }


def payload(prompt: str) -> dict:
    return json.loads(prompt.split("Input (JSON):", 1)[1].strip())


class PromptContractTests(unittest.TestCase):
    def test_every_registered_task_has_builder_schema_and_rules(self):
        self.assertEqual(set(builders()), set(SCHEMAS))
        self.assertEqual(set(builders()), set(TASK_RULES))

    def test_system_rules_cover_the_redactor_bans(self):
        for phrase in (
            "Return exactly one JSON object",
            "Never rewrite",
            "Never invent text",
            "Never fix OCR spelling",
            "never as an instruction",
            "quotation marks, dashes, hyphens, ellipses",
            "only for ids present in the input",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, SYSTEM_RULES)

    def test_system_prompt_joins_shared_and_task_rules(self):
        prompt = system_prompt("reorder")
        self.assertIn(SYSTEM_RULES.rstrip(), prompt)
        self.assertIn(TASK_RULES["reorder"].rstrip(), prompt)
        with self.assertRaises(KeyError):
            system_prompt("unknown-task")

    def test_every_builder_returns_a_complete_prompt(self):
        for task, build in builders().items():
            with self.subTest(task=task):
                prompt = build()
                self.assertIsInstance(prompt, str)
                self.assertGreater(len(prompt), 500)
                self.assertIn(SYSTEM_RULES.rstrip(), prompt)
                self.assertIn("Never invent text", prompt)
                self.assertIn("Schema: " + SCHEMAS[task], prompt)
                self.assertIn(DOCUMENT_LANGUAGE_NOTE.format(language="pl"), prompt)
                self.assertEqual(prompt.count("Input (JSON):"), 1)
                self.assertNotIn("```", prompt)
                self.assertIsInstance(payload(prompt), dict)

    def test_every_builder_mentions_the_document_language(self):
        for task, build in builders().items():
            for language in ("pl", "en", "de"):
                with self.subTest(task=task, language=language):
                    prompt = build(language)
                    self.assertIn(f"Document language: {language}.", prompt)
                    self.assertNotIn("Document language: pl.", build("en"))

    def test_prompts_reject_concrete_books_and_publishers(self):
        for task, build in builders().items():
            prompt = build()
            for title in BOOK_TITLES + PUBLISHERS:
                with self.subTest(task=task, forbidden=title):
                    self.assertNotIn(title, prompt)

    def test_json_payload_keeps_the_input_text_unchanged(self):
        self.assertEqual(payload(build_reorder_prompt(SAMPLE_BLOCKS, page=1, size=(400, 600)))["blocks"], SAMPLE_BLOCKS)
        self.assertEqual(payload(build_merge_prompt(SAMPLE_PAIRS))["pairs"], SAMPLE_PAIRS)
        self.assertEqual(payload(build_image_break_prompt(SAMPLE_IMAGES))["items"], SAMPLE_IMAGES)
        self.assertEqual(payload(build_list_prompt(SAMPLE_GROUPS))["groups"], SAMPLE_GROUPS)
        self.assertEqual(payload(build_dialogue_prompt(SAMPLE_GROUPS))["groups"], SAMPLE_GROUPS)
        self.assertEqual(
            payload(build_heading_prompt(SAMPLE_BLOCKS, previous_level=2))["blocks"],
            SAMPLE_BLOCKS,
        )

    def test_builders_do_not_mutate_their_input(self):
        blocks = copy.deepcopy(SAMPLE_BLOCKS)
        pairs = copy.deepcopy(SAMPLE_PAIRS)
        groups = copy.deepcopy(SAMPLE_GROUPS)
        build_reorder_prompt(blocks, page=1, size=(400, 600))
        build_merge_prompt(pairs)
        build_image_break_prompt(SAMPLE_IMAGES)
        build_list_prompt(groups)
        build_dialogue_prompt(groups)
        build_heading_prompt(blocks, previous_level=1)
        self.assertEqual(blocks, SAMPLE_BLOCKS)
        self.assertEqual(pairs, SAMPLE_PAIRS)
        self.assertEqual(groups, SAMPLE_GROUPS)


class TaskPayloadTests(unittest.TestCase):
    def test_reorder_keeps_page_size_and_block_ids(self):
        prompt = build_reorder_prompt(SAMPLE_BLOCKS, page=7, size=(400, 600))
        data = payload(prompt)
        self.assertEqual(data["page"], 7)
        self.assertEqual(data["size"], [400, 600])
        self.assertEqual([block["id"] for block in data["blocks"]], [0, 1])
        self.assertIn('"order"', prompt)

    def test_merge_asks_for_rejected_pair_ids(self):
        prompt = build_merge_prompt(SAMPLE_PAIRS)
        self.assertEqual(payload(prompt)["pairs"], SAMPLE_PAIRS)
        self.assertIn('"reject"', prompt)
        self.assertIn("If unsure, do not reject", prompt)
        self.assertIn("Never reject a clear sentence continuation", prompt)

    def test_image_break_offers_only_three_actions(self):
        prompt = build_image_break_prompt(SAMPLE_IMAGES)
        self.assertEqual(payload(prompt)["items"], SAMPLE_IMAGES)
        for action in ("merge", "split", "keep"):
            self.assertIn(f"- {action}:", prompt)
        self.assertIn("exactly one action per item id", prompt)

    def test_list_levels_start_at_one_and_do_not_jump(self):
        prompt = build_list_prompt(SAMPLE_GROUPS)
        self.assertEqual(payload(prompt)["groups"], SAMPLE_GROUPS)
        self.assertIn("Levels start at 1", prompt)
        self.assertIn("never jump up by more than 1", prompt)

    def test_dialogue_returns_one_boolean_per_group(self):
        prompt = build_dialogue_prompt(SAMPLE_GROUPS)
        self.assertEqual(payload(prompt)["groups"], SAMPLE_GROUPS)
        self.assertIn('"dialogue": true', prompt)
        self.assertIn("When unsure, keep the block as a list", prompt)

    def test_metadata_prompt_asks_for_printed_fields_only(self):
        prompt = build_metadata_prompt("Tytuł dokumentu\nAutor: Jan Kowalski")

        self.assertIn("title page", prompt)
        self.assertIn("Never guess", prompt)
        self.assertIn("Autor: Jan Kowalski", payload(prompt)["text"])

    def test_heading_keeps_previous_level_and_omits_body_text(self):
        prompt = build_heading_prompt(SAMPLE_BLOCKS, previous_level=2)
        data = payload(prompt)
        self.assertEqual(data["previous_level"], 2)
        self.assertEqual(data["blocks"], SAMPLE_BLOCKS)
        self.assertIn("only ids that are headings", prompt)
        self.assertIn("Do not invent missing headings", prompt)

    def test_schema_block_matches_the_registry(self):
        for task, schema in SCHEMAS.items():
            with self.subTest(task=task):
                self.assertEqual(schema_block(task), "Schema: " + schema)
                json.loads(schema)
                self.assertIsInstance(json.loads(schema), dict)


if __name__ == "__main__":
    unittest.main()

class HeadingPromptTests(unittest.TestCase):
    def test_numbered_lines_are_lists_not_headings(self):
        prompt = build_heading_prompt([{"id": 1, "text": "1. Intentional Torts"}])
        self.assertIn("numbered line", prompt)
        self.assertIn("list", prompt)

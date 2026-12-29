import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "bench"
for source in (BENCH, ROOT / "packages/skanllm-core/src", ROOT / "packages/skanllm-redactor/src"):
    if str(source) not in sys.path:
        sys.path.insert(0, str(source))

import fetch  # noqa: E402
import redaction_bench  # noqa: E402


class ChunkPlanTests(unittest.TestCase):
    def test_three_chunks_use_three_different_datasets(self):
        plan = fetch.chunk_plan(3, 100, list(fetch.DATASETS))
        self.assertEqual([item[0] for item in plan], ["chunk-01-omnidocbench", "chunk-02-olmocr_bench", "chunk-03-omni_parse_bench"])
        self.assertEqual([item[1] for item in plan], ["omnidocbench", "olmocr_bench", "omni_parse_bench"])
        self.assertTrue(all(item[2] == 100 for item in plan))

    def test_chunks_cycle_when_more_chunks_than_sources(self):
        plan = fetch.chunk_plan(3, 50, ["omnidocbench", "olmocr_bench"])
        self.assertEqual([item[1] for item in plan], ["omnidocbench", "olmocr_bench", "omnidocbench"])


class RedactionBenchmarkTests(unittest.TestCase):
    def _fixture(self, root: Path) -> tuple[Path, Path]:
        corpus = root / "corpus"
        doc_dir = corpus / "omnidocbench" / "doc-one"
        doc_dir.mkdir(parents=True)
        (doc_dir / "meta.json").write_text(
            json.dumps(
                {
                    "dataset": "omnidocbench",
                    "doc": "doc-one",
                    "source_path": "doc-one.png",
                    "chunk": "chunk-01-omnidocbench",
                }
            ),
            encoding="utf-8",
        )
        (doc_dir / "gold.json").write_text(
            json.dumps(
                {
                    "source": "OmniDocBench",
                    "blocks": [
                        {
                            "category_type": "text_block",
                            "text": "Hello world.",
                            "poly": [10, 10, 200, 40],
                            "order": 0,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        ocr_results = root / "ocr"
        result_dir = ocr_results / "fake" / "omnidocbench" / "doc-one"
        result_dir.mkdir(parents=True)
        (result_dir / "ocr.md").write_text("Hello world.\n", encoding="utf-8")
        (result_dir / "run.json").write_text(json.dumps({"engine": "fake", "elapsed_s": 0.1}), encoding="utf-8")
        return corpus, ocr_results

    def _doc_fixture(
        self,
        root: Path,
        docs: list[str],
        engines: tuple[str, ...] = ("fake",),
        dataset: str = "omnidocbench",
    ) -> tuple[Path, Path]:
        corpus = root / "corpus"
        ocr_results = root / "ocr"
        for doc in docs:
            doc_dir = corpus / dataset / doc
            doc_dir.mkdir(parents=True, exist_ok=True)
            (doc_dir / "meta.json").write_text(
                json.dumps(
                    {
                        "dataset": dataset,
                        "doc": doc,
                        "source_path": f"{doc}.png",
                        "chunk": f"chunk-01-{dataset}",
                    }
                ),
                encoding="utf-8",
            )
            (doc_dir / "gold.json").write_text(
                json.dumps(
                    {
                        "source": "OmniDocBench",
                        "blocks": [
                            {
                                "category_type": "text_block",
                                "text": "Hello world.",
                                "poly": [10, 10, 200, 40],
                                "order": 0,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            for engine in engines:
                result_dir = ocr_results / engine / dataset / doc
                result_dir.mkdir(parents=True, exist_ok=True)
                (result_dir / "ocr.md").write_text("Hello world.\n", encoding="utf-8")
                (result_dir / "run.json").write_text(
                    json.dumps({"engine": engine, "elapsed_s": 0.1}), encoding="utf-8"
                )
        return corpus, ocr_results

    def test_versions_cover_lfm_nanbeige_and_deepseek_subagent(self):
        versions = redaction_bench.parse_versions("v1,v2,v3")
        self.assertEqual([item["key"] for item in versions], ["v1", "v2", "v3"])
        self.assertEqual(versions[0]["editor_key"], "lfm3-1.7b")
        self.assertEqual(versions[1]["editor_key"], "nanbeige-4.3-3b")
        self.assertEqual(versions[2]["kind"], "subagent")
        self.assertIn("deepseek", versions[2]["model"].lower())

    def test_merge_corrections_filters_unknown_post_rules_and_dedupes(self):
        target = redaction_bench.empty_corrections()
        redaction_bench.merge_corrections(
            target,
            {
                "prompt_rules": ["Rule A", "Rule A", "  "],
                "post_rules": ["strip_special_tokens", "not_allowed", "strip_special_tokens"],
                "snippet": "small snippet",
            },
        )
        self.assertEqual(target["prompt_rules"], ["Rule A"])
        self.assertEqual(target["post_rules"], ["strip_special_tokens"])
        self.assertEqual(target["snippet"], "small snippet")

    def test_post_rules_apply_conservatively(self):
        text = "Hello <|Section-Header|> world .\n\n12\n"
        result = redaction_bench.apply_post_rules(
            text, ["strip_special_tokens", "collapse_spaced_punctuation", "drop_standalone_page_number"]
        )
        self.assertNotIn("<|Section-Header|>", result)
        self.assertIn("world.", result)
        self.assertNotIn("\n12\n", result)

    def test_drop_page_number_is_table_safe(self):
        text = "Table\n\n34\n\n68\n\n## Summary"
        result = redaction_bench.apply_post_rules(text, ["drop_standalone_page_number"])
        self.assertIn("\n34\n", result)
        self.assertIn("\n68\n", result)
        single = redaction_bench.apply_post_rules("Hello.\n\nPage 4\n\nWorld.\n", ["drop_standalone_page_number"])
        self.assertNotIn("Page 4", single)
        self.assertIn("World.", single)

    def test_dedupe_repeated_lines_collapses_normalized_repeats(self):
        text = "Course Attributes:\n\n- C2: Humanities\n\n## C2: Humanities\n\nOther text.\n"
        result = redaction_bench.apply_post_rules(text, ["dedupe_repeated_lines"])
        self.assertEqual(result.count("Humanities"), 1)
        self.assertIn("Other text.", result)

    def test_metric_helpers_detect_degradation_and_pick_best(self):
        baseline = {"errors": 10, "tests": 20, "tests_passed": 12, "mean_cer": 0.2, "mean_wer": 0.3}
        worse = {"errors": 11, "tests": 20, "tests_passed": 12, "mean_cer": 0.2, "mean_wer": 0.3}
        fewer_tests = {"errors": 9, "tests": 20, "tests_passed": 11, "mean_cer": 0.2, "mean_wer": 0.3}
        better = {"errors": 8, "tests": 20, "tests_passed": 13, "mean_cer": 0.2, "mean_wer": 0.3}
        self.assertTrue(redaction_bench.metric_degraded(worse, baseline))
        self.assertTrue(redaction_bench.metric_degraded(fewer_tests, baseline))
        self.assertFalse(redaction_bench.metric_degraded(better, baseline))
        self.assertTrue(redaction_bench.metric_better(better, baseline))
        self.assertEqual(redaction_bench.correction_rank(baseline), (8, 10, 0.2, 0.3))


    def test_isolated_correction_store_is_scoped_per_engine_and_version(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            self.assertEqual(redaction_bench.active_corrections(out, "a", "v1", isolated=True), redaction_bench.empty_corrections())
            review = {
                "engine": "a",
                "version": "v1",
                "iteration": 5,
                "reviewer": {"kind": "deterministic-fallback", "model": "rule-analyzer"},
                "analysis": "test",
                "differences": [],
                "core": {"prompt_rules": ["shared-a-v1"], "post_rules": ["strip_special_tokens"]},
                "ocr": {"a": {"prompt_rules": ["engine-a"], "post_rules": []}},
                "redactor": {"v1": {"prompt_rules": ["redactor-v1"], "post_rules": [], "snippet": "s"}},
            }
            redaction_bench.persist_review(out, review, isolated=True)
            path = out / "ocr" / "a" / "v1" / "corrections.json"
            self.assertTrue(path.is_file())
            self.assertFalse((out / "core" / "corrections.json").exists())
            active = redaction_bench.active_corrections(out, "a", "v1", isolated=True)
            self.assertIn("shared-a-v1", active["prompt_rules"])
            self.assertIn("engine-a", active["prompt_rules"])
            self.assertIn("redactor-v1", active["prompt_rules"])
            self.assertIn("strip_special_tokens", active["post_rules"])
            self.assertEqual(redaction_bench.active_corrections(out, "a", "v2", isolated=True), redaction_bench.empty_corrections())
            self.assertEqual(redaction_bench.active_corrections(out, "b", "v1", isolated=True), redaction_bench.empty_corrections())

    def test_isolated_summary_publishes_aggregate_and_per_run_corrections(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            review = {
                "engine": "a",
                "version": "v1",
                "iteration": 5,
                "reviewer": {"kind": "deterministic-fallback", "model": "rule-analyzer"},
                "analysis": "test",
                "differences": [],
                "core": {"prompt_rules": ["core-rule"], "post_rules": []},
                "ocr": {"a": {"prompt_rules": ["engine-rule"], "post_rules": []}},
                "redactor": {"v1": {"prompt_rules": ["redactor-rule"], "post_rules": [], "snippet": "snippet"}},
            }
            redaction_bench.persist_review(out, review, isolated=True)
            version = dict(redaction_bench.REDACTOR_VERSIONS["v1"])
            summary = redaction_bench.write_summary(out, ["a"], [version], 5, isolated=True)
            self.assertEqual(summary["correction_scope"], "isolated")
            self.assertIn("per_run_corrections", summary)
            self.assertEqual(
                summary["per_run_corrections"]["a"]["v1"]["core"]["prompt_rules"], ["core-rule"]
            )
            self.assertTrue((out / "core" / "corrections.json").is_file())
            self.assertTrue((out / "ocr" / "a" / "corrections.json").is_file())
            self.assertTrue((out / "redactor" / "v1" / "corrections.json").is_file())
            self.assertIn("Zakres korekt: isolated", (out / "SUMMARY.md").read_text(encoding="utf-8"))

    def test_subagent_flow_editor_calls_subagent_for_each_task(self):
        calls = []
        original = redaction_bench.call_subagent_text

        def fake(prompt, model, **kwargs):
            calls.append((prompt, model, kwargs))
            return '{"headings": [{"id": 0, "level": 2}]}'

        redaction_bench.call_subagent_text = fake
        try:
            editor = redaction_bench.SubagentFlowEditor(
                model="opencode-go/deepseek-v4.1-flash",
                max_requests=3,
                timeout=10,
            )
            result = editor.headings([{"id": 0, "text": "Chapter One"}])
        finally:
            redaction_bench.call_subagent_text = original
        self.assertEqual(result, {0: 2})
        self.assertEqual(editor.request_count, 1)
        self.assertEqual(editor.total_requests, 1)
        self.assertEqual(len(calls), 1)
        self.assertIn("Do not call tools", calls[0][0])
        self.assertEqual(calls[0][1], "opencode-go/deepseek-v4.1-flash")

    def test_make_flow_validator_uses_subagent_for_v3(self):
        from types import SimpleNamespace

        args = SimpleNamespace(redactor_model=True, max_requests=2, subagent_timeout=5)
        editor = redaction_bench.make_flow_validator(
            redaction_bench.REDACTOR_VERSIONS["v3"], args, "http://127.0.0.1:1/v1", None
        )
        self.assertIsInstance(editor, redaction_bench.SubagentFlowEditor)
        self.assertEqual(editor.max_requests, 2)
        self.assertIsNone(
            redaction_bench.make_flow_validator(
                redaction_bench.REDACTOR_VERSIONS["v3"],
                SimpleNamespace(redactor_model=False, max_requests=2, subagent_timeout=5),
                "http://127.0.0.1:1/v1",
                None,
            )
        )

    def _truncated_reviewer_json(self) -> str:
        # Reproduces the ocria/v3 i4 opencode-go response: valid leading JSON,
        # a provider [truncated] marker and one missing root closing brace.
        return (
            '{"analysis":"Iteration 4 plateaued at 161 errors.",'
            '"differences":[],'
            '"core":{"prompt_rules":["Keep every table cell and old-scan paragraph."],'
            '"post_rules":["strip_special_tokens","dedupe_repeated_lines"]},'
            '"ocr":{"ocria":{"prompt_rules":["Read multi-column pages column by column."],'
            '"post_rules":[]}},'
            '"redactor":{"v3":{"prompt_rules":["Preserve old-scan prose in reading order."],'
            '"post_rules":["dedupe_repeated_lines","drop_standalone_page_number",'
            '"normalize_bullet_markers"],'
            '"snippet":"For old_scans and multi_column pages, copy each table cell value '
            'digit for digit, and omit running headers, EL... [truncated]"}}'
        )

    def test_extract_json_recovers_truncated_reviewer_response(self):
        parsed = redaction_bench._extract_json(self._truncated_reviewer_json())
        self.assertIsInstance(parsed, dict)
        self.assertEqual(
            parsed["core"]["prompt_rules"],
            ["Keep every table cell and old-scan paragraph."],
        )
        self.assertEqual(
            parsed["ocr"]["ocria"]["prompt_rules"],
            ["Read multi-column pages column by column."],
        )
        self.assertEqual(
            parsed["redactor"]["v3"]["post_rules"],
            ["dedupe_repeated_lines", "drop_standalone_page_number", "normalize_bullet_markers"],
        )

    def test_extract_json_closes_mid_string_truncation_and_rejects_non_json(self):
        self.assertEqual(
            redaction_bench._extract_json('{"analysis":"cut off in the middle'),
            {"analysis": "cut off in the middle"},
        )
        self.assertEqual(
            redaction_bench._extract_json('{"analysis":"kept","core":'),
            {"analysis": "kept"},
        )
        self.assertIsNone(redaction_bench._extract_json("not json at all"))

    def test_call_deepseek_review_accepts_recovered_truncated_json_without_retry(self):
        calls = []
        original = redaction_bench.call_subagent_text

        def fake(prompt, model, **kwargs):
            calls.append(prompt)
            return self._truncated_reviewer_json()

        redaction_bench.call_subagent_text = fake
        try:
            parsed = redaction_bench.call_deepseek_review("BASE PROMPT", "deepseek-v4.1-flash")
        finally:
            redaction_bench.call_subagent_text = original
        self.assertEqual(len(calls), 1)
        self.assertIn("ocria", parsed["ocr"])
        self.assertEqual(parsed["redactor"]["v3"]["prompt_rules"], ["Preserve old-scan prose in reading order."])

    def test_call_deepseek_review_retries_malformed_reply_with_compact_prompt(self):
        calls = []
        original = redaction_bench.call_subagent_text
        complete = json.dumps(
            {
                "analysis": "Recovered on retry.",
                "differences": [],
                "core": {"prompt_rules": ["Keep table cells."], "post_rules": []},
                "ocr": {"ocria": {"prompt_rules": ["Read columns in order."], "post_rules": []}},
                "redactor": {
                    "v3": {
                        "prompt_rules": ["Preserve old-scan prose."],
                        "post_rules": [],
                        "snippet": "short reminder",
                    }
                },
            }
        )

        def fake(prompt, model, **kwargs):
            calls.append(prompt)
            if len(calls) == 1:
                return "I cannot return JSON."
            return complete

        redaction_bench.call_subagent_text = fake
        try:
            parsed = redaction_bench.call_deepseek_review("BASE PROMPT", "deepseek-v4.1-flash", retries=1)
        finally:
            redaction_bench.call_subagent_text = original
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], "BASE PROMPT")
        self.assertIn("previous reply was cut off", calls[1])
        self.assertIn("at most 6 core prompt_rules", calls[1])
        self.assertEqual(parsed["core"]["prompt_rules"], ["Keep table cells."])

    def test_call_deepseek_review_reports_attempts_when_retries_exhausted(self):
        calls = []
        original = redaction_bench.call_subagent_text

        def fake(prompt, model, **kwargs):
            calls.append(prompt)
            return "still not json"

        redaction_bench.call_subagent_text = fake
        try:
            with self.assertRaisesRegex(RuntimeError, "after 2 attempt"):
                redaction_bench.call_deepseek_review("BASE PROMPT", "deepseek-v4.1-flash", retries=1)
        finally:
            redaction_bench.call_subagent_text = original
        self.assertEqual(len(calls), 2)

    def test_call_subagent_text_concatenates_text_events_and_ignores_event_noise(self):
        from types import SimpleNamespace

        stdout = "\n".join(
            [
                json.dumps({"type": "step_start", "part": {}}),
                json.dumps({"type": "text", "part": {"text": '{"analysis":'}}),
                "not-json-event-noise",
                json.dumps({"type": "text", "part": {"text": '"ok"}'}}),
                json.dumps({"type": "step_finish", "part": {}}),
            ]
        )
        original_which = redaction_bench.shutil.which
        original_run = redaction_bench.subprocess.run
        redaction_bench.shutil.which = lambda name: "/usr/bin/opencode"
        redaction_bench.subprocess.run = lambda *args, **kwargs: SimpleNamespace(
            returncode=0, stdout=stdout, stderr=""
        )
        try:
            text = redaction_bench.call_subagent_text("prompt", "model")
        finally:
            redaction_bench.shutil.which = original_which
            redaction_bench.subprocess.run = original_run
        self.assertEqual(text, '{"analysis":"ok"}')

    def test_review_prompt_requests_compact_complete_json(self):
        version = redaction_bench.REDACTOR_VERSIONS["v1"]
        rows = self._review_rows()
        prompt = redaction_bench.build_review_prompt("ocria", version, rows, 2, rows["v1"][-1])
        self.assertIn("at most 6 core prompt_rules", prompt)
        self.assertIn("at most 240 characters", prompt)
        self.assertIn("closing quote, bracket and brace", prompt)

    def test_flow_mode_records_independent_iterations_and_isolated_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            corpus, ocr_results = self._fixture(root)
            out = root / "flow-out"
            code = redaction_bench.main(
                [
                    "--ocr-results", str(ocr_results),
                    "--corpus", str(corpus),
                    "--out", str(out),
                    "--engines", "fake",
                    "--versions", "v1,v2,v3",
                    "--iterations", "3",
                    "--mode", "flow",
                    "--review-every",
                    "--review-mode", "deterministic",
                    "--no-redactor-model",
                ]
            )
            self.assertEqual(code, 0)
            for version in ("v1", "v2", "v3"):
                reports = sorted((out / "ocr" / "fake" / version / "iteration-*" / "report.json").glob("*"))
                self.assertEqual(len(list((out / "ocr" / "fake" / version).glob("iteration-*/report.json"))), 3)
                for path in (out / "ocr" / "fake" / version).glob("iteration-*/report.json"):
                    report = json.loads(path.read_text(encoding="utf-8"))
                    self.assertEqual(report["mode"], "flow")
                    self.assertEqual(report["correction_scope"], "isolated")
                self.assertTrue((out / "ocr" / "fake" / version / "corrections.json").is_file())
                self.assertTrue((out / "ocr" / "fake" / version / "review" / "review-i03.json").is_file())
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["correction_scope"], "isolated")

    def test_prompt_overlay_is_scoped(self):
        from skanllm_redactor import rules

        original = rules.SYSTEM_RULES
        with redaction_bench.prompt_overlay("Extra benchmark rule"):
            self.assertIn("Extra benchmark rule", rules.SYSTEM_RULES)
        self.assertEqual(rules.SYSTEM_RULES, original)

    def test_deterministic_review_has_target_structure(self):
        version = redaction_bench.REDACTOR_VERSIONS["v1"]
        rows = {
            "v1": [
                {
                    "mean_cer": 0.2,
                    "mean_wer": 0.3,
                    "errors": 5,
                    "tests": 2,
                    "tests_passed": 0,
                    "errors_by_kind": {"extra_text": 2, "special_token_artefacts": 1},
                }
            ]
        }
        review = redaction_bench.deterministic_review("fake", version, rows, 5)
        self.assertEqual(set(review), {
            "schema", "engine", "version", "iteration", "reviewer", "analysis",
            "differences", "iteration_delta", "core", "ocr", "redactor",
        })
        self.assertIn("strip_special_tokens", review["core"]["post_rules"])
        self.assertIn("fake", review["ocr"])
        self.assertIn("v1", review["redactor"])

    def _review_rows(self) -> dict:
        return {
            "v1": [
                {
                    "iteration": 1,
                    "mean_cer": None,
                    "mean_wer": None,
                    "errors": 175,
                    "tests": 487,
                    "tests_passed": 326,
                    "errors_by_kind": {
                        "duplicate_block": 14,
                        "test_table_cell_fail": 18,
                        "test_present_fail": 120,
                        "test_absent_fail": 6,
                    },
                    "samples": [
                        {
                            "dataset": "olmocr_bench",
                            "doc": "doc-one",
                            "kind": "test_present_fail",
                            "gt": "Keep this sentence.",
                            "ocr": "",
                        }
                    ],
                }
            ]
        }

    def test_review_prompts_request_concrete_rules_without_placeholder_examples(self):
        version = redaction_bench.REDACTOR_VERSIONS["v1"]
        rows = self._review_rows()
        latest = rows["v1"][-1]
        for prompt in (
            redaction_bench.build_review_prompt("ocria", version, rows, 2, latest),
            redaction_bench.build_local_review_prompt("ocria", version, rows, 2, latest),
        ):
            self.assertIn("ocria", prompt)
            self.assertIn("v1", prompt)
            self.assertIn("duplicate_block", prompt)
            self.assertIn("strip_special_tokens", prompt)
            self.assertIn("concrete correction-rule sentence", prompt)
            for placeholder in (
                "shared rule",
                "engine-specific rule",
                "small individual rule",
                "allowed_rule_name",
                "short snippet",
                "short diagnosis",
                "v1/v2",
            ):
                self.assertNotIn(placeholder, prompt.casefold())

    def test_clean_rules_filters_placeholders_and_schema_tokens(self):
        rules = redaction_bench.clean_rules(
            [
                "shared rule",
                "  Short Snippet ",
                "string",
                "<concrete rule>",
                "Preserve table cells in reading order.",
                "Preserve   table cells in reading order.",
            ]
        )
        self.assertEqual(rules, ["Preserve table cells in reading order."])

    def test_local_review_response_format_requires_prompt_rules_and_allowed_post_rules(self):
        fmt = redaction_bench.local_review_response_format("ocria", "v1")
        schema = fmt["json_schema"]["schema"]
        core = schema["properties"]["core"]
        self.assertEqual(core["properties"]["prompt_rules"]["minItems"], 1)
        self.assertEqual(
            core["properties"]["post_rules"]["items"]["enum"],
            sorted(redaction_bench.POST_RULES),
        )
        self.assertIn("differences", schema["properties"])
        self.assertIn("v1", schema["properties"]["redactor"]["properties"])
        redactor = schema["properties"]["redactor"]["properties"]["v1"]
        self.assertIn("snippet", redactor["required"])

    def test_call_local_improver_accepts_partial_layer_json_and_requests_review_schema(self):
        from types import SimpleNamespace
        import skanllm_core.editors as editors

        captured = {}

        class FakeFlowEditor:
            model = "fake-local-model"

            def __init__(self, url, reference, label, spec=None):
                captured["init"] = (url, reference, label)

            def _generation(self, max_tokens):
                captured["max_tokens"] = max_tokens
                return {"max_tokens": max_tokens}

            def _request(self, payload):
                captured["payload"] = payload
                return {"core": {"prompt_rules": ["Keep table cells."], "post_rules": []}}

        original = editors.FlowEditor
        editors.FlowEditor = FakeFlowEditor
        try:
            spec = SimpleNamespace(reference="ref", label="Local model")
            result = redaction_bench.call_local_improver(
                "prompt", "http://127.0.0.1:1/v1", spec, engine="ocria", version="v1"
            )
        finally:
            editors.FlowEditor = original
        self.assertEqual(result["core"]["prompt_rules"], ["Keep table cells."])
        self.assertEqual(captured["max_tokens"], 1024)
        self.assertEqual(
            captured["payload"]["response_format"]["json_schema"]["name"], "redaction_review"
        )
        self.assertFalse(captured["payload"]["chat_template_kwargs"]["enable_thinking"])

    def test_call_local_improver_repairs_nested_enveloped_and_stringified_layers(self):
        from types import SimpleNamespace
        import skanllm_core.editors as editors

        class FakeFlowEditor:
            model = "fake-local-model"

            def __init__(self, url, reference, label, spec=None):
                pass

            def _generation(self, max_tokens):
                return {"max_tokens": max_tokens}

            def _request(self, payload):
                return {
                    "review": {
                        "analysis": "Nested rules need repair.",
                        "core": {
                            "prompt_rules": ["Keep table cells in reading order."],
                            "post_rules": [],
                        },
                        "ocr": {
                            "chrome-lens": json.dumps(
                                {"prompt_rules": ["Preserve columns."], "post_rules": []}
                            )
                        },
                        "redactor": {
                            "v2": {
                                "prompt_rules": ["Do not drop short cell text."],
                                "post_rules": [],
                                "snippet": "Preserve tables.",
                            }
                        },
                    }
                }

        original = editors.FlowEditor
        editors.FlowEditor = FakeFlowEditor
        try:
            result = redaction_bench.call_local_improver(
                "prompt",
                "http://127.0.0.1:1/v1",
                SimpleNamespace(reference="ref", label="Local model"),
                engine="chrome-lens",
                version="v2",
            )
        finally:
            editors.FlowEditor = original
        self.assertEqual(result["analysis"], "Nested rules need repair.")
        self.assertEqual(result["core"]["prompt_rules"], ["Keep table cells in reading order."])
        self.assertEqual(result["ocr"]["chrome-lens"]["prompt_rules"], ["Preserve columns."])
        self.assertEqual(result["redactor"]["v2"]["snippet"], "Preserve tables.")

    def test_call_local_improver_wraps_partial_layer_fragments(self):
        from types import SimpleNamespace
        import skanllm_core.editors as editors

        class FakeFlowEditor:
            model = "fake-local-model"

            def __init__(self, url, reference, label, spec=None):
                pass

            def _generation(self, max_tokens):
                return {"max_tokens": max_tokens}

            def _request(self, payload):
                return {
                    "prompt_rules": ["Never duplicate repeated blocks."],
                    "post_rules": ["dedupe_repeated_lines"],
                }

        original = editors.FlowEditor
        editors.FlowEditor = FakeFlowEditor
        try:
            core_result = redaction_bench.call_local_improver(
                "prompt",
                "http://127.0.0.1:1/v1",
                SimpleNamespace(reference="ref", label="Local model"),
                engine="chrome-lens",
                version="v2",
            )
            FakeFlowEditor._request = lambda self, payload: {
                "snippet": "Preserve table rows.",
                "prompt_rules": ["Preserve table rows."],
                "post_rules": [],
            }
            redactor_result = redaction_bench.call_local_improver(
                "prompt",
                "http://127.0.0.1:1/v1",
                SimpleNamespace(reference="ref", label="Local model"),
                engine="chrome-lens",
                version="v2",
            )
        finally:
            editors.FlowEditor = original
        self.assertEqual(core_result["core"]["prompt_rules"], ["Never duplicate repeated blocks."])
        self.assertEqual(core_result["core"]["post_rules"], ["dedupe_repeated_lines"])
        self.assertEqual(redactor_result["redactor"]["v2"]["snippet"], "Preserve table rows.")

    def test_call_local_improver_rejects_unusable_json_objects(self):
        from types import SimpleNamespace
        import skanllm_core.editors as editors

        class FakeFlowEditor:
            model = "fake-local-model"

            def __init__(self, url, reference, label, spec=None):
                pass

            def _generation(self, max_tokens):
                return {"max_tokens": max_tokens}

            def _request(self, payload):
                return {"compared_to": "v1", "errors_delta": 2}

        original = editors.FlowEditor
        editors.FlowEditor = FakeFlowEditor
        try:
            with self.assertRaisesRegex(RuntimeError, "no review layer objects"):
                redaction_bench.call_local_improver(
                    "prompt",
                    "http://127.0.0.1:1/v1",
                    SimpleNamespace(reference="ref", label="Local model"),
                    engine="chrome-lens",
                    version="v2",
                )
        finally:
            editors.FlowEditor = original

    def test_obtain_local_review_accepts_enveloped_partial_json_without_fallback(self):
        version = redaction_bench.REDACTOR_VERSIONS["v2"]
        rows = self._review_rows()
        rows["v2"] = rows["v1"]
        calls = []
        original = redaction_bench.call_local_improver

        def fake(prompt, url, spec, **kwargs):
            calls.append(prompt)
            return {
                "response": {
                    "analysis": "Only the shared layer is present.",
                    "core": {
                        "prompt_rules": ["Keep every table cell in reading order."],
                        "post_rules": [],
                    },
                }
            }

        redaction_bench.call_local_improver = fake
        try:
            prompt = redaction_bench.build_local_review_prompt(
                "chrome-lens", version, rows, 2, rows["v2"][-1]
            )
            review = redaction_bench.obtain_local_review(
                prompt=prompt,
                url="http://127.0.0.1:1/v1",
                spec=None,
                engine="chrome-lens",
                version=version,
                engine_reports=rows,
                iteration=2,
            )
        finally:
            redaction_bench.call_local_improver = original
        self.assertEqual(len(calls), 1)
        self.assertEqual(review["reviewer"]["kind"], "local-improver")
        self.assertNotIn("review_recovery", review)
        self.assertEqual(review["analysis"], "Only the shared layer is present.")
        self.assertEqual(review["core"]["prompt_rules"], ["Keep every table cell in reading order."])

    def test_obtain_local_review_retries_placeholder_answer_with_concrete_seed(self):
        version = redaction_bench.REDACTOR_VERSIONS["v1"]
        rows = self._review_rows()
        calls = []
        original = redaction_bench.call_local_improver

        def fake(prompt, url, spec, **kwargs):
            calls.append(prompt)
            if len(calls) == 1:
                return {
                    "analysis": "short diagnosis",
                    "core": {"prompt_rules": ["shared rule"], "post_rules": ["allowed_rule_name"]},
                    "ocr": {"ocria": {"prompt_rules": ["engine-specific rule"], "post_rules": []}},
                    "redactor": {
                        "v1": {
                            "prompt_rules": ["small individual rule"],
                            "post_rules": [],
                            "snippet": "short snippet",
                        }
                    },
                }
            return {
                "analysis": "Tables lose cell text and repeated lines appear.",
                "core": {
                    "prompt_rules": ["Preserve every table cell in reading order."],
                    "post_rules": ["dedupe_repeated_lines"],
                },
                "ocr": {"ocria": {"prompt_rules": ["Keep table rows intact."], "post_rules": []}},
                "redactor": {
                    "v1": {
                        "prompt_rules": ["Do not drop short cell strings."],
                        "post_rules": [],
                        "snippet": "Preserve table rows.",
                    }
                },
            }

        redaction_bench.call_local_improver = fake
        try:
            prompt = redaction_bench.build_local_review_prompt(
                "ocria", version, rows, 2, rows["v1"][-1]
            )
            review = redaction_bench.obtain_local_review(
                prompt=prompt,
                url="http://127.0.0.1:1/v1",
                spec=None,
                engine="ocria",
                version=version,
                engine_reports=rows,
                iteration=2,
            )
        finally:
            redaction_bench.call_local_improver = original
        self.assertEqual(len(calls), 2)
        self.assertIn("Use or refine these concrete candidate rules", calls[1])
        self.assertEqual(review["reviewer"]["kind"], "local-improver")
        self.assertNotIn("review_recovery", review)
        self.assertEqual(review["core"]["prompt_rules"], ["Preserve every table cell in reading order."])
        self.assertEqual(review["ocr"]["ocria"]["prompt_rules"], ["Keep table rows intact."])
        self.assertEqual(review["redactor"]["v1"]["snippet"], "Preserve table rows.")

    def test_obtain_local_review_keeps_valid_partial_local_answer_without_retry(self):
        version = redaction_bench.REDACTOR_VERSIONS["v1"]
        rows = self._review_rows()
        calls = []
        original = redaction_bench.call_local_improver

        def fake(prompt, url, spec, **kwargs):
            calls.append(prompt)
            return {
                "analysis": "Repeated blocks dominate.",
                "core": {
                    "prompt_rules": ["Never repeat a line that appears once."],
                    "post_rules": [],
                },
                "ocr": {"ocria": {"prompt_rules": ["engine-specific rule"], "post_rules": []}},
                "redactor": {"v1": {"prompt_rules": [], "post_rules": [], "snippet": "short snippet"}},
            }

        redaction_bench.call_local_improver = fake
        try:
            prompt = redaction_bench.build_local_review_prompt(
                "ocria", version, rows, 2, rows["v1"][-1]
            )
            review = redaction_bench.obtain_local_review(
                prompt=prompt,
                url="http://127.0.0.1:1/v1",
                spec=None,
                engine="ocria",
                version=version,
                engine_reports=rows,
                iteration=2,
            )
        finally:
            redaction_bench.call_local_improver = original
        self.assertEqual(len(calls), 1)
        self.assertNotIn("review_recovery", review)
        self.assertEqual(review["core"]["prompt_rules"], ["Never repeat a line that appears once."])
        self.assertEqual(review["ocr"]["ocria"]["prompt_rules"], [])
        self.assertEqual(review["redactor"]["v1"]["snippet"], "")

    def test_obtain_local_review_recovers_with_grounded_rules_when_model_stays_placeholder(self):
        version = redaction_bench.REDACTOR_VERSIONS["v1"]
        rows = self._review_rows()
        calls = []
        original = redaction_bench.call_local_improver

        def fake(prompt, url, spec, **kwargs):
            calls.append(prompt)
            return {
                "analysis": "Table cells disappear.",
                "core": {"prompt_rules": ["shared rule"], "post_rules": ["allowed_rule_name"]},
                "ocr": {"ocria": {"prompt_rules": ["engine-specific rule"], "post_rules": []}},
                "redactor": {
                    "v1": {
                        "prompt_rules": ["small individual rule"],
                        "post_rules": [],
                        "snippet": "short snippet",
                    }
                },
            }

        redaction_bench.call_local_improver = fake
        try:
            prompt = redaction_bench.build_local_review_prompt(
                "ocria", version, rows, 2, rows["v1"][-1]
            )
            review = redaction_bench.obtain_local_review(
                prompt=prompt,
                url="http://127.0.0.1:1/v1",
                spec=None,
                engine="ocria",
                version=version,
                engine_reports=rows,
                iteration=2,
            )
        finally:
            redaction_bench.call_local_improver = original
        self.assertEqual(len(calls), 2)
        self.assertEqual(review["reviewer"]["kind"], "local-improver")
        self.assertEqual(review["review_recovery"], "deterministic-rule-seed")
        self.assertEqual(review["analysis"], "Table cells disappear.")
        self.assertTrue(review["core"]["prompt_rules"])
        self.assertTrue(review["redactor"]["v1"]["prompt_rules"])
        self.assertIn("dedupe_repeated_lines", review["core"]["post_rules"])

    def _nanbeige_malformed_review(self) -> str:
        # Reproduces the loop5 pleias/v2 i4 Nanbeige reply: a missing closing
        # brace before "redactor" nests redactor inside ocr and ends with only
        # two closing braces plus the model end token.
        return (
            '{"analysis":"Ordering and table-cell errors dominate.",'
            '"differences":[],'
            '"core":{"prompt_rules":["Preserve table cells in reading order."],'
            '"post_rules":["dedupe_repeated_lines"]},'
            '"ocr":{"pleias":{"prompt_rules":["Re-run missing text detection."],'
            '"post_rules":[]},'
            '"redactor":{"v2":{"prompt_rules":["Enforce before/after order."],'
            '"post_rules":["drop_standalone_page_number"],'
            '"snippet":"Collapse duplicates and enforce ordering."}}'
            '<|im_end|>'
        )

    def test_extract_json_repairs_nanbeige_missing_section_brace(self):
        parsed = redaction_bench._extract_json(self._nanbeige_malformed_review())
        self.assertIsInstance(parsed, dict)
        self.assertEqual(parsed["core"]["prompt_rules"], ["Preserve table cells in reading order."])
        self.assertEqual(parsed["ocr"]["pleias"]["prompt_rules"], ["Re-run missing text detection."])
        self.assertEqual(parsed["redactor"]["v2"]["prompt_rules"], ["Enforce before/after order."])
        self.assertEqual(parsed["redactor"]["v2"]["post_rules"], ["drop_standalone_page_number"])

    def test_coerce_review_recovers_redactor_nested_inside_ocr_after_repair(self):
        nested = {
            "analysis": "Nested by missing brace.",
            "core": {"prompt_rules": ["Keep table cells."], "post_rules": []},
            "ocr": {
                "pleias": {"prompt_rules": ["Re-run missing text."], "post_rules": []},
                "redactor": {
                    "v2": {
                        "prompt_rules": ["Enforce ordering."],
                        "post_rules": [],
                        "snippet": "Preserve order.",
                    }
                },
            },
        }
        review = redaction_bench._coerce_review_json(nested, "pleias", "v2")
        self.assertEqual(review["ocr"]["pleias"]["prompt_rules"], ["Re-run missing text."])
        self.assertEqual(review["redactor"]["v2"]["prompt_rules"], ["Enforce ordering."])
        self.assertEqual(review["redactor"]["v2"]["snippet"], "Preserve order.")

    def test_call_local_improver_recovers_malformed_nanbeige_response_without_retry(self):
        from unittest.mock import patch
        from skanllm_core.editors.models import editor_model

        calls = []

        def fake_chat(endpoint, payload, **kwargs):
            calls.append(payload)
            return self._nanbeige_malformed_review()

        spec = editor_model("nanbeige-4.3-3b")
        with patch("skanllm_core.editors.client.chat_content", fake_chat):
            result = redaction_bench.call_local_improver(
                "prompt",
                "http://127.0.0.1:1/v1",
                spec,
                engine="pleias",
                version="v2",
            )
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["core"]["prompt_rules"], ["Preserve table cells in reading order."])
        self.assertEqual(result["ocr"]["pleias"]["prompt_rules"], ["Re-run missing text detection."])
        self.assertEqual(result["redactor"]["v2"]["prompt_rules"], ["Enforce before/after order."])
        self.assertEqual(result["redactor"]["v2"]["snippet"], "Collapse duplicates and enforce ordering.")

    def test_obtain_local_review_retries_malformed_json_with_complete_json_instructions(self):
        version = redaction_bench.REDACTOR_VERSIONS["v2"]
        rows = self._review_rows()
        rows["v2"] = rows["v1"]
        calls = []
        original = redaction_bench.call_local_improver

        def fake(prompt, url, spec, **kwargs):
            calls.append(prompt)
            if len(calls) == 1:
                raise RuntimeError("Nanbeige 4.3 3B Q4_K_M zwrócił nieprawidłowy JSON.")
            return {
                "analysis": "Recovered on retry.",
                "core": {"prompt_rules": ["Keep table cells in reading order."], "post_rules": []},
                "ocr": {"chrome-lens": {"prompt_rules": ["Preserve columns."], "post_rules": []}},
                "redactor": {
                    "v2": {
                        "prompt_rules": ["Do not drop short cell text."],
                        "post_rules": [],
                        "snippet": "Preserve tables.",
                    }
                },
            }

        redaction_bench.call_local_improver = fake
        try:
            prompt = redaction_bench.build_local_review_prompt(
                "chrome-lens", version, rows, 2, rows["v2"][-1]
            )
            review = redaction_bench.obtain_local_review(
                prompt=prompt,
                url="http://127.0.0.1:1/v1",
                spec=None,
                engine="chrome-lens",
                version=version,
                engine_reports=rows,
                iteration=2,
            )
        finally:
            redaction_bench.call_local_improver = original
        self.assertEqual(len(calls), 2)
        self.assertIn("previous reply was cut off", calls[1])
        self.assertIn("Use or refine these concrete candidate rules", calls[1])
        self.assertNotIn("only empty or placeholder rules", calls[1])
        self.assertEqual(review["reviewer"]["kind"], "local-improver")
        self.assertNotIn("review_recovery", review)
        self.assertEqual(review["redactor"]["v2"]["snippet"], "Preserve tables.")

    def _harmful_fixture(self, root: Path) -> tuple[Path, Path]:
        corpus = root / "corpus"
        doc_dir = corpus / "olmocr_bench" / "doc-harmful"
        doc_dir.mkdir(parents=True)
        (doc_dir / "meta.json").write_text(
            json.dumps(
                {
                    "dataset": "olmocr_bench",
                    "doc": "doc-harmful",
                    "source_path": "doc-harmful.png",
                    "chunk": "chunk-02-olmocr_bench",
                }
            ),
            encoding="utf-8",
        )
        (doc_dir / "gold.json").write_text(
            json.dumps(
                {
                    "source": "olmOCR-Bench",
                    "tests": [
                        {
                            "id": "t1",
                            "type": "present",
                            "text": "Hello world .",
                            "max_diffs": 0,
                            "case_sensitive": False,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        ocr_results = root / "ocr"
        result_dir = ocr_results / "fake" / "olmocr_bench" / "doc-harmful"
        result_dir.mkdir(parents=True)
        (result_dir / "ocr.md").write_text("Hello world .\n", encoding="utf-8")
        (result_dir / "run.json").write_text(json.dumps({"engine": "fake", "elapsed_s": 0.1}), encoding="utf-8")
        return corpus, ocr_results

    def test_harmful_post_rule_is_rejected_and_final_metrics_retained(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            corpus, ocr_results = self._harmful_fixture(root)
            out = root / "out"
            original = redaction_bench.deterministic_review

            def harmful_review(engine, version, engine_reports, iteration):
                review = original(engine, version, engine_reports, iteration)
                review["core"]["post_rules"] = ["collapse_spaced_punctuation"]
                return review

            redaction_bench.deterministic_review = harmful_review
            try:
                code = redaction_bench.main(
                    [
                        "--ocr-results", str(ocr_results),
                        "--corpus", str(corpus),
                        "--out", str(out),
                        "--engines", "fake",
                        "--versions", "v1",
                        "--iterations", "3",
                        "--mode", "improvement",
                        "--review-every",
                        "--review-mode", "deterministic",
                        "--no-redactor-model",
                    ]
                )
            finally:
                redaction_bench.deterministic_review = original
            self.assertEqual(code, 0)
            for path in (out / "ocr" / "fake" / "v1").glob("iteration-*/report.json"):
                report = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(report["tests_passed"], 1)
                self.assertEqual(report["errors"], 0)
            store = json.loads((out / "ocr" / "fake" / "v1" / "corrections.json").read_text(encoding="utf-8"))
            self.assertNotIn("collapse_spaced_punctuation", store["core"]["post_rules"])
            review = json.loads((out / "ocr" / "fake" / "v1" / "review" / "improve-i01.json").read_text(encoding="utf-8"))
            self.assertFalse(review["correction_acceptance"]["accepted"])
            self.assertEqual(review["correction_acceptance"]["reason"], "metric_degradation")

    def test_rollback_restores_best_correction_set_and_summary_keeps_best(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            corpus, ocr_results = self._harmful_fixture(root)
            out = root / "out"
            original_review = redaction_bench.deterministic_review
            original_eval = redaction_bench.evaluate_post_rules_on_cache
            eval_calls = {"count": 0}

            def harmful_review(engine, version, engine_reports, iteration):
                review = original_review(engine, version, engine_reports, iteration)
                review["core"]["post_rules"] = ["collapse_spaced_punctuation"]
                return review

            def flaky_eval(**kwargs):
                eval_calls["count"] += 1
                if eval_calls["count"] == 1:
                    return None
                return original_eval(**kwargs)

            redaction_bench.deterministic_review = harmful_review
            redaction_bench.evaluate_post_rules_on_cache = flaky_eval
            try:
                code = redaction_bench.main(
                    [
                        "--ocr-results", str(ocr_results),
                        "--corpus", str(corpus),
                        "--out", str(out),
                        "--engines", "fake",
                        "--versions", "v1",
                        "--iterations", "3",
                        "--mode", "improvement",
                        "--review-every",
                        "--review-mode", "deterministic",
                        "--no-redactor-model",
                    ]
                )
            finally:
                redaction_bench.deterministic_review = original_review
                redaction_bench.evaluate_post_rules_on_cache = original_eval
            self.assertEqual(code, 0)
            second = json.loads((out / "ocr" / "fake" / "v1" / "iteration-02" / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(second["tests_passed"], 0)
            self.assertIn("correction_rollback", second)
            third = json.loads((out / "ocr" / "fake" / "v1" / "iteration-03" / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(third["tests_passed"], 1)
            self.assertEqual(third["errors"], 0)
            store = json.loads((out / "ocr" / "fake" / "v1" / "corrections.json").read_text(encoding="utf-8"))
            self.assertNotIn("collapse_spaced_punctuation", store["core"]["post_rules"])
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            matrix = summary["matrix"][0]
            self.assertEqual(matrix["tests_passed"], 1)
            self.assertEqual(matrix["errors"], 0)
            self.assertEqual(matrix["best_iteration"], 1)

    def test_end_to_end_deterministic_benchmark_writes_three_layers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            corpus, ocr_results = self._fixture(root)
            out = root / "out"
            code = redaction_bench.main(
                [
                    "--ocr-results", str(ocr_results),
                    "--corpus", str(corpus),
                    "--out", str(out),
                    "--engines", "fake",
                    "--versions", "v1,v2,v3",
                    "--iterations", "5",
                    "--review-every",
                    "--review-mode", "deterministic",
                    "--no-redactor-model",
                ]
            )
            self.assertEqual(code, 0)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertIn("core", summary)
            self.assertIn("ocr_specific", summary)
            self.assertIn("redactor_specific", summary)
            self.assertEqual(len(summary["matrix"]), 3)
            self.assertTrue((out / "core" / "corrections.json").is_file())
            self.assertTrue((out / "ocr" / "fake" / "corrections.json").is_file())
            for version in ("v1", "v2", "v3"):
                self.assertTrue((out / "redactor" / version / "corrections.json").is_file())
                self.assertEqual(len(list((out / "ocr" / "fake" / version).glob("iteration-*/report.json"))), 5)
                self.assertTrue((out / "ocr" / "fake" / version / "review" / "review-i05.json").is_file())
            markdown = (out / "SUMMARY.md").read_text(encoding="utf-8")
            for heading in ("## Core", "## OCR-engine-specific", "## Redactor-specific"):
                self.assertIn(heading, markdown)

    def test_flow_workers_run_documents_concurrently_with_per_doc_validators(self):
        import threading
        import time

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            corpus, ocr_results = self._doc_fixture(root, ["doc-a", "doc-b", "doc-c"])
            doc_dirs = redaction_bench.discover_docs(corpus, [], [], [])
            out = root / "iteration"
            created = []
            active = {"now": 0, "max": 0}
            lock = threading.Lock()
            another_started = threading.Event()

            class FakeValidator:
                def __init__(self):
                    self.total_requests = 0
                    self.request_count = 0

            def factory():
                validator = FakeValidator()
                with lock:
                    created.append(validator)
                return validator

            original_redact = redaction_bench.redact_document

            def fake_redact_document(doc_dir, result_dir, *, validator=None, post_rules=None):
                with lock:
                    active["now"] += 1
                    active["max"] = max(active["max"], active["now"])
                try:
                    if doc_dir.name == "doc-a":
                        another_started.wait(timeout=1.5)
                    else:
                        another_started.set()
                    time.sleep(0.01)
                    if validator is not None:
                        validator.total_requests += 1
                    return (
                        f"# {doc_dir.name}\n\nHello world.\n",
                        None,
                        {
                            "repeated_removed": 0,
                            "blocks_merged": 0,
                            "pages_reordered": 0,
                            "headings": 0,
                            "dialogue_unlisted": 0,
                            "demoted": 0,
                            "model_requests": 1,
                            "llm_skipped": False,
                        },
                    )
                finally:
                    with lock:
                        active["now"] -= 1

            redaction_bench.redact_document = fake_redact_document
            try:
                report = redaction_bench.run_iteration(
                    engine="fake",
                    version=dict(redaction_bench.REDACTOR_VERSIONS["v1"]),
                    iteration=1,
                    doc_dirs=doc_dirs,
                    ocr_results=ocr_results,
                    iteration_dir=out,
                    corrections={"prompt_rules": ["Keep table cells."], "post_rules": []},
                    validator_factory=factory,
                    flow_workers=3,
                    keep_pages=True,
                    mode="flow",
                    correction_scope="isolated",
                )
            finally:
                redaction_bench.redact_document = original_redact

            self.assertEqual(len(created), 3)
            self.assertEqual(len({id(item) for item in created}), 3)
            self.assertTrue(all(item.total_requests == 1 for item in created))
            self.assertGreaterEqual(active["max"], 2)
            self.assertEqual(report["model_requests"], 3)
            self.assertEqual(report["flow_workers"], 3)
            self.assertEqual([row["doc"] for row in report["documents"]], ["doc-a", "doc-b", "doc-c"])
            self.assertTrue(report["validator_used"])
            self.assertTrue(report["prompt_rules_effective"])
            for doc in ("doc-a", "doc-b", "doc-c"):
                page = out / "pages" / "omnidocbench" / doc / "ocr.md"
                self.assertTrue(page.is_file())
                self.assertIn(doc, page.read_text(encoding="utf-8"))

    def test_flow_workers_cli_without_redactor_model_processes_all_docs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            corpus, ocr_results = self._doc_fixture(root, ["doc-a", "doc-b", "doc-c"])
            out = root / "out"
            code = redaction_bench.main(
                [
                    "--ocr-results", str(ocr_results),
                    "--corpus", str(corpus),
                    "--out", str(out),
                    "--engines", "fake",
                    "--versions", "v1",
                    "--iterations", "1",
                    "--mode", "flow",
                    "--flow-workers", "3",
                    "--review-mode", "deterministic",
                    "--no-redactor-model",
                    "--no-review",
                ]
            )
            self.assertEqual(code, 0)
            report = json.loads(
                (out / "ocr" / "fake" / "v1" / "iteration-01" / "report.json").read_text(encoding="utf-8")
            )
            self.assertEqual(report["docs"], 3)
            self.assertEqual(report["flow_workers"], 3)
            self.assertFalse(report["validator_used"])
            self.assertFalse(report["prompt_rules_effective"])
            self.assertEqual(report["mode"], "flow")

    def test_call_subagent_text_converts_timeouts_and_subprocess_errors(self):
        import subprocess

        with tempfile.TemporaryDirectory() as directory:
            original_which = redaction_bench.shutil.which
            original_run = redaction_bench.subprocess.run
            captured = {}

            def timeout_run(command, **kwargs):
                captured.update(kwargs)
                raise subprocess.TimeoutExpired(command, kwargs.get("timeout"), output=b"part", stderr=b"slow")

            redaction_bench.shutil.which = lambda name: "/usr/bin/opencode"
            redaction_bench.subprocess.run = timeout_run
            try:
                with self.assertRaisesRegex(RuntimeError, "timed out"):
                    redaction_bench.call_subagent_text("prompt", "model", timeout=0.25, cwd=directory)
            finally:
                redaction_bench.shutil.which = original_which
                redaction_bench.subprocess.run = original_run
            self.assertEqual(captured["timeout"], 0.25)

            def oserror_run(command, **kwargs):
                raise OSError("spawn failed")

            redaction_bench.shutil.which = lambda name: "/usr/bin/opencode"
            redaction_bench.subprocess.run = oserror_run
            try:
                with self.assertRaisesRegex(RuntimeError, "subagent process failed"):
                    redaction_bench.call_subagent_text("prompt", "model", timeout=1, cwd=directory)
            finally:
                redaction_bench.shutil.which = original_which
                redaction_bench.subprocess.run = original_run

    def test_subagent_flow_editor_falls_back_on_timeout_and_subprocess_errors(self):
        import subprocess

        original = redaction_bench.call_subagent_text
        cases = [
            (RuntimeError("subagent timed out after 1s"), "timed out"),
            (subprocess.TimeoutExpired("opencode", 1), "TimeoutExpired"),
            (ValueError("bad subprocess state"), "bad subprocess state"),
        ]
        try:
            for error, pattern in cases:
                def fake(prompt, model, **kwargs):
                    raise error

                redaction_bench.call_subagent_text = fake
                editor = redaction_bench.SubagentFlowEditor(model="opencode-go/deepseek-v4.1-flash", timeout=1)
                result = editor.headings([{"id": 0, "text": "Chapter One"}])
                self.assertIsNone(result)
                self.assertEqual(editor.total_requests, 1)
                self.assertIn(pattern, editor.last_error or "")
        finally:
            redaction_bench.call_subagent_text = original

    def test_new_post_rules_are_registered_and_transform_conservatively(self):
        new_rules = (
            "normalize_typographic_dashes_quotes",
            "strip_invisible_control_chars",
            "collapse_repeated_spaces_inside_lines",
            "join_hyphenated_linebreaks",
        )
        for name in new_rules:
            self.assertIn(name, redaction_bench.POST_RULES)
        self.assertEqual(
            redaction_bench.apply_post_rules(
                "“Hello” — ‘world’ – test", ["normalize_typographic_dashes_quotes"]
            ),
            "\"Hello\" - 'world' - test",
        )
        self.assertEqual(
            redaction_bench.apply_post_rules(
                "A\u200bB\u00adC\ufeffD\x00E\x07\nKept\tTab", ["strip_invisible_control_chars"]
            ),
            "ABCDE\nKept\tTab",
        )
        self.assertEqual(
            redaction_bench.apply_post_rules(
                "    Indented   with\t\tmultiple spaces\nNext    line\n",
                ["collapse_repeated_spaces_inside_lines"],
            ),
            "    Indented with multiple spaces\nNext line\n",
        )
        self.assertEqual(
            redaction_bench.apply_post_rules(
                "This is a hyph-\nenated word.\nMixed-\nUPPER stays.\nCo-\nOperative stays.\ninter-  \n  nal\n",
                ["join_hyphenated_linebreaks"],
            ),
            "This is a hyphenated word.\nMixed-\nUPPER stays.\nCo-\nOperative stays.\ninternal\n",
        )

    def test_new_post_rule_is_metric_gated_by_acceptance_logic(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            version = dict(redaction_bench.REDACTOR_VERSIONS["v1"])
            rows = {
                "v1": [
                    {
                        "iteration": 1,
                        "mean_cer": 0.1,
                        "mean_wer": 0.1,
                        "errors": 0,
                        "tests": 2,
                        "tests_passed": 2,
                        "errors_by_kind": {},
                    }
                ]
            }
            review = redaction_bench.deterministic_review("fake", version, rows, 1)
            review["core"]["post_rules"] = ["collapse_repeated_spaces_inside_lines"]
            baseline = {"errors": 0, "tests": 2, "tests_passed": 2, "mean_cer": 0.1, "mean_wer": 0.1}
            degraded = {"errors": 2, "tests": 2, "tests_passed": 0, "mean_cer": 0.5, "mean_wer": 0.5}
            calls = []

            def evaluator(post_rules):
                calls.append(list(post_rules))
                if "collapse_repeated_spaces_inside_lines" in post_rules:
                    return degraded
                return baseline

            final = redaction_bench.finalize_review(
                out=out,
                review=review,
                engine="fake",
                version=version,
                isolated=True,
                prefix="improve",
                execution_mode="improvement",
                baseline_report=baseline,
                evaluator=evaluator,
            )
            acceptance = final["correction_acceptance"]
            self.assertTrue(calls)
            self.assertIn("collapse_repeated_spaces_inside_lines", acceptance.get("rejected_post_rules", []))
            self.assertNotIn("collapse_repeated_spaces_inside_lines", acceptance.get("accepted_post_rules", []))
            store = redaction_bench.load_correction_store(
                redaction_bench.isolated_corrections_path(out, "fake", "v1"), "fake", "v1"
            )
            self.assertNotIn("collapse_repeated_spaces_inside_lines", store["core"]["post_rules"])

    def test_select_prompt_eval_docs_is_deterministic_and_evenly_spread(self):
        docs = [Path(f"doc-{index}") for index in range(10)]
        self.assertEqual(redaction_bench.select_prompt_eval_docs(docs, 0), [])
        self.assertEqual(redaction_bench.select_prompt_eval_docs(docs, 1), [Path("doc-5")])
        self.assertEqual(
            redaction_bench.select_prompt_eval_docs(docs, 3),
            [Path("doc-0"), Path("doc-4"), Path("doc-9")],
        )
        self.assertEqual(redaction_bench.select_prompt_eval_docs(docs, 20), docs)

    def test_prompt_rule_is_metric_gated_on_real_probe(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            version = dict(redaction_bench.REDACTOR_VERSIONS["v1"])
            store = redaction_bench.empty_correction_store("fake", "v1")
            store["core"]["post_rules"] = list(redaction_bench.IMPROVEMENT_SAFE_POST_RULES)
            redaction_bench.save_correction_store(
                redaction_bench.isolated_corrections_path(out, "fake", "v1"),
                store,
            )
            good = {"docs": 5, "tests": 10, "tests_passed": 8, "errors": 2, "mean_cer": None, "mean_wer": None}
            bad = {"docs": 5, "tests": 10, "tests_passed": 7, "errors": 3, "mean_cer": None, "mean_wer": None}
            better = {"docs": 5, "tests": 10, "tests_passed": 9, "errors": 1, "mean_cer": None, "mean_wer": None}
            review = {
                "engine": "fake",
                "version": "v1",
                "iteration": 2,
                "reviewer": {"kind": "deterministic-fallback", "model": "rule-analyzer"},
                "analysis": "test",
                "differences": [],
                "core": {"prompt_rules": ["Reject bad structural merges."], "post_rules": []},
                "ocr": {"fake": {"prompt_rules": [], "post_rules": []}},
                "redactor": {"v1": {"prompt_rules": [], "post_rules": [], "snippet": ""}},
            }
            calls = []

            def prompt_eval(prompt_rules, post_rules):
                calls.append((list(prompt_rules), list(post_rules)))
                return bad if "Reject bad structural merges." in prompt_rules else good

            final = redaction_bench.finalize_review(
                out=out,
                review=review,
                engine="fake",
                version=version,
                isolated=True,
                prefix="improve",
                execution_mode="improvement",
                baseline_report=better,
                prompt_evaluator=prompt_eval,
            )
            self.assertEqual(len(calls), 2)
            self.assertTrue(all(post_rules == list(redaction_bench.IMPROVEMENT_SAFE_POST_RULES) for _, post_rules in calls))
            prompt_decision = final["correction_acceptance"]["prompt_evaluation"]
            self.assertFalse(prompt_decision["accepted"])
            self.assertEqual(prompt_decision["reason"], "metric_degradation")
            stored = redaction_bench.load_correction_store(
                redaction_bench.isolated_corrections_path(out, "fake", "v1"), "fake", "v1"
            )
            self.assertNotIn("Reject bad structural merges.", stored["core"]["prompt_rules"])

            review["iteration"] = 3
            review["core"]["prompt_rules"] = ["Keep headings in reading order."]

            def improving_prompt_eval(prompt_rules, post_rules):
                return better if "Keep headings in reading order." in prompt_rules else good

            final = redaction_bench.finalize_review(
                out=out,
                review=review,
                engine="fake",
                version=version,
                isolated=True,
                prefix="improve",
                execution_mode="improvement",
                baseline_report=better,
                prompt_evaluator=improving_prompt_eval,
            )
            prompt_decision = final["correction_acceptance"]["prompt_evaluation"]
            self.assertTrue(prompt_decision["accepted"])
            self.assertTrue(prompt_decision["improved"])
            stored = redaction_bench.load_correction_store(
                redaction_bench.isolated_corrections_path(out, "fake", "v1"), "fake", "v1"
            )
            self.assertIn("Keep headings in reading order.", stored["core"]["prompt_rules"])
            summary = redaction_bench.write_summary(out, ["fake"], [version], 3, isolated=True)
            prompt_rows = summary["prompt_evaluations"]["fake"]["v1"]
            self.assertEqual(len(prompt_rows), 2)
            self.assertFalse(prompt_rows[0]["accepted"])
            self.assertTrue(prompt_rows[1]["accepted"])
            self.assertTrue(prompt_rows[1]["improved"])
            markdown = (out / "SUMMARY.md").read_text(encoding="utf-8")
            self.assertIn("Prompt rules — realny probe redaktora", markdown)

    def test_prompt_only_ignores_post_rule_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            version = dict(redaction_bench.REDACTOR_VERSIONS["v1"])
            review = {
                "engine": "fake",
                "version": "v1",
                "iteration": 1,
                "reviewer": {"kind": "deterministic-fallback", "model": "rule-analyzer"},
                "analysis": "test",
                "differences": [],
                "core": {
                    "prompt_rules": ["Reject merges between a heading and body text."],
                    "post_rules": ["strip_special_tokens"],
                },
                "ocr": {"fake": {"prompt_rules": [], "post_rules": []}},
                "redactor": {"v1": {"prompt_rules": [], "post_rules": [], "snippet": ""}},
            }
            final = redaction_bench.finalize_review(
                out=out,
                review=review,
                engine="fake",
                version=version,
                isolated=True,
                prefix="improve",
                execution_mode="flow",
                prompt_only=True,
            )
            self.assertEqual(final["core"]["prompt_rules"], ["Reject merges between a heading and body text."])
            self.assertEqual(final["core"]["post_rules"], [])
            stored = redaction_bench.load_correction_store(
                redaction_bench.isolated_corrections_path(out, "fake", "v1"), "fake", "v1"
            )
            self.assertEqual(stored["core"]["prompt_rules"], ["Reject merges between a heading and body text."])
            self.assertEqual(stored["core"]["post_rules"], [])

    def test_improvement_summary_states_prompt_rules_are_inert(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            corpus, ocr_results = self._fixture(root)
            out = root / "out"
            code = redaction_bench.main(
                [
                    "--ocr-results", str(ocr_results),
                    "--corpus", str(corpus),
                    "--out", str(out),
                    "--engines", "fake",
                    "--versions", "v1",
                    "--iterations", "1",
                    "--mode", "improvement",
                    "--no-redactor-model",
                    "--no-review",
                ]
            )
            self.assertEqual(code, 0)
            report = json.loads(
                (out / "ocr" / "fake" / "v1" / "iteration-01" / "report.json").read_text(encoding="utf-8")
            )
            self.assertEqual(report["mode"], "improvement")
            self.assertEqual(report["correction_scope"], "isolated")
            self.assertFalse(report["prompt_rules_effective"])
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["mode"], "improvement")
            self.assertFalse(summary["prompt_rules_effective"])
            self.assertEqual(summary["prompt_rules_state"], "inert")
            self.assertIn("script+post-rules only", summary["metrics_basis"])
            self.assertIn("prompt rules inert", summary["metrics_basis"])
            markdown = (out / "SUMMARY.md").read_text(encoding="utf-8")
            self.assertIn("script+post-rules only", markdown)
            self.assertIn("prompt rules inert", markdown)
            self.assertIn("Baza metryk", markdown)

    def test_summary_marks_flow_prompt_rules_effective_when_validator_used(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            version = dict(redaction_bench.REDACTOR_VERSIONS["v1"])
            path = out / "ocr" / "fake" / "v1" / "iteration-01"
            path.mkdir(parents=True)
            (path / "report.json").write_text(
                json.dumps(
                    {
                        "engine": "fake",
                        "version": "v1",
                        "iteration": 1,
                        "mode": "flow",
                        "correction_scope": "isolated",
                        "validator_used": True,
                        "prompt_rules_effective": True,
                        "docs": 1,
                        "mean_cer": 0.0,
                        "mean_wer": 0.0,
                        "errors": 0,
                        "tests": 1,
                        "tests_passed": 1,
                        "elapsed_s": 0.1,
                        "model_requests": 2,
                    }
                ),
                encoding="utf-8",
            )
            summary = redaction_bench.write_summary(out, ["fake"], [version], 1, isolated=True)
            self.assertEqual(summary["mode"], "flow")
            self.assertTrue(summary["prompt_rules_effective"])
            self.assertEqual(summary["prompt_rules_state"], "effective")
            self.assertIn("flow with prompt rules", summary["metrics_basis"])
            self.assertTrue(summary["matrix"][0]["prompt_rules_effective"])
            self.assertIn("tak", (out / "SUMMARY.md").read_text(encoding="utf-8"))

    def test_summary_includes_stability_rankings_and_deltas(self):
        import statistics

        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            versions = [
                dict(redaction_bench.REDACTOR_VERSIONS["v1"]),
                dict(redaction_bench.REDACTOR_VERSIONS["v2"]),
            ]

            def write_report(version, iteration, tests_passed, errors, elapsed_s, requests, cer, wer):
                path = out / "ocr" / "fake" / version / f"iteration-{iteration:02d}"
                path.mkdir(parents=True, exist_ok=True)
                payload = {
                    "engine": "fake",
                    "version": version,
                    "iteration": iteration,
                    "mode": "improvement",
                    "correction_scope": "isolated",
                    "validator_used": False,
                    "prompt_rules_effective": False,
                    "docs": 1,
                    "mean_cer": cer,
                    "mean_wer": wer,
                    "errors": errors,
                    "tests": 4,
                    "tests_passed": tests_passed,
                    "errors_by_kind": {},
                    "post_rules": [],
                    "prompt_rules": [],
                    "elapsed_s": elapsed_s,
                    "model_requests": requests,
                }
                (path / "report.json").write_text(json.dumps(payload), encoding="utf-8")

            for iteration, (tp, err, elapsed, req) in enumerate(
                [(1, 2, 1.0, 4), (3, 0, 2.0, 4), (2, 1, 3.0, 4)], start=1
            ):
                write_report("v1", iteration, tp, err, elapsed, req, 0.1, 0.1)
            for iteration in range(1, 4):
                write_report("v2", iteration, 2, 1, 4.0, 2, 0.2, 0.2)

            summary = redaction_bench.write_summary(out, ["fake"], versions, 3, isolated=True)
            stats = summary["stability"]["fake"]["v1"]["metrics"]
            self.assertEqual(summary["stability"]["fake"]["v1"]["best_iteration"], 2)
            self.assertAlmostEqual(stats["tests_passed"]["mean"], statistics.mean([1, 3, 2]))
            self.assertAlmostEqual(stats["tests_passed"]["median"], statistics.median([1, 3, 2]))
            self.assertEqual(stats["tests_passed"]["min"], 1.0)
            self.assertEqual(stats["tests_passed"]["max"], 3.0)
            self.assertAlmostEqual(stats["tests_passed"]["stddev"], statistics.stdev([1, 3, 2]), places=4)
            self.assertAlmostEqual(stats["errors"]["mean"], 1.0)
            self.assertAlmostEqual(stats["errors"]["median"], 1.0)
            self.assertAlmostEqual(stats["elapsed_s"]["mean"], 2.0)
            self.assertAlmostEqual(stats["elapsed_s"]["stddev"], 1.0)
            self.assertAlmostEqual(stats["model_requests"]["mean"], 4.0)
            self.assertAlmostEqual(stats["model_requests"]["stddev"], 0.0)
            matrix_v1 = next(row for row in summary["matrix"] if row["version"] == "v1")
            self.assertEqual(matrix_v1["rank"], 1)
            self.assertAlmostEqual(matrix_v1["mean_tests_passed"], 2.0)
            self.assertAlmostEqual(matrix_v1["median_tests_passed"], 2.0)
            self.assertAlmostEqual(matrix_v1["stddev_tests_passed"], 1.0)
            self.assertEqual(summary["rankings"]["fake"][0]["version"], "v1")
            self.assertEqual(summary["rankings"]["fake"][0]["rank"], 1)
            self.assertEqual(summary["rankings"]["fake"][1]["version"], "v2")
            self.assertEqual(summary["rankings"]["fake"][1]["rank"], 2)
            delta_v2 = summary["deltas"]["fake"]["v2"]
            self.assertEqual(delta_v2["baseline_version"], "v1")
            self.assertEqual(delta_v2["vs_baseline"]["errors"], 1)
            self.assertEqual(delta_v2["vs_baseline"]["tests_passed"], -1)
            self.assertEqual(summary["matrix"][1]["delta_vs_baseline"]["errors"], 1)
            markdown = (out / "SUMMARY.md").read_text(encoding="utf-8")
            self.assertIn("## Stabilność iteracji", markdown)
            self.assertIn("stddev", markdown)
            self.assertIn("## Rankingi i delty", markdown)

    def test_flow_workers_start_local_server_with_scaled_parallel_and_ctx(self):
        from unittest.mock import patch
        from skanllm_core import server as core_server
        from skanllm_core.editors import editor_model
        from skanllm_core.llm import model_alias

        config = redaction_bench.flow_server_config(8192, flow_workers=3, engine_workers=1)
        self.assertEqual(config, {"parallel": 3, "ctx_size": 24576})
        capped = redaction_bench.flow_server_config(8192, flow_workers=20, engine_workers=1)
        self.assertEqual(capped["parallel"], redaction_bench.FLOW_WORKERS_CAP)
        self.assertEqual(capped["ctx_size"], 8192 * redaction_bench.FLOW_WORKERS_CAP)
        capped_ctx = redaction_bench.flow_server_config(16384, flow_workers=8, engine_workers=2)
        self.assertEqual(capped_ctx["ctx_size"], redaction_bench.FLOW_CTX_SIZE_CAP)
        spec = editor_model("lfm3-1.7b")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            corpus, ocr_results = self._fixture(root)
            out = root / "out"
            starts = []
            stops = []
            infos = []

            def fake_start(model, url, **kwargs):
                starts.append((model, url, kwargs))

            def fake_stop():
                stops.append(True)

            def fake_info(url):
                infos.append(url)
                return True, [model_alias(spec.reference)]

            with patch.object(core_server, "_start_local_server", fake_start), patch.object(
                core_server, "_stop_local_server", fake_stop
            ), patch.object(core_server, "_server_info", fake_info):
                code = redaction_bench.main(
                    [
                        "--ocr-results", str(ocr_results),
                        "--corpus", str(corpus),
                        "--out", str(out),
                        "--engines", "fake",
                        "--versions", "v1",
                        "--iterations", "1",
                        "--mode", "flow",
                        "--flow-workers", "3",
                        "--no-review",
                    ]
                )
            self.assertEqual(code, 0)
            self.assertEqual(len(starts), 1)
            self.assertEqual(starts[0][2]["parallel"], 3)
            self.assertEqual(starts[0][2]["ctx_size"], spec.ctx_size * 3)
            self.assertEqual(len(stops), 1)

            out2 = root / "out-external"
            starts.clear()
            stops.clear()
            infos.clear()
            with patch.object(core_server, "_start_local_server", fake_start), patch.object(
                core_server, "_stop_local_server", fake_stop
            ), patch.object(core_server, "_server_info", fake_info):
                code = redaction_bench.main(
                    [
                        "--ocr-results", str(ocr_results),
                        "--corpus", str(corpus),
                        "--out", str(out2),
                        "--engines", "fake",
                        "--versions", "v1",
                        "--iterations", "1",
                        "--mode", "flow",
                        "--flow-workers", "2",
                        "--no-manage-server",
                        "--no-review",
                    ]
                )
            self.assertEqual(code, 0)
            self.assertEqual(starts, [])
            self.assertEqual(stops, [])
            self.assertTrue(infos)

    def test_engine_workers_and_subset_versions_engines_skip_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            corpus, ocr_results = self._doc_fixture(root, ["doc-one"], engines=("fake", "other"))
            out = root / "out-skip"
            code = redaction_bench.main(
                [
                    "--ocr-results", str(ocr_results),
                    "--corpus", str(corpus),
                    "--out", str(out),
                    "--engines", "other",
                    "--versions", "v2",
                    "--iterations", "1",
                    "--mode", "flow",
                    "--flow-workers", "2",
                    "--skip-summary",
                    "--no-redactor-model",
                    "--no-review",
                ]
            )
            self.assertEqual(code, 0)
            self.assertTrue((out / "ocr" / "other" / "v2" / "iteration-01" / "report.json").is_file())
            self.assertFalse((out / "summary.json").exists())
            self.assertFalse((out / "SUMMARY.md").exists())
            self.assertFalse((out / "ocr" / "fake").exists())
            self.assertFalse((out / "ocr" / "other" / "v1").exists())
            self.assertFalse((out / "ocr" / "other" / "v3").exists())

            out_parallel = root / "out-parallel"
            code = redaction_bench.main(
                [
                    "--ocr-results", str(ocr_results),
                    "--corpus", str(corpus),
                    "--out", str(out_parallel),
                    "--engines", "fake,other",
                    "--versions", "v1",
                    "--iterations", "1",
                    "--mode", "flow",
                    "--flow-workers", "2",
                    "--engine-workers", "2",
                    "--no-redactor-model",
                    "--no-review",
                ]
            )
            self.assertEqual(code, 0)
            for engine in ("fake", "other"):
                self.assertTrue(
                    (out_parallel / "ocr" / engine / "v1" / "iteration-01" / "report.json").is_file()
                )
            summary = json.loads((out_parallel / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(len(summary["matrix"]), 2)
            self.assertEqual(summary["correction_scope"], "isolated")
            self.assertEqual(summary["mode"], "flow")


if __name__ == "__main__":
    unittest.main()

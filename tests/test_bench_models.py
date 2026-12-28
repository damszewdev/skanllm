import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

BENCH = Path(__file__).resolve().parents[1] / "bench"
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

import _common  # noqa: E402
import diff  # noqa: E402
import fetch  # noqa: E402
import run_models  # noqa: E402


class BenchmarkCorpusTests(unittest.TestCase):
    def test_total_pages_are_split_across_selected_datasets(self):
        selected = ["omni_parse_bench", "omnidocbench", "olmocr_bench"]
        targets = fetch.balanced_targets(100, selected)
        self.assertEqual(sum(targets.values()), 100)
        self.assertEqual(targets, {"omni_parse_bench": 25, "omnidocbench": 40, "olmocr_bench": 35})

    def test_selected_subset_is_normalized_to_the_total(self):
        targets = fetch.balanced_targets(50, ["omnidocbench", "olmocr_bench"])
        self.assertEqual(sum(targets.values()), 50)
        self.assertGreater(targets["omnidocbench"], targets["olmocr_bench"])


class BenchmarkScoringTests(unittest.TestCase):
    def test_repeat_count_accepts_wrapped_value(self):
        self.assertEqual(diff._as_int({"value": 2}, 1), 2)
        self.assertEqual(diff._as_int("3"), 3)
        self.assertEqual(diff._as_int({"unexpected": 1}, 1), 1)


class BenchmarkMetricsTests(unittest.TestCase):
    @staticmethod
    def _write_doc(root, dataset, name, *, chunk="", tests=None, ocr="alpha", meta_extra=None):
        doc_dir = root / "corpus" / dataset / name
        doc_dir.mkdir(parents=True, exist_ok=True)
        meta = {"chunk": chunk, "source_path": f"{name}.pdf", **(meta_extra or {})}
        (doc_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        gold = {"tests": tests or []}
        (doc_dir / "gold.json").write_text(json.dumps(gold), encoding="utf-8")
        result_dir = root / "results" / dataset / name
        result_dir.mkdir(parents=True, exist_ok=True)
        (result_dir / "ocr.md").write_text(ocr, encoding="utf-8")
        return doc_dir

    def test_numeric_summary_handles_empty_none_and_single_values(self):
        empty = _common.numeric_summary([None])
        self.assertEqual(empty["count"], 0)
        self.assertIsNone(empty["mean"])
        self.assertIsNone(empty["median"])
        self.assertIsNone(empty["min"])
        self.assertIsNone(empty["max"])
        self.assertIsNone(empty["stdev"])
        self.assertIsNone(empty["stdev_pop"])

        single = _common.numeric_summary([None, 4, "ignored", True])
        self.assertEqual(single["count"], 1)
        self.assertEqual(single["mean"], 4.0)
        self.assertEqual(single["median"], 4.0)
        self.assertEqual(single["min"], 4.0)
        self.assertEqual(single["max"], 4.0)
        self.assertIsNone(single["stdev"])
        self.assertEqual(single["stdev_pop"], 0.0)

        summary = _common.numeric_summary([1, 2, 3, 4, None])
        self.assertEqual(summary["count"], 4)
        self.assertAlmostEqual(summary["mean"], 2.5)
        self.assertAlmostEqual(summary["median"], 2.5)
        self.assertEqual(summary["min"], 1.0)
        self.assertEqual(summary["max"], 4.0)
        self.assertAlmostEqual(summary["stdev"], 1.2909944487358056)
        self.assertAlmostEqual(summary["stdev_pop"], 1.118033988749895)

    def test_tests_by_type_is_exposed_and_aggregated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            doc1 = self._write_doc(
                root,
                "omni_parse_bench",
                "doc1",
                chunk="chunk-02-olmocr_bench",
                tests=[
                    {"id": "t1", "type": "present", "text": "alpha"},
                    {"id": "t2", "type": "absent", "text": "beta"},
                    {
                        "id": "t3",
                        "type": "layout_kind",
                        "args": {"content": {"text": "alpha"}},
                        "settings": {"kind": "heading"},
                    },
                ],
            )
            doc2 = self._write_doc(
                root,
                "omni_parse_bench",
                "doc2",
                chunk="chunk-02-olmocr_bench",
                tests=[
                    {"id": "t1", "type": "present", "text": "gamma"},
                    {"id": "t2", "type": "order", "before": "alpha", "after": "omega"},
                ],
            )
            report1 = diff.analyse_document(doc1, root / "results")
            report2 = diff.analyse_document(doc2, root / "results")

            self.assertEqual(report1["tests"], {"total": 3, "passed": 2, "failed": 0, "skipped": 1})
            self.assertEqual(
                report1["tests_by_type"]["present"],
                {"total": 1, "passed": 1, "failed": 0, "skipped": 0, "pass_rate": 1.0},
            )
            self.assertEqual(report1["tests_by_type"]["layout_kind"]["skipped"], 1)
            self.assertEqual(report2["tests_by_type"]["present"]["failed"], 1)
            self.assertEqual(report2["tests_by_type"]["order"]["failed"], 1)

            data = diff.aggregate([report1, report2], model="test-model")
            self.assertEqual(data["tests_by_type"]["present"]["total"], 2)
            self.assertEqual(data["tests_by_type"]["present"]["passed"], 1)
            self.assertEqual(data["tests_by_type"]["present"]["failed"], 1)
            self.assertEqual(data["tests_by_type"]["absent"]["passed"], 1)
            self.assertEqual(data["tests_by_type"]["layout_kind"]["skipped"], 1)
            self.assertEqual(data["tests_by_type"]["order"]["failed"], 1)
            self.assertEqual(data["errors"], 2)
            self.assertEqual(data["error_score_total"], 6.0)
            self.assertEqual(data["error_score_mean"], 3.0)

            dataset = data["datasets"]["omni_parse_bench"]
            self.assertEqual(dataset["tests"], 5)
            self.assertEqual(dataset["tests_passed"], 2)
            self.assertEqual(dataset["tests_failed"], 2)
            self.assertEqual(dataset["tests_skipped"], 1)
            self.assertEqual(dataset["tests_rate"], 0.4)
            self.assertEqual(dataset["error_score_total"], 6.0)
            self.assertEqual(dataset["error_score_mean"], 3.0)
            self.assertEqual(dataset["tests_by_type"]["present"]["total"], 2)

            chunk = data["chunks"]["chunk-02-olmocr_bench"]
            self.assertEqual(chunk["tests_by_type"]["present"]["total"], 2)
            self.assertEqual(chunk["error_score_total"], 6.0)

    def test_chunk_matches_exact_prefix_and_comma_list(self):
        self.assertTrue(diff.chunk_matches("chunk-02-olmocr_bench", []))
        self.assertTrue(diff.chunk_matches("chunk-02-olmocr_bench", ["chunk-02"]))
        self.assertTrue(diff.chunk_matches("chunk-02-olmocr_bench", ["chunk-01", "chunk-02-olmocr_bench"]))
        self.assertFalse(diff.chunk_matches("chunk-01-omnidocbench", ["chunk-02"]))
        self.assertFalse(diff.chunk_matches("", ["chunk-02"]))

    def test_cli_chunks_filter_and_report_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._write_doc(root, "omni_parse_bench", "doc-c2a", chunk="chunk-02-olmocr_bench",
                            tests=[{"id": "t1", "type": "present", "text": "alpha"}])
            self._write_doc(root, "omni_parse_bench", "doc-c2b", chunk="chunk-02-extra",
                            tests=[{"id": "t1", "type": "present", "text": "alpha"}])
            self._write_doc(root, "omni_parse_bench", "doc-c1", chunk="chunk-01-omnidocbench",
                            tests=[{"id": "t1", "type": "present", "text": "alpha"}])
            argv = [
                "diff.py",
                "--corpus", str(root / "corpus"),
                "--results-dir", str(root / "results"),
                "--chunks", "chunk-02",
            ]
            with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
                exit_code = diff.main()
            self.assertEqual(exit_code, 0)
            data = json.loads((root / "results" / "report.json").read_text(encoding="utf-8"))
            self.assertEqual({report["doc"] for report in data["reports"]}, {"doc-c2a", "doc-c2b"})
            self.assertIn("tests_by_type", data)
            report_md = (root / "results" / "report.md").read_text(encoding="utf-8")
            self.assertIn("Testy według typu", report_md)
            self.assertTrue((root / "results" / "omni_parse_bench" / "doc-c2a" / "report.md").exists())
            self.assertFalse((root / "results" / "omni_parse_bench" / "doc-c1" / "report.md").exists())

            argv = [
                "diff.py",
                "--corpus", str(root / "corpus"),
                "--results-dir", str(root / "results"),
                "--chunks", "chunk-01,chunk-02-extra",
                "--json-only",
            ]
            with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
                exit_code = diff.main()
            self.assertEqual(exit_code, 0)
            data = json.loads((root / "results" / "report.json").read_text(encoding="utf-8"))
            self.assertEqual({report["doc"] for report in data["reports"]}, {"doc-c1", "doc-c2b"})


class BenchmarkSummaryTests(unittest.TestCase):
    def test_summarize_row_reads_diff_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = {
                "mean_cer": 0.05,
                "median_cer": 0.04,
                "mean_wer": 0.09,
                "median_wer": 0.08,
                "reports": [
                    {
                        "tests": {"total": 3, "passed": 2},
                        "errors": [{"kind": "a"}, {"kind": "b"}],
                        "elapsed_s": 4.0,
                    },
                    {
                        "tests": {"total": 1, "passed": 0},
                        "errors": [],
                        "elapsed_s": 6.0,
                    },
                ],
            }
            (root / "report.json").write_text(json.dumps(report), encoding="utf-8")
            row = run_models.summarize_row("paddle", "PaddleOCR", "done", "", root)
        self.assertEqual(row["pages"], 2)
        self.assertEqual(row["tests"], 4)
        self.assertEqual(row["tests_passed"], 2)
        self.assertEqual(row["errors"], 2)
        self.assertEqual(row["elapsed_s"], 10.0)
        self.assertEqual(row["seconds_per_page"], 5.0)

    def test_summary_markdown_marks_skipped_models(self):
        rows = [
            {
                "key": "surya",
                "label": "Surya 2.5 Q8_0",
                "status": "done",
                "note": "",
                "pages": 100,
                "cer": 0.05,
                "cer_median": 0.04,
                "wer": 0.09,
                "tests": 10,
                "tests_passed": 8,
                "errors": 3,
                "elapsed_s": 200.0,
                "seconds_per_page": 2.0,
            },
            {
                "key": "lighton",
                "label": "LightOnOCR 3 Q4_K_M",
                "status": "skipped",
                "note": "model/runtime is not installed",
                "pages": 0,
                "cer": None,
                "cer_median": None,
                "wer": None,
                "tests": 0,
                "tests_passed": 0,
                "errors": 0,
                "elapsed_s": 0.0,
                "seconds_per_page": None,
            },
        ]
        markdown = run_models.summary_markdown(rows)
        self.assertIn("Surya 2.5 Q8_0", markdown)
        self.assertIn("8/10", markdown)
        self.assertIn("skipped", markdown)
        self.assertIn("not installed", markdown)


if __name__ == "__main__":
    unittest.main()

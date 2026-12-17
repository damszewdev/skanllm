import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

BENCH = Path(__file__).resolve().parents[1] / "bench"
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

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

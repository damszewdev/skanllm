import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

BENCH = Path(__file__).resolve().parents[1] / "bench"
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

import compare_redactors  # noqa: E402
import robustness  # noqa: E402


def _write_report(root, engine, version, iteration, payload, pages=None):
    iteration_dir = root / "ocr" / engine / version / f"iteration-{iteration:02d}"
    iteration_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "engine": engine,
        "version": version,
        "iteration": iteration,
        "mode": "flow",
        "correction_scope": "isolated",
        "docs": payload.get("docs", len(payload.get("documents") or [])),
        "tests": payload.get("tests", 10),
        "tests_passed": payload.get("tests_passed", 0),
        "errors": payload.get("errors", 0),
        "errors_by_kind": payload.get("errors_by_kind", {}),
        "tests_by_type": payload.get("tests_by_type", {}),
        "elapsed_s": payload.get("elapsed_s", 1.0),
        "model_requests": payload.get("model_requests", 0),
        "flow_totals": payload.get("flow_totals", {}),
        "documents": payload.get("documents", []),
    }
    (iteration_dir / "report.json").write_text(json.dumps(report), encoding="utf-8")
    if pages is not None:
        for relative, text in pages.items():
            page_path = iteration_dir / "pages" / relative
            page_path.parent.mkdir(parents=True, exist_ok=True)
            page_path.write_text(text, encoding="utf-8")
    return iteration_dir


def _build_comparison_fixture(root):
    v1_docs = [
        {
            "dataset": "d1",
            "doc": "doc1",
            "cer": 0.2,
            "wer": 0.3,
            "errors": 2,
            "error_score": 4,
            "tests": 5,
            "tests_passed": 3,
        },
        {
            "dataset": "d1",
            "doc": "doc2",
            "cer": 0.1,
            "wer": 0.1,
            "errors": 1,
            "error_score": 1,
            "tests": 5,
            "tests_passed": 2,
        },
    ]
    v2_docs = [
        {
            "dataset": "d1",
            "doc": "doc1",
            "cer": 0.1,
            "wer": 0.1,
            "errors": 0,
            "error_score": 0,
            "tests": 5,
            "tests_passed": 5,
        },
        {
            "dataset": "d1",
            "doc": "doc2",
            "cer": 0.1,
            "wer": 0.1,
            "errors": 2,
            "error_score": 2,
            "tests": 5,
            "tests_passed": 3,
        },
        {
            "dataset": "d1",
            "doc": "doc3",
            "cer": None,
            "wer": None,
            "errors": 0,
            "error_score": 0,
            "tests": 1,
            "tests_passed": 1,
        },
    ]
    _write_report(
        root,
        "eng-a",
        "v1",
        1,
        {
            "tests": 10,
            "tests_passed": 4,
            "errors": 6,
            "errors_by_kind": {"test_present_fail": 5, "duplicate_block": 1},
            "tests_by_type": {"text": 10},
            "elapsed_s": 1.0,
            "model_requests": 1,
            "flow_totals": {"repeated_removed": 1, "headings": 2},
            "documents": v1_docs,
        },
    )
    _write_report(
        root,
        "eng-a",
        "v1",
        5,
        {
            "tests": 10,
            "tests_passed": 5,
            "errors": 5,
            "errors_by_kind": {"test_present_fail": 4, "duplicate_block": 1},
            "tests_by_type": {"text": 10},
            "elapsed_s": 3.0,
            "model_requests": 2,
            "flow_totals": {"repeated_removed": 2, "headings": 4},
            "documents": v1_docs,
        },
        pages={
            "d1/doc1/ocr.md": "alpha\nbeta\n",
            "d1/doc2/ocr.md": "same\n",
        },
    )
    _write_report(
        root,
        "eng-a",
        "v2",
        1,
        {
            "tests": 10,
            "tests_passed": 7,
            "errors": 3,
            "errors_by_kind": {"test_present_fail": 3},
            "tests_by_type": {"text": 10},
            "elapsed_s": 2.0,
            "model_requests": 1,
            "flow_totals": {"repeated_removed": 2, "headings": 4},
            "documents": v2_docs,
        },
    )
    _write_report(
        root,
        "eng-a",
        "v2",
        5,
        {
            "tests": 10,
            "tests_passed": 8,
            "errors": 2,
            "errors_by_kind": {"test_present_fail": 2},
            "tests_by_type": {"text": 10},
            "elapsed_s": 4.0,
            "model_requests": 4,
            "flow_totals": {"repeated_removed": 5, "blocks_merged": 2, "headings": 4},
            "documents": v2_docs,
        },
        pages={
            "d1/doc1/ocr.md": "alpha\ngamma\ndelta\n",
            "d1/doc2/ocr.md": "same\n",
            "d1/doc3/ocr.md": "extra\n",
        },
    )
    return root


class CompareRedactorsTests(unittest.TestCase):
    def test_comparison_metrics_ranking_deltas_and_text_diff(self):
        with tempfile.TemporaryDirectory() as directory:
            root = _build_comparison_fixture(Path(directory) / "redaction")
            result = compare_redactors.compare_redactors(
                root,
                engines="eng-a",
                versions="v1,v2,v3",
                baseline="v1",
            )
            self.assertEqual(result["schema"], compare_redactors.SCHEMA)
            self.assertEqual(result["engines"], ["eng-a"])
            self.assertEqual(result["baseline"], "v1")
            block = result["engines_comparison"]["eng-a"]
            self.assertEqual([row["version"] for row in block["rankings"]], ["v2", "v1"])
            self.assertEqual([row["rank"] for row in block["rankings"]], [1, 2])

            v1 = block["versions"]["v1"]
            v2 = block["versions"]["v2"]
            v3 = block["versions"]["v3"]
            self.assertTrue(v1["found"])
            self.assertEqual(v2["rank"], 1)
            self.assertFalse(v3["found"])
            self.assertEqual(v3["rank"], None)
            self.assertTrue(any("eng-a/v3" in warning for warning in block["warnings"]))

            self.assertAlmostEqual(v2["stability"]["tests_passed"]["mean"], 7.5)
            self.assertAlmostEqual(v2["stability"]["tests_passed"]["median"], 7.5)
            self.assertAlmostEqual(v2["stability"]["elapsed_s"]["mean"], 3.0)
            self.assertAlmostEqual(v2["stability"]["model_requests"]["median"], 2.5)
            self.assertEqual(v2["cost"]["elapsed_s_total"], 6.0)
            self.assertEqual(v2["cost"]["model_requests_total"], 5)
            self.assertAlmostEqual(v2["cost"]["elapsed_s_per_doc_latest"], 4.0 / 3.0, places=5)

            fields = v2["delta_vs_baseline"]["fields"]
            self.assertEqual(fields["tests_passed"]["delta"], 3)
            self.assertEqual(fields["tests"]["delta"], 0)
            self.assertEqual(fields["errors"]["delta"], -3)
            self.assertAlmostEqual(fields["pass_rate"]["delta"], 0.3)
            self.assertEqual(fields["elapsed_s"]["delta"], 1.0)
            self.assertEqual(fields["model_requests"]["delta"], 2)
            self.assertEqual(v2["delta_vs_baseline"]["flow_totals"]["repeated_removed"], 3)
            self.assertEqual(v2["delta_vs_baseline"]["flow_totals"]["blocks_merged"], 2)
            self.assertEqual(v2["delta_vs_baseline"]["errors_by_kind"]["test_present_fail"], -2)
            self.assertEqual(v1["delta_vs_baseline"]["fields"]["errors"]["delta"], 0)

            docdiff = v2["document_differences"]
            self.assertEqual(docdiff["common_docs"], 2)
            self.assertEqual(docdiff["changed_docs"], 2)
            self.assertEqual(docdiff["improved_docs"], 1)
            self.assertEqual(docdiff["worsened_docs"], 1)
            self.assertEqual(docdiff["only_in_candidate"], ["d1/doc3"])

            textdiff = v2["text_diff"]
            self.assertEqual(textdiff["docs_compared"], 2)
            self.assertEqual(textdiff["differing_docs"], 1)
            self.assertEqual(textdiff["identical_docs"], 1)
            self.assertEqual(textdiff["differing_doc_ids"], ["d1/doc1"])
            self.assertEqual(textdiff["lines_added"], 2)
            self.assertEqual(textdiff["lines_removed"], 1)
            self.assertEqual(textdiff["only_in_candidate"], ["d1/doc3"])
            self.assertGreater(textdiff["chars_added"], 0)
            self.assertGreater(textdiff["chars_removed"], 0)
            self.assertEqual(v1["text_diff"]["skipped"], "baseline version")

    def test_cli_writes_json_and_markdown(self):
        with tempfile.TemporaryDirectory() as directory:
            root = _build_comparison_fixture(Path(directory) / "redaction")
            out_stem = Path(directory) / "compare" / "redaction_cmp.json"
            code = compare_redactors.main(
                [
                    "--redaction-dir",
                    str(root),
                    "--engines",
                    "eng-a",
                    "--versions",
                    "v1,v2",
                    "--out",
                    str(out_stem),
                ]
            )
            self.assertEqual(code, 0)
            json_path = out_stem
            markdown_path = out_stem.with_suffix(".md")
            self.assertTrue(json_path.is_file())
            self.assertTrue(markdown_path.is_file())
            data = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(data["engines"], ["eng-a"])
            markdown = markdown_path.read_text(encoding="utf-8")
            self.assertIn("# Redactor comparison", markdown)
            self.assertIn("### Ranking", markdown)
            self.assertIn("### Stability and cost", markdown)
            self.assertIn("### Delta vs baseline", markdown)
            self.assertIn("### Decision differences", markdown)
            self.assertIn("pages differing: 1/2", markdown)

            out_dir = Path(directory) / "compare_dir"
            code = compare_redactors.main(
                [
                    "--redaction-dir",
                    str(root),
                    "--engines",
                    "eng-a",
                    "--versions",
                    "v1,v2",
                    "--out",
                    str(out_dir),
                ]
            )
            self.assertEqual(code, 0)
            self.assertTrue((out_dir / "comparison.json").is_file())
            self.assertTrue((out_dir / "COMPARISON.md").is_file())

    def test_missing_and_malformed_reports_are_skipped_clearly(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "redaction"
            bad_dir = root / "ocr" / "eng-b" / "v1" / "iteration-01"
            bad_dir.mkdir(parents=True)
            (bad_dir / "report.json").write_text("{not-json", encoding="utf-8")
            (root / "ocr" / "eng-b" / "v1" / "iteration-02").mkdir(parents=True)

            result = compare_redactors.compare_redactors(
                root,
                engines="eng-b,ghost",
                versions="v1,v2",
            )
            reasons = " ".join(item["reason"] for item in result["skipped"])
            self.assertIn("unreadable report.json", reasons)
            self.assertIn("missing report.json", reasons)
            self.assertIn("missing version directory", reasons)
            ghost = result["engines_comparison"]["ghost"]
            self.assertFalse(ghost["versions"]["v1"]["found"])
            self.assertTrue(ghost["warnings"])
            self.assertEqual(ghost["rankings"], [])

            out_dir = Path(directory) / "out"
            json_path, md_path = compare_redactors.write_outputs(result, out_dir)
            self.assertTrue(json_path.is_file())
            self.assertTrue(md_path.is_file())
            self.assertIn("Skipped inputs", md_path.read_text(encoding="utf-8"))

            missing_code = compare_redactors.main(
                ["--redaction-dir", str(Path(directory) / "nope"), "--out", str(out_dir)]
            )
            self.assertEqual(missing_code, 2)

    def test_real_flow_sample_results_parse(self):
        root = BENCH / "results" / "redaction_flow_sample"
        if not root.is_dir():
            self.skipTest("flow sample results missing")
        result = compare_redactors.compare_redactors(
            root,
            engines="chrome-lens",
            versions="v1,v2,v3",
            baseline="v1",
        )
        block = result["engines_comparison"]["chrome-lens"]
        self.assertEqual(len(block["rankings"]), 3)
        self.assertEqual(len(block["versions"]["v1"]["iterations"]), 5)
        self.assertIsNotNone(block["versions"]["v1"]["stability"]["errors"]["median"])


class RobustnessSplitTests(unittest.TestCase):
    def setUp(self):
        self.ids = [f"dataset/doc-{index:03d}" for index in range(100)]

    def test_holdout_is_deterministic_and_order_independent(self):
        holdout = robustness.select_holdout(self.ids, fraction=0.25, seed=42)
        reordered = robustness.select_holdout(list(reversed(self.ids)), fraction=0.25, seed=42)
        self.assertEqual(holdout, reordered)
        self.assertEqual(holdout, sorted(holdout))
        self.assertEqual(len(holdout), len(set(holdout)))
        self.assertTrue(set(holdout) <= set(self.ids))
        self.assertGreater(len(holdout), 5)
        self.assertLess(len(holdout), 60)
        self.assertNotEqual(holdout, robustness.select_holdout(self.ids, fraction=0.25, seed=43))
        self.assertEqual(robustness.select_holdout(self.ids, fraction=0.0, seed=42), [])
        self.assertEqual(robustness.select_holdout(self.ids, fraction=1.0, seed=42), sorted(self.ids))
        with self.assertRaises(ValueError):
            robustness.select_holdout(self.ids, fraction=1.5, seed=42)

    def test_folds_partition_docs_and_select_fold(self):
        folds = robustness.assign_folds(self.ids, folds=5, seed=7)
        self.assertEqual(sorted(folds), [0, 1, 2, 3, 4])
        flat = sorted(doc for bucket in folds.values() for doc in bucket)
        self.assertEqual(flat, sorted(self.ids))
        self.assertEqual(len(flat), len(set(flat)))
        self.assertEqual(folds, robustness.assign_folds(list(reversed(self.ids)), folds=5, seed=7))
        selected = robustness.select_fold(self.ids, folds=5, fold_index=3, seed=7)
        self.assertEqual(selected, folds[3])
        with self.assertRaises(ValueError):
            robustness.select_fold(self.ids, folds=5, fold_index=5, seed=7)
        with self.assertRaises(ValueError):
            robustness.assign_folds(self.ids, folds=0, seed=7)

    def test_split_manifest(self):
        manifest = robustness.build_split_manifest(
            self.ids,
            seed=9,
            fraction=0.2,
            folds=4,
            fold_index=1,
        )
        self.assertEqual(manifest["schema"], robustness.SPLIT_SCHEMA)
        self.assertEqual(manifest["total"], 100)
        self.assertEqual(manifest["folds"], 4)
        self.assertEqual(manifest["fold_index"], 1)
        holdout = set(manifest["holdout"])
        train = set(manifest["train"])
        self.assertFalse(holdout & train)
        self.assertEqual(sorted(holdout | train), sorted(self.ids))
        self.assertEqual(manifest["selected_fold"], manifest["fold_buckets"]["1"])
        self.assertEqual(
            sorted(k for bucket in manifest["fold_buckets"].values() for k in bucket),
            sorted(self.ids),
        )
        with self.assertRaises(ValueError):
            robustness.build_split_manifest(self.ids, seed=9, folds=4, fold_index=4)

    def _make_corpus(self, root, count=10):
        from PIL import Image

        for index in range(count):
            doc_dir = root / "ds" / f"doc-{index:02d}"
            doc_dir.mkdir(parents=True)
            image = Image.new("RGB", (24, 16), (40 + index * 3, 60, 80))
            image.putpixel((1, 1), (200, 180, 160))
            image.save(doc_dir / "page.png")
            (doc_dir / "meta.json").write_text(
                json.dumps({"dataset": "ds", "doc": f"doc-{index:02d}", "page_file": "page.png"}),
                encoding="utf-8",
            )
            (doc_dir / "gold.json").write_text(
                json.dumps({"blocks": [{"text": f"doc {index}"}]}),
                encoding="utf-8",
            )
        return root

    def test_cli_split_writes_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            corpus = self._make_corpus(Path(directory) / "corpus", count=10)
            manifest_path = Path(directory) / "split.json"
            code = robustness.main(
                [
                    "--corpus",
                    str(corpus),
                    "--out",
                    str(manifest_path),
                    "--mode",
                    "split",
                    "--seed",
                    "3",
                    "--folds",
                    "4",
                    "--fold-index",
                    "2",
                    "--fraction",
                    "0.3",
                ]
            )
            self.assertEqual(code, 0)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["total"], 10)
            self.assertEqual(manifest["corpus"], str(corpus))
            self.assertEqual(manifest["fold_index"], 2)
            self.assertEqual(manifest["selected_fold"], manifest["fold_buckets"]["2"])
            self.assertEqual(
                sorted(set(manifest["holdout"]) | set(manifest["train"])),
                sorted(manifest["documents"]),
            )


class RobustnessAugmentTests(unittest.TestCase):
    def _make_corpus(self, root, count=2):
        from PIL import Image

        for index in range(count):
            doc_dir = root / "ds" / f"doc-{index}"
            doc_dir.mkdir(parents=True)
            image = Image.new("RGB", (24, 16), (10, 20, 30))
            for x in range(24):
                image.putpixel((x, 2), (x * 8, 40, 60))
            image.save(doc_dir / "page.png")
            (doc_dir / "meta.json").write_text(
                json.dumps({"dataset": "ds", "doc": f"doc-{index}", "page_file": "page.png"}),
                encoding="utf-8",
            )
            (doc_dir / "gold.json").write_text(
                json.dumps({"source": "synthetic", "doc": index}),
                encoding="utf-8",
            )
        return root

    def test_apply_augmentation_transforms(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / "page.png"
            image = Image.new("RGB", (24, 16), (20, 30, 40))
            image.putpixel((2, 2), (210, 200, 190))
            image.save(image_path)
            with Image.open(image_path) as source:
                rotated = robustness.apply_augmentation(source, "rotate90", seed=1)
                self.assertEqual(rotated.size, (16, 24))
                self.assertEqual(robustness.apply_augmentation(source, "rotate180", seed=1).size, (24, 16))
                self.assertEqual(robustness.apply_augmentation(source, "rotate270", seed=1).size, (16, 24))
                gray = robustness.apply_augmentation(source, "grayscale", seed=1)
                self.assertEqual(gray.mode, "L")
                noise_a = robustness.apply_augmentation(source, "noise", seed=5, key="ds/doc-0")
                noise_b = robustness.apply_augmentation(source, "noise", seed=5, key="ds/doc-0")
                noise_c = robustness.apply_augmentation(source, "noise", seed=6, key="ds/doc-0")
                self.assertEqual(noise_a.tobytes(), noise_b.tobytes())
                self.assertNotEqual(noise_a.tobytes(), noise_c.tobytes())
                self.assertNotEqual(noise_a.tobytes(), source.tobytes())
                bright = robustness.apply_augmentation(source, "brightness", seed=1)
                self.assertNotEqual(bright.tobytes(), source.tobytes())
                self.assertEqual(bright.size, source.size)
            with self.assertRaises(ValueError):
                robustness.normalize_augmentations(["unknown-transform"])

    def test_augment_corpus_output_structure_and_determinism(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            corpus = self._make_corpus(root / "corpus", count=2)
            out = root / "augmented"
            manifest = robustness.augment_corpus(
                corpus,
                out,
                augmentations=["rotate90", "grayscale", "noise", "brightness"],
                seed=11,
            )
            self.assertEqual(manifest["documents"], 2)
            self.assertEqual(manifest["generated"], 8)
            self.assertEqual(len(manifest["items"]), 8)
            self.assertTrue((out / "augmentation_manifest.json").is_file())
            for item in manifest["items"]:
                source_dir = corpus / item["dataset"] / item["doc"]
                target_dir = out / item["dataset"] / item["output_doc"]
                self.assertTrue((target_dir / "page.png").is_file())
                self.assertEqual(
                    (target_dir / "meta.json").read_bytes(),
                    (source_dir / "meta.json").read_bytes(),
                )
                self.assertEqual(
                    (target_dir / "gold.json").read_bytes(),
                    (source_dir / "gold.json").read_bytes(),
                )
                augmentation_meta = json.loads((target_dir / "augmentation.json").read_text(encoding="utf-8"))
                self.assertEqual(augmentation_meta["augmentation"], item["augmentation"])
                self.assertEqual(augmentation_meta["source_size"], [24, 16])
                if item["augmentation"] == "rotate90":
                    self.assertEqual(augmentation_meta["output_size"], [16, 24])
                if item["augmentation"] == "grayscale":
                    self.assertEqual(augmentation_meta["output_mode"], "L")
            self.assertFalse(any((out / "ds").glob("*__aug-rotate180")))

            out_same = root / "augmented_same"
            robustness.augment_corpus(corpus, out_same, augmentations=["noise"], seed=11)
            noise_path = "ds/doc-0__aug-noise/page.png"
            self.assertEqual((out / noise_path).read_bytes(), (out_same / noise_path).read_bytes())
            out_other = root / "augmented_other"
            robustness.augment_corpus(corpus, out_other, augmentations=["noise"], seed=12)
            self.assertNotEqual((out / noise_path).read_bytes(), (out_other / noise_path).read_bytes())

    def test_cli_augment_and_list(self):
        with tempfile.TemporaryDirectory() as directory:
            corpus = self._make_corpus(Path(directory) / "corpus", count=2)
            out = Path(directory) / "augmented_cli"
            code = robustness.main(
                [
                    "--corpus",
                    str(corpus),
                    "--out",
                    str(out),
                    "--mode",
                    "augment",
                    "--augment",
                    "rotate180,rotate90",
                    "--seed",
                    "5",
                ]
            )
            self.assertEqual(code, 0)
            manifest = json.loads((out / "augmentation_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["augmentations"], ["rotate180", "rotate90"])
            self.assertEqual(manifest["generated"], 4)
            self.assertTrue((out / "ds" / "doc-0__aug-rotate180" / "page.png").is_file())
            self.assertTrue((out / "ds" / "doc-0__aug-rotate90" / "page.png").is_file())
            self.assertTrue((out / "ds" / "doc-0__aug-rotate90" / "meta.json").is_file())
            self.assertTrue((out / "ds" / "doc-0__aug-rotate90" / "gold.json").is_file())

            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = robustness.main(["--augment", "list"])
            self.assertEqual(code, 0)
            listed = stdout.getvalue().split()
            self.assertEqual(listed, list(robustness.AUGMENTATIONS))

            missing = robustness.main(
                ["--corpus", str(Path(directory) / "missing"), "--out", str(out), "--mode", "augment"]
            )
            self.assertEqual(missing, 2)


if __name__ == "__main__":
    unittest.main()

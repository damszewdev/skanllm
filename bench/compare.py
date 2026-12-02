#!/usr/bin/env python3
"""Porównaj wiele przebiegów benchmarku (baseline, after-fix1, after-fix2, …).

    .venv/bin/python bench/compare.py
    .venv/bin/python bench/compare.py --runs \
        baseline=bench/results/report.json \
        fix1=bench/results/after-fix/report.json \
        fix2=bench/results/after-fix2/report.json

Deltę liczymy względem pierwszego przebiegu: dla CER/WER i liczby błędów ujemna
wartość jest poprawą, dla testów dodatnia.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _common import RESULTS, write_json  # noqa: E402

DEFAULT_RUNS = [
    ("baseline", RESULTS / "report.json"),
    ("after-fix1", RESULTS / "after-fix/report.json"),
    ("after-fix2", RESULTS / "after-fix2/report.json"),
    ("after-fix3", RESULTS / "after-fix3/report.json"),
    ("after-fix4", RESULTS / "after-fix4/report.json"),
    ("after-fix5", RESULTS / "after-fix5/report.json"),
    ("after-fix6", RESULTS / "after-fix6/report.json"),
    ("after-fix7", RESULTS / "after-fix7/report.json"),
    ("after-fix8", RESULTS / "after-fix8/report.json"),
]
FOCUS_CATEGORIES = (
    "extra_text",
    "running_header_in_body",
    "wrong_heading_levels",
    "column_order",
    "joined_paragraphs",
    "missing_content",
    "special_token_artefacts",
)


def load(label: str, path: Path) -> dict:
    if not path.exists():
        raise SystemExit(f"brak {path} (przebieg {label}) — uruchom bench/diff.py z --results-dir")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["_label"] = label
    try:
        data["_path"] = str(path.resolve().relative_to(Path(__file__).resolve().parent.parent))
    except ValueError:
        data["_path"] = str(path)
    return data


def number(value, digits: int = 4) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}".replace(".", ",")


def delta(value, digits: int = 4) -> str:
    if value is None:
        return "—"
    return f"{value:+.{digits}f}".replace(".", ",")


def difference(after, before):
    if after is None or before is None:
        return None
    return after - before


def totals(run: dict) -> dict:
    datasets = run.get("datasets", {})
    tests = sum(item.get("tests") or 0 for item in datasets.values())
    passed = sum(item.get("tests_passed") or 0 for item in datasets.values())
    return {
        "cer": run.get("mean_cer"),
        "cer_median": run.get("median_cer"),
        "wer": run.get("mean_wer"),
        "wer_median": run.get("median_wer"),
        "tests": tests,
        "tests_passed": passed,
        "tests_rate": (passed / tests) if tests else None,
        "errors": sum(item.get("errors") or 0 for item in datasets.values()),
    }


def categories(run: dict) -> dict[str, int]:
    return (run.get("classification") or {}).get("by_category", {})


def decisions(run: dict) -> dict[str, int]:
    return (run.get("classification") or {}).get("by_decision", {})


def docs(run: dict) -> dict[str, dict]:
    return {f"{item['dataset']}/{item['doc']}": item for item in run.get("reports", [])}


def build(runs: list[dict]) -> dict:
    baseline = runs[0]
    base_categories = categories(baseline)
    run_categories = [categories(run) for run in runs]
    category_names = sorted(
        {name for bucket in run_categories for name in bucket},
        key=lambda name: -(run_categories[-1].get(name, 0)),
    )
    focused = [name for name in FOCUS_CATEGORIES if name in category_names]
    focused += [name for name in category_names if name not in focused]

    datasets = []
    for name in sorted({name for run in runs for name in run.get("datasets", {})}):
        entry = {"dataset": name, "runs": []}
        for run in runs:
            bucket = run.get("datasets", {}).get(name, {})
            tests = bucket.get("tests") or 0
            passed = bucket.get("tests_passed") or 0
            entry["runs"].append(
                {
                    "label": run["_label"],
                    "cer": bucket.get("cer"),
                    "wer": bucket.get("wer"),
                    "tests": f"{passed}/{tests}" if tests else "—",
                    "tests_passed": passed if tests else None,
                    "errors": bucket.get("errors", 0),
                }
            )
        datasets.append(entry)

    doc_changes = []
    old_docs, new_docs = docs(runs[0]), docs(runs[-1])
    for key in sorted(set(old_docs) | set(new_docs)):
        old_metrics = (old_docs.get(key, {}) or {}).get("metrics") or {}
        new_metrics = (new_docs.get(key, {}) or {}).get("metrics") or {}
        change = {
            "doc": key,
            "cer_before": old_metrics.get("cer"),
            "cer_after": new_metrics.get("cer"),
            "errors_before": old_metrics.get("errors", 0),
            "errors_after": new_metrics.get("errors", 0),
        }
        if (change["cer_before"] != change["cer_after"]) or (change["errors_before"] != change["errors_after"]):
            doc_changes.append(change)

    return {
        "runs": [
            {
                "label": run["_label"],
                "path": run["_path"],
                "generated_at": run.get("generated_at"),
                "model": run.get("model"),
                "totals": totals(run),
                "categories": run_categories[index],
                "decisions": decisions(run),
            }
            for index, run in enumerate(runs)
        ],
        "datasets": datasets,
        "categories": {
            name: {
                run["_label"]: run_categories[index].get(name, 0) for index, run in enumerate(runs)
            }
            for name in focused
        },
        "category_order": focused,
        "baseline_categories": base_categories,
        "doc_changes_baseline_vs_last": doc_changes,
    }


def markdown(data: dict, runs: list[dict]) -> str:
    labels = [run["_label"] for run in runs]
    first, last = labels[0], labels[-1]
    totals_by_label = {run["label"]: run["totals"] for run in data["runs"]}

    lines = [
        "# Porównanie przebiegów (replay, bez OCR)",
        "",
        " | ".join(f"**{run['label']}**: `{run['path']}`" for run in data["runs"]),
        "",
        "## Zbiorczo",
        "",
        "| przebieg | CER | Δ CER vs baseline | mediana CER | WER | Δ WER | mediana WER | testy | Δ testy | błędy | Δ błędy |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    base = totals_by_label[first]
    for label in labels:
        item = totals_by_label[label]
        tests = f"{item['tests_passed']}/{item['tests']}" if item["tests"] else "—"
        cer_delta = "—" if label == first else delta(difference(item["cer"], base["cer"]))
        wer_delta = "—" if label == first else delta(difference(item["wer"], base["wer"]))
        lines.append(
            f"| {label} | {number(item['cer'])} | {cer_delta} | "
            f"{number(item['cer_median'])} | {number(item['wer'])} | {wer_delta} | "
            f"{number(item['wer_median'])} | {tests} | "
            f"{item['tests_passed'] - base['tests_passed']:+d} | {item['errors']} | "
            f"{item['errors'] - base['errors']:+d} |"
        )

    lines += ["", "## Per dataset", ""]
    header = ["dataset"]
    for label in labels:
        header += [f"CER {label}", f"WER {label}", f"testy {label}", f"błędy {label}"]
    header += [f"Δ CER {last}", f"Δ testy {last}", f"Δ błędy {last}"]
    lines.append("| " + " | ".join(header) + " |")
    lines.append("| " + " | ".join(["---"] + ["---:"] * (len(header) - 1)) + " |")
    for entry in data["datasets"]:
        cells = [entry["dataset"]]
        for item in entry["runs"]:
            cells += [number(item["cer"]), number(item["wer"]), item["tests"], str(item["errors"])]
        first_run, last_run = entry["runs"][0], entry["runs"][-1]
        cells += [
            delta(difference(last_run["cer"], first_run["cer"])),
            f"{last_run['tests_passed'] - first_run['tests_passed']:+d}" if first_run["tests_passed"] is not None else "—",
            f"{last_run['errors'] - first_run['errors']:+d}",
        ]
        lines.append("| " + " | ".join(cells) + " |")

    lines += ["", "## Kategorie błędów", ""]
    header = ["kategoria"] + labels + [f"Δ {last}"]
    lines.append("| " + " | ".join(header) + " |")
    lines.append("| " + " | ".join(["---"] + ["---:"] * (len(header) - 1)) + " |")
    for name in data["category_order"]:
        values = data["categories"][name]
        first_value, last_value = values[first], values[last]
        lines.append(
            "| `" + name + "` | " + " | ".join(str(values[label]) for label in labels) + f" | {last_value - first_value:+d} |"
        )

    lines += ["", "## Decyzje", ""]
    lines.append("| decyzja | " + " | ".join(labels) + " |")
    lines.append("| " + " | ".join(["---"] + ["---:"] * len(labels)) + " |")
    all_decisions = sorted({name for run in data["runs"] for name in run["decisions"]})
    for name in all_decisions:
        values = [run["decisions"].get(name, 0) for run in data["runs"]]
        lines.append("| `" + name + "` | " + " | ".join(str(value) for value in values) + " |")

    if data["doc_changes_baseline_vs_last"]:
        lines += [
            "",
            f"## Strony zmienione: {first} → {last}",
            "",
            "| strona | CER przed | CER po | Δ CER | błędy przed | błędy po | Δ |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for change in data["doc_changes_baseline_vs_last"]:
            lines.append(
                f"| {change['doc']} | {number(change['cer_before'])} | {number(change['cer_after'])} | "
                f"{delta(difference(change['cer_after'], change['cer_before']))} | "
                f"{change['errors_before']} | {change['errors_after']} | "
                f"{change['errors_after'] - change['errors_before']:+d} |"
            )
    return "\n".join(lines) + "\n"


def parse_runs(items: list[str]) -> list[tuple[str, Path]]:
    runs = []
    for item in items:
        if "=" not in item:
            raise SystemExit(f"format --runs: label=ścieżka (otrzymano {item!r})")
        label, path = item.split("=", 1)
        runs.append((label.strip(), Path(path)))
    return runs


def main() -> int:
    parser = argparse.ArgumentParser(description="Porównaj przebiegi benchmarku")
    parser.add_argument(
        "--runs",
        nargs="+",
        default=[f"{label}={path}" for label, path in DEFAULT_RUNS],
        help="lista label=ścieżka do report.json (pierwszy to baseline)",
    )
    parser.add_argument("--out", type=Path, default=RESULTS / "COMPARISON.md")
    args = parser.parse_args()

    runs = [load(label, path) for label, path in parse_runs(args.runs)]
    data = build(runs)
    text = markdown(data, runs)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    write_json(args.out.with_suffix(".json"), data)
    print(text)
    print(f"zapisano: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

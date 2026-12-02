#!/usr/bin/env python3
"""Porównaj dwa przebiegi benchmarku (przed/po) i zapisz tabelę delt.

    .venv/bin/python bench/compare.py \
        --before bench/results/report.json \
        --after bench/results/after-fix/report.json \
        --out bench/results/COMPARISON.md

Deltę liczymy jako `after - before`: dla CER/WER i liczby błędów ujemna wartość
jest poprawą, dla testów i pass-rate dodatnia.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _common import RESULTS, write_json  # noqa: E402


def load(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(f"brak {path} — uruchom bench/diff.py z --results-dir")
    return json.loads(path.read_text(encoding="utf-8"))


def number(value, digits: int = 4) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}".replace(".", ",")


def delta(value, digits: int = 4, *, percent: bool = False) -> str:
    if value is None:
        return "—"
    text = f"{value:+.{digits}f}".replace(".", ",")
    return f"{text} pp" if percent else text


def diff(before: float | None, after: float | None) -> float | None:
    if before is None or after is None:
        return None
    return after - before


def doc_map(report: dict) -> dict[str, dict]:
    return {f"{item['dataset']}/{item['doc']}": item for item in report.get("reports", [])}


def build(before: dict, after: dict) -> dict:
    rows = []
    for name in sorted(set(before.get("datasets", {})) | set(after.get("datasets", {}))):
        old = before.get("datasets", {}).get(name, {})
        new = after.get("datasets", {}).get(name, {})
        old_tests, new_tests = old.get("tests") or 0, new.get("tests") or 0
        rows.append(
            {
                "dataset": name,
                "cer_before": old.get("cer"),
                "cer_after": new.get("cer"),
                "cer_delta": diff(old.get("cer"), new.get("cer")),
                "wer_before": old.get("wer"),
                "wer_after": new.get("wer"),
                "wer_delta": diff(old.get("wer"), new.get("wer")),
                "tests_before": f"{old.get('tests_passed', 0)}/{old_tests}" if old_tests else "—",
                "tests_after": f"{new.get('tests_passed', 0)}/{new_tests}" if new_tests else "—",
                "tests_delta": (new.get("tests_passed", 0) - old.get("tests_passed", 0)) if (old_tests or new_tests) else None,
                "errors_before": old.get("errors", 0),
                "errors_after": new.get("errors", 0),
                "errors_delta": new.get("errors", 0) - old.get("errors", 0),
            }
        )

    docs = []
    old_docs, new_docs = doc_map(before), doc_map(after)
    for key in sorted(set(old_docs) | set(new_docs)):
        old = old_docs.get(key, {})
        new = new_docs.get(key, {})
        old_metrics = old.get("metrics") or {}
        new_metrics = new.get("metrics") or {}
        docs.append(
            {
                "doc": key,
                "cer_before": old_metrics.get("cer"),
                "cer_after": new_metrics.get("cer"),
                "cer_delta": diff(old_metrics.get("cer"), new_metrics.get("cer")),
                "errors_before": old_metrics.get("errors", 0),
                "errors_after": new_metrics.get("errors", 0),
                "errors_delta": new_metrics.get("errors", 0) - old_metrics.get("errors", 0),
            }
        )

    categories = {}
    old_categories = (before.get("classification") or {}).get("by_category", {})
    new_categories = (after.get("classification") or {}).get("by_category", {})
    for name in sorted(set(old_categories) | set(new_categories)):
        categories[name] = {
            "before": old_categories.get(name, 0),
            "after": new_categories.get(name, 0),
            "delta": new_categories.get(name, 0) - old_categories.get(name, 0),
        }

    decisions = {}
    old_decisions = (before.get("classification") or {}).get("by_decision", {})
    new_decisions = (after.get("classification") or {}).get("by_decision", {})
    for name in sorted(set(old_decisions) | set(new_decisions)):
        decisions[name] = {
            "before": old_decisions.get(name, 0),
            "after": new_decisions.get(name, 0),
            "delta": new_decisions.get(name, 0) - old_decisions.get(name, 0),
        }

    return {
        "before": str(before.get("_path", "")),
        "after": str(after.get("_path", "")),
        "overall": {
            "mean_cer_before": before.get("mean_cer"),
            "mean_cer_after": after.get("mean_cer"),
            "mean_cer_delta": diff(before.get("mean_cer"), after.get("mean_cer")),
            "median_cer_before": before.get("median_cer"),
            "median_cer_after": after.get("median_cer"),
            "mean_wer_before": before.get("mean_wer"),
            "mean_wer_after": after.get("mean_wer"),
            "mean_wer_delta": diff(before.get("mean_wer"), after.get("mean_wer")),
            "errors_before": sum(item.get("errors", 0) for item in before.get("datasets", {}).values()),
            "errors_after": sum(item.get("errors", 0) for item in after.get("datasets", {}).values()),
        },
        "datasets": rows,
        "docs": docs,
        "categories": categories,
        "decisions": decisions,
    }


def markdown(data: dict) -> str:
    overall = data["overall"]
    lines = [
        "# Porównanie przed/po (fix flow)",
        "",
        f"**CER**: {number(overall['mean_cer_before'])} → {number(overall['mean_cer_after'])} "
        f"({delta(overall['mean_cer_delta'])})  ·  "
        f"mediana {number(overall['median_cer_before'])} → {number(overall['median_cer_after'])}",
        "",
        f"**WER**: {number(overall['mean_wer_before'])} → {number(overall['mean_wer_after'])} "
        f"({delta(overall['mean_wer_delta'])})",
        "",
        f"**Błędy**: {overall['errors_before']} → {overall['errors_after']} "
        f"({overall['errors_after'] - overall['errors_before']:+d})",
        "",
        "## Per dataset",
        "",
        "| dataset | CER przed | CER po | Δ CER | WER przed | WER po | Δ WER | testy przed | testy po | błędy przed | błędy po | Δ błędów |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in data["datasets"]:
        lines.append(
            f"| {row['dataset']} | {number(row['cer_before'])} | {number(row['cer_after'])} | "
            f"{delta(row['cer_delta'])} | {number(row['wer_before'])} | {number(row['wer_after'])} | "
            f"{delta(row['wer_delta'])} | {row['tests_before']} | {row['tests_after']} | "
            f"{row['errors_before']} | {row['errors_after']} | {row['errors_delta']:+d} |"
        )
    lines += ["", "## Kategorie błędów", "", "| kategoria | przed | po | Δ |", "| --- | ---: | ---: | ---: |"]
    for name, row in data["categories"].items():
        if row["delta"] == 0:
            continue
        lines.append(f"| `{name}` | {row['before']} | {row['after']} | {row['delta']:+d} |")
    lines += ["", "## Decyzje", "", "| decyzja | przed | po | Δ |", "| --- | ---: | ---: | ---: |"]
    for name, row in data["decisions"].items():
        lines.append(f"| `{name}` | {row['before']} | {row['after']} | {row['delta']:+d} |")
    changed_docs = [row for row in data["docs"] if (row["cer_delta"] or 0) != 0 or row["errors_delta"] != 0]
    if changed_docs:
        lines += [
            "",
            "## Strony ze zmianą",
            "",
            "| strona | CER przed | CER po | Δ CER | błędy przed | błędy po | Δ |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for row in changed_docs:
            lines.append(
                f"| {row['doc']} | {number(row['cer_before'])} | {number(row['cer_after'])} | "
                f"{delta(row['cer_delta'])} | {row['errors_before']} | {row['errors_after']} | "
                f"{row['errors_delta']:+d} |"
            )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Porównaj dwa przebiegi benchmarku")
    parser.add_argument("--before", type=Path, default=RESULTS / "report.json")
    parser.add_argument("--after", type=Path, default=RESULTS / "after-fix/report.json")
    parser.add_argument("--out", type=Path, default=RESULTS / "COMPARISON.md")
    args = parser.parse_args()

    before, after = load(args.before), load(args.after)
    data = build(before, after)
    data["before"], data["after"] = str(args.before), str(args.after)
    text = markdown(data)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    write_json(args.out.with_suffix(".json"), data)
    print(text)
    print(f"zapisano: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

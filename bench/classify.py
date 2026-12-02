#!/usr/bin/env python3
"""Klasyfikuje każdy błąd z report.json do jednej kategorii i decyzji.

    .venv/bin/python bench/classify.py
    .venv/bin/python bench/classify.py --top 5

Wejście:  bench/results/report.json (z bench/diff.py)
Wyjście: bench/results/report.json z polem classification przy każdym błędzie
         oraz bench/results/CLASSIFICATION.md z podsumowaniem i top 5.

Kategorie i decyzje: bench/TAXONOMY.md.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _common import REPORT_JSON, write_json  # noqa: E402

DECISION = {
    "joined_paragraphs": "script",
    "split_sentences": "script",
    "running_header_in_body": "script",
    "wrong_heading_levels": "script",
    "lost_lists_tables": "script",
    "duplicated_blocks": "script",
    "column_order": "script",
    "spacing_in_numbers_hyphens": "script",
    "diacritics_swap": "model",
    "special_token_artefacts": "script",
    "character_errors": "model",
    "missing_content": "model",
    "extra_text": "script",
}

KIND_TO_CATEGORY = {
    "merged_paragraph": "joined_paragraphs",
    "split_sentence": "split_sentences",
    "running_header_in_body": "running_header_in_body",
    "heading_missing": "wrong_heading_levels",
    "heading_false": "wrong_heading_levels",
    "heading_level_jump": "wrong_heading_levels",
    "test_layout_kind_fail": "wrong_heading_levels",
    "lost_list": "lost_lists_tables",
    "lost_table": "lost_lists_tables",
    "table_content_missing": "lost_lists_tables",
    "malformed_table": "lost_lists_tables",
    "test_table_cell_fail": "lost_lists_tables",
    "duplicate_block": "duplicated_blocks",
    "order_violation": "column_order",
    "test_order_fail": "column_order",
    "special_token_artefact": "special_token_artefacts",
    "missing_line": "missing_content",
    "test_present_fail": "missing_content",
    "test_absent_fail": "running_header_in_body",
    "test_repeat_fail": "missing_content",
    "extra_line": "extra_text",
    "ocr_empty": "missing_content",
}

# Kontekst, który przesuwa decyzję z "script" na "redactor".
REDACTOR_HINTS = {
    "running_header_in_body": "linia może być prawdziwym nagłówkiem rozdziału — potrzebny osąd redaktora",
    "wrong_heading_levels": "wymaga decyzji, czy linia jest nagłówkiem, czy akapitem",
    "lost_lists_tables": "wymaga decyzji, czy to lista, tabela czy dialog",
    "duplicated_blocks": "powtórzenie może być zamierzone (refren, nagłówek tabeli)",
    "column_order": "układ niejednoznaczny: wstawki i podpisy w obrębie kolumn",
    "joined_paragraphs": "bloki bez marginesu — tylko sens zdania rozstrzyga granicę",
}


def category_for(error: dict) -> str:
    kind = error.get("kind", "")
    if kind == "test_layout_kind_fail":
        return "lost_lists_tables" if "table" in str(error.get("detail", "")) else "wrong_heading_levels"
    if kind == "char_diff":
        subtype = error.get("char_kind")
        if subtype == "diacritic":
            return "diacritics_swap"
        if subtype == "spacing":
            return "spacing_in_numbers_hyphens"
        return "character_errors"
    return KIND_TO_CATEGORY.get(kind, "character_errors")


PAGE_NUMBER = re.compile(r"^[\divxlcIVXLC.\-–—\s]{1,12}$")
HEADER_HINT = re.compile(
    r"(?i)\b(vol\.|no\.|issn|isbn|page|seite|strona|©|copyright|"
    r"january|february|march|april|may|june|july|august|september|october|november|december|"
    r"poniedziałek|wtorek|środa|czwartek|piątek|sobota|niedziela)\b"
)


def extra_text_decision(text: str) -> tuple[str, str]:
    stripped = (text or "").strip()
    if not stripped:
        return "script", "pusta linia do usunięcia"
    if PAGE_NUMBER.match(stripped):
        return "script", "numer strony — usuwany przy krawędzi"
    if stripped.startswith("[") or stripped.startswith("*["):
        return "script", "placeholder obrazu"
    if HEADER_HINT.search(stripped):
        return "script", "żywa pagina/stopka — usuwana przy krawędzi"
    return "redactor", "nadmiarowa treść: etykieta grafiki albo halucynacja — potrzebny osąd"


def decision_for(category: str, error: dict, page_attributes: dict) -> tuple[str, str]:
    base = DECISION.get(category, "model")
    if category == "extra_text":
        return extra_text_decision(error.get("ocr") or error.get("gt") or "")
    if error.get("kind") in {"test_table_cell_fail", "table_content_missing", "missing_line"}:
        return "model", "brakującej treści nie odzyska reguła"
    if error.get("kind") in {"test_present_fail", "test_repeat_fail"}:
        return "model", "asercja tekstu nie przeszła — treść nie została odczytana"
    if error.get("kind") == "lost_list":
        detail = str(error.get("detail", ""))
        if detail.startswith("lista: 0/"):
            return "model", "żadna pozycja listy nie została odczytana"
        return "script", "markery listy da się odbudować z wcięć"
    if error.get("kind") in {"heading_missing", "heading_false", "test_layout_kind_fail"}:
        return "redactor", REDACTOR_HINTS["wrong_heading_levels"]
    if error.get("kind") == "lost_table":
        return "model", "tabeli nie ma w wyniku — brak treści"
    if base != "script":
        return base, ""
    multi_column = str((page_attributes or {}).get("layout", "")).endswith("column")
    if category == "column_order" and not multi_column and error.get("kind") != "test_order_fail":
        return "redactor", REDACTOR_HINTS[category]
    if category == "duplicated_blocks" and error.get("detail", "").startswith("linia powtórzona"):
        return base, ""
    if category in {"lost_lists_tables", "wrong_heading_levels"}:
        if str(error.get("detail", "")).startswith(("tabela", "lista")):
            return "model", "brakującej treści nie odzyska reguła"
    return base, ""


def classify_report(report: dict, top: int) -> dict:
    page_attributes = report.get("attributes") or {}
    counts: dict[str, int] = {}
    decisions: dict[str, int] = {}
    category_decisions: dict[str, dict[str, int]] = {}
    for error in report.get("errors", []):
        category = category_for(error)
        decision, note = decision_for(category, error, page_attributes)
        error["classification"] = {
            "category": category,
            "decision": decision,
            "note": note,
        }
        counts[category] = counts.get(category, 0) + 1
        decisions[decision] = decisions.get(decision, 0) + 1
        category_decisions.setdefault(category, {})
        category_decisions[category][decision] = category_decisions[category].get(decision, 0) + 1
    report["classification"] = {
        "by_category": dict(sorted(counts.items(), key=lambda item: -item[1])),
        "by_decision": dict(sorted(decisions.items(), key=lambda item: -item[1])),
        "category_decisions": category_decisions,
        "top": sorted(report.get("errors", []), key=lambda item: -item["severity"])[:top],
    }
    return report


def aggregate(data: dict, top: int) -> dict:
    by_category: dict[str, int] = {}
    by_decision: dict[str, int] = {}
    examples: dict[str, dict] = {}
    per_dataset: dict[str, dict[str, int]] = {}
    all_errors = []
    category_decisions: dict[str, dict[str, int]] = {}
    for report in data.get("reports", []):
        if "error" in report:
            continue
        classify_report(report, top)
        for category, bucket in report["classification"].get("category_decisions", {}).items():
            for decision, count in bucket.items():
                category_decisions.setdefault(category, {})
                category_decisions[category][decision] = category_decisions[category].get(decision, 0) + count
        for error in report.get("errors", []):
            classification = error["classification"]
            category = classification["category"]
            by_category[category] = by_category.get(category, 0) + 1
            by_decision[classification["decision"]] = by_decision.get(classification["decision"], 0) + 1
            per_dataset.setdefault(report["dataset"], {})
            per_dataset[report["dataset"]][category] = per_dataset[report["dataset"]].get(category, 0) + 1
            all_errors.append({**error, "dataset": report["dataset"], "doc": report["doc"]})
            examples.setdefault(category, error)

    data["classification"] = {
        "taxonomy": "bench/TAXONOMY.md",
        "by_category": dict(sorted(by_category.items(), key=lambda item: -item[1])),
        "by_decision": dict(sorted(by_decision.items(), key=lambda item: -item[1])),
        "per_dataset": per_dataset,
        "category_decisions": category_decisions,
        "top": pick_top(all_errors, top),
        "examples": examples,
    }
    return data


def pick_top(errors: list[dict], top: int) -> list[dict]:
    """Jeden najbardziej reprezentatywny przykład z każdej z najczęstszych kategorii."""
    counts: dict[str, int] = {}
    for error in errors:
        category = error["classification"]["category"]
        counts[category] = counts.get(category, 0) + 1
    ordered = sorted(errors, key=lambda item: (-item["severity"], item["dataset"], item["doc"]))
    picked: list[dict] = []
    for category, _ in sorted(counts.items(), key=lambda item: -item[1])[:top]:
        example = next(error for error in ordered if error["classification"]["category"] == category)
        picked.append(example)
    return picked


def markdown(data: dict) -> str:
    classification = data["classification"]
    lines = [
        "# Klasyfikacja błędów baseline'u",
        "",
        f"Model: `{data.get('model', '?')}`  ·  stron: {data.get('docs', 0)}  ·  "
        f"błędów: {sum(classification['by_category'].values())}",
        "",
        "Taksonomia i zasady decyzji: `bench/TAXONOMY.md`.",
        "",
        "## Decyzje",
        "",
        "| decyzja | błędów | co to znaczy |",
        "| --- | ---: | --- |",
    ]
    meaning = {
        "script": "reguła deterministyczna w pipeline",
        "redactor": "potrzebny osąd redaktora / Fix flow",
        "model": "błąd rozpoznania — reguła tego nie odzyska",
    }
    for decision, count in classification["by_decision"].items():
        lines.append(f"| `{decision}` | {count} | {meaning.get(decision, '')} |")
    lines += ["", "## Kategorie", "", "| kategoria | błędów | decyzja | przykład |", "| --- | ---: | --- | --- |"]
    for category, count in classification["by_category"].items():
        example = classification["examples"].get(category, {})
        sample = (example.get("ocr") or example.get("gt") or "").replace("|", "\\|").replace("\n", " ")[:70]
        decisions = classification.get("category_decisions", {}).get(category, {})
        rendered = ", ".join(f"{name}: {value}" for name, value in sorted(decisions.items(), key=lambda item: -item[1]))
        lines.append(f"| `{category}` | {count} | {rendered or DECISION.get(category, 'model')} | {sample} |")
    lines += ["", "## Per dataset", "", "| dataset | kategorie |", "| --- | --- |"]
    for dataset, categories in classification["per_dataset"].items():
        summary = ", ".join(f"{name}: {count}" for name, count in sorted(categories.items(), key=lambda item: -item[1]))
        lines.append(f"| {dataset} | {summary} |")
    lines += ["", f"## Top {len(classification['top'])} błędów", ""]
    for index, error in enumerate(classification["top"], start=1):
        info = error["classification"]
        lines.append(
            f"{index}. **{info['category']}** → `{info['decision']}` "
            f"({error['dataset']}/{error['doc']}, waga {error['severity']})  "
        )
        lines.append(f"   - {error['detail']}")
        if error.get("gt"):
            lines.append(f"   - GT: `{error['gt'][:200]}`")
        if error.get("ocr"):
            lines.append(f"   - OCR: `{error['ocr'][:200]}`")
        if info.get("note"):
            lines.append(f"   - uwaga: {info['note']}")
    lines += [
        "",
        "## Co dalej",
        "",
        "1. `script`: dopisz regułę w Fix flow, dodaj test jednostkowy na tej stronie, re-run benchmarku.",
        "2. `redactor`: opisz instrukcję redaktora (kiedy linia jest nagłówkiem, żywą paginą, listą) i sprawdź na tej samej stronie.",
        "3. `model`: zmień parametry rozpoznania (`--image-min-tokens`, DPI, chunkowanie) albo zaakceptuj stratę; reguła tu nic nie da.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Sklasyfikuj błędy OCR")
    parser.add_argument("--report", type=Path, default=REPORT_JSON)
    parser.add_argument("--top", type=int, default=5)
    args = parser.parse_args()

    if not args.report.exists():
        print(f"brak {args.report} — uruchom bench/diff.py", file=sys.stderr)
        return 2
    data = json.loads(args.report.read_text(encoding="utf-8"))
    data = aggregate(data, args.top)
    write_json(args.report, data)

    lines = markdown(data)
    target = args.report.parent / "CLASSIFICATION.md"
    target.write_text(lines + "\n", encoding="utf-8")
    print(lines)
    print(f"\nzapisano: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

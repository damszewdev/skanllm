#!/usr/bin/env python3
"""Probe poprawek z commita f0c7dca (nie zastępuje benchmarku).

Sprawdza bezpośrednio funkcje, których nie da się w pełni zmierzyć na korpusie
jednostronicowym:

- `_strip_special_tokens` — tokeny w formie `<|...|>` i `&lt;|...|&gt;`,
- `_remove_repeated_blocks` — żywa pagina ze zmieniającą się datą (2 strony),
- `_remove_repeated_markdown` — ten sam przypadek dla ścieżki markdown (luki),
- prompt redaktora — czy instrukcja o numerowanych listach trafiła do promptu.

    .venv/bin/python bench/check_fixes.py
    .venv/bin/python bench/check_fixes.py --out bench/results/after-fix/FIXES_PROBE.md
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

BENCH = Path(__file__).resolve().parent
ROOT = BENCH.parent
for source in (
    ROOT / "packages/skanllm-core/src",
    ROOT / "packages/skanllm-app/src",
    ROOT / "packages/skanllm-redactor/src",
    ROOT / "packages/skanllm-scripts/src",
):
    if source.exists():
        sys.path.insert(0, str(source))

from _common import write_json  # noqa: E402


def fake_block(text: str, label: str = "Text", y0: int = 0, y1: int = 40):
    return SimpleNamespace(
        label=label,
        bbox=[40, y0, 960, y1],
        html=f"<p>{text}</p>",
        reading_order=0,
        skipped=False,
        error=False,
        description="",
    )


def fake_page():
    return SimpleNamespace(size=(1000, 1400))


def probe_special_tokens() -> list[dict]:
    from skanllm_core.flow import _strip_special_tokens

    cases = [
        ("<|Section-Header|>", ""),
        ("&lt;|71|&gt;", ""),
        ("tekst <|71|> dalej", "tekst dalej"),
        ("<|image|>opis<|/image|>", "opis"),
        ("zwykły tekst bez tokenów", "zwykły tekst bez tokenów"),
    ]
    results = []
    for source, expected in cases:
        actual = _strip_special_tokens(source)
        results.append(
            {
                "probe": "strip_special_tokens",
                "input": source,
                "expected": expected,
                "actual": actual,
                "passed": actual == expected,
            }
        )
    return results


def probe_repeated_blocks() -> list[dict]:
    from skanllm_core.flow import _remove_repeated_blocks

    pages = [
        (fake_page(), [fake_block("THE TIMES Wednesday January 8 2025"), fake_block("Body one", y0=600, y1=640)]),
        (fake_page(), [fake_block("THE TIMES Wednesday January 9 2025"), fake_block("Body two", y0=600, y1=640)]),
    ]
    removed = _remove_repeated_blocks(pages)
    unchanged = pages[0][1][1].html if len(pages[0][1]) > 1 else ""
    different_words = [
        (fake_page(), [fake_block("Alpha weekly report")]),
        (fake_page(), [fake_block("Beta weekly report")]),
    ]
    removed_control = _remove_repeated_blocks(different_words)
    return [
        {
            "probe": "repeated_blocks_digit_collapse",
            "input": "2 strony, nagłówek różni się tylko datą (8 vs 9 stycznia)",
            "expected": 2,
            "actual": removed,
            "passed": removed == 2,
            "body_kept": "Body one" in unchanged,
        },
        {
            "probe": "repeated_blocks_no_false_positive",
            "input": "2 strony, nagłówki różnią się słowami",
            "expected": 0,
            "actual": removed_control,
            "passed": removed_control == 0,
        },
    ]


def probe_repeated_markdown() -> list[dict]:
    from skanllm_core.flow import _remove_repeated_markdown

    pages = [
        "THE TIMES Wednesday January 8 2025\n\nBody one.\n",
        "THE TIMES Wednesday January 9 2025\n\nBody two.\n",
    ]
    removed = _remove_repeated_markdown(pages)
    return [
        {
            "probe": "repeated_markdown_digit_collapse",
            "input": "2 strony markdown (LightOnOCR), nagłówek różni się tylko datą",
            "expected": 2,
            "actual": removed,
            "passed": removed == 2,
            "note": "ścieżka markdown nadal porównuje dokładny tekst",
        }
    ]


def probe_redactor_prompt() -> list[dict]:
    from skanllm_redactor import build_heading_prompt

    prompt = build_heading_prompt([{"id": 1, "text": "1. Intentional Torts"}, {"id": 2, "text": "2. Negligence"}])
    lowered = prompt.lower()
    checks = {
        "mówi o numerowanej linii": "numbered line" in lowered,
        "mówi o liście": "list" in lowered,
        "mówi o kilku liniach pod rząd": "several numbered lines" in lowered,
    }
    return [
        {
            "probe": "redactor_heading_prompt",
            "input": "build_heading_prompt([1. Intentional Torts, 2. Negligence])",
            "expected": "wszystkie 3 zdania obecne",
            "actual": ", ".join(f"{key}={value}" for key, value in checks.items()),
            "passed": all(checks.values()),
        }
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="Sprawdź poprawki pipeline'u")
    parser.add_argument("--out", type=Path, default=BENCH / "results/after-fix/FIXES_PROBE.md")
    args = parser.parse_args()

    probes = []
    for probe in (probe_special_tokens, probe_repeated_blocks, probe_repeated_markdown, probe_redactor_prompt):
        try:
            probes.extend(probe())
        except Exception as error:  # noqa: BLE001 - pokaż, która sonda padła
            probes.append({"probe": probe.__name__, "passed": False, "actual": f"{type(error).__name__}: {error}"})

    passed = sum(1 for probe in probes if probe["passed"])
    lines = [
        "# Sondy poprawek (commit f0c7dca)",
        "",
        f"Wynik: **{passed}/{len(probes)}** sond zaliczonych.",
        "",
        "| sonda | oczekiwano | wynik | status |",
        "| --- | --- | --- | --- |",
    ]
    def cell(value) -> str:
        text = "" if value is None else str(value)
        return "∅" if text == "" else text.replace("|", "\\|")

    for probe in probes:
        expected = cell(probe.get("expected", ""))
        actual = cell(probe.get("actual", ""))
        status = "✓" if probe["passed"] else "✗"
        lines.append(f"| `{probe['probe']}` | {expected} | {actual} | {status} |")
    lines += ["", "## Szczegóły", ""]
    for probe in probes:
        if probe["passed"] and probe["probe"] != "repeated_markdown_digit_collapse":
            continue
        lines.append(f"### `{probe['probe']}`")
        lines.append(f"- wejście: {probe.get('input', '')}")
        if probe.get("note"):
            lines.append(f"- uwaga: {probe['note']}")
        lines.append("")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    write_json(args.out.with_suffix(".json"), {"passed": passed, "total": len(probes), "probes": probes})
    print("\n".join(lines[:12]))
    print(f"\nzapisano: {args.out}")
    return 0 if passed == len(probes) else 1


if __name__ == "__main__":
    raise SystemExit(main())

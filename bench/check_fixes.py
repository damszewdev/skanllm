#!/usr/bin/env python3
"""Probe poprawek pipeline'u (nie zastępuje benchmarku).

Sprawdza bezpośrednio funkcje, których nie da się w pełni zmierzyć na korpusie
jednostronicowym:

- `_strip_special_tokens` — tokeny w formie `<|...|>` i `&lt;|...|&gt;`,
- `_remove_repeated_blocks` — żywa pagina ze zmieniającą się datą (2 strony),
- `_remove_repeated_markdown` — ten sam przypadek dla ścieżki markdown,
- prompt redaktora — czy instrukcja o numerowanych listach trafiła do promptu,
- numerowane linie — czy `fix_document_flow` robi z nich `<ol>`, i czy blok
  oznaczony przez Suryę jako `SectionHeader`/`<h5>` nadal zostaje nagłówkiem
  (ograniczenie bez walidatora LLM).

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


def numbered_blocks(kind: str, count: int = 3) -> list:
    """Bloki numerowane w kształcie Suryi: SectionHeader/<h5> albo zwykły Text/<p>."""

    def block(text: str, order: int):
        tag = "h5" if kind == "heading" else "p"
        return SimpleNamespace(
            label="SectionHeader" if kind == "heading" else "Text",
            bbox=[100, 100 + order * 80, 600, 130 + order * 80],
            polygon=[[100, 100 + order * 80], [600, 100 + order * 80], [600, 130 + order * 80], [100, 130 + order * 80]],
            html=f"<{tag}>{text}</{tag}>",
            reading_order=order,
            page_width=1000,
            page_height=1400,
            skipped=False,
            error=False,
            description="",
            width_percent=None,
        )

    titles = ["Intentional Torts", "Negligence", "Damages"]
    return [block(f"{order + 1}. {titles[order % len(titles)]}", order) for order in range(count)]


def run_fix_flow(blocks: list):
    from skanllm_core.export import DocumentMetadata, ExportDocument
    from skanllm_core.flow import fix_document_flow
    from skanllm_core.markdown import document_to_markdown

    document = ExportDocument("page.png", [(None, blocks)], metadata=DocumentMetadata(title="probe"))
    report = fix_document_flow(document, validate_order=False)
    html = " ".join(str(getattr(block, "html", "")) for block in document.pages[0][1])
    markdown = document_to_markdown("page.png", [page_blocks for _, page_blocks in document.pages])
    return report, html, markdown


def markdown_heading_lines(markdown: str) -> list[str]:
    from _common import markdown_headings

    return [f"{'#' * level} {text}" for level, text in markdown_headings(markdown) if text != "page.png"]


def probe_numbered_lists() -> list[dict]:
    from skanllm_core.flow import _plain_list_lines

    heading_lines = _plain_list_lines(numbered_blocks("heading")[0])
    plain_lines = _plain_list_lines(numbered_blocks("plain")[0])

    plain_report, plain_html, plain_md = run_fix_flow(numbered_blocks("plain"))
    heading_report, heading_html, heading_md = run_fix_flow(numbered_blocks("heading"))
    single_report, single_html, single_md = run_fix_flow(numbered_blocks("heading", 1))
    heading_md_lines = markdown_heading_lines(heading_md)

    return [
        {
            "probe": "plain_list_lines_heading_html",
            "input": "<h5>1. Intentional Torts</h5> (kształt Suryi)",
            "expected": "None — resolver list tego nie widzi",
            "actual": heading_lines,
            "passed": heading_lines is None,
        },
        {
            "probe": "plain_list_lines_paragraph_html",
            "input": "<p>1. Intentional Torts</p>",
            "expected": "['1. Intentional Torts']",
            "actual": plain_lines,
            "passed": plain_lines == ["1. Intentional Torts"],
        },
        {
            "probe": "numbered_plain_blocks_become_ol",
            "input": "3 bloki Text/<p> numerowane",
            "expected": "0 nagłówków, <ol> w HTML",
            "actual": f"nagłówki={plain_report.headings}, ol={'<ol' in plain_html}",
            "passed": plain_report.headings == 0 and "<ol" in plain_html,
            "markdown": plain_md.strip().replace("\n", " | ")[:160],
        },
        {
            "probe": "numbered_run_three_sectionheaders",
            "input": "3 kolejne SectionHeader/<h5> numerowane, ta sama kolumna",
            "expected": "0 nagłówków w FlowReport, HTML z <ol>",
            "actual": f"nagłówki={heading_report.headings}, ol={'<ol' in heading_html}",
            "passed": heading_report.headings == 0 and "<ol" in heading_html,
        },
        {
            "probe": "numbered_run_markdown_render",
            "input": "ten sam przebieg, render Markdown",
            "expected": "≥1 linia nagłówkowa — label SectionHeader zostaje, _block_markdown dodaje ##",
            "actual": f"{len(heading_md_lines)} linii: {heading_md_lines}",
            "passed": len(heading_md_lines) >= 1,
            "expectation": "known_limit",
            "markdown": heading_md.strip().replace("\n", " | ")[:160],
            "note": "label bloku zostaje SectionHeader, a _block_markdown prefiksuje ## każdy SectionHeader bez <h*>; po scaleniu lista dostaje jeden ## na początku",
        },
        {
            "probe": "single_numbered_sectionheader_stays",
            "input": "1 blok SectionHeader/<h5> numerowany",
            "expected": "1 nagłówek (pojedynczy tytuł rozdziału zostaje)",
            "actual": f"nagłówki={single_report.headings}, ol={'<ol' in single_html}",
            "passed": single_report.headings == 1,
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
            "note": "porównanie z cyframi zamienionymi na # — luka domknięta",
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
    for probe in (
        probe_special_tokens,
        probe_repeated_blocks,
        probe_repeated_markdown,
        probe_redactor_prompt,
        probe_numbered_lists,
    ):
        try:
            probes.extend(probe())
        except Exception as error:  # noqa: BLE001 - pokaż, która sonda padła
            probes.append({"probe": probe.__name__, "passed": False, "actual": f"{type(error).__name__}: {error}"})

    fixes = [probe for probe in probes if probe.get("expectation") != "known_limit"]
    limits = [probe for probe in probes if probe.get("expectation") == "known_limit"]
    passed = sum(1 for probe in fixes if probe["passed"])
    lines = [
        "# Sondy poprawek pipeline'u",
        "",
        f"Poprawki: **{passed}/{len(fixes)}** sond zaliczonych. "
        f"Ograniczenia: **{sum(1 for probe in limits if probe['passed'])}/{len(limits)}** potwierdzone.",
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
        if probe["passed"] and probe["probe"] not in {
            "repeated_markdown_digit_collapse",
            "numbered_heading_blocks_limitation",
        }:
            continue
        lines.append(f"### `{probe['probe']}`")
        lines.append(f"- wejście: {probe.get('input', '')}")
        lines.append(f"- oczekiwano: {probe.get('expected', '')}")
        lines.append(f"- wynik: {probe.get('actual', '')}")
        if probe.get("markdown"):
            lines.append(f"- markdown: `{probe['markdown']}`")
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

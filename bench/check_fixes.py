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


def block_sequence(specs: list[tuple[str, str]]) -> list:
    """Lista bloków: (text, kind), kind in {"heading","text","equation"}."""

    blocks = []
    for order, (text, kind) in enumerate(specs):
        tag = "h5" if kind == "heading" else "p"
        blocks.append(
            SimpleNamespace(
                label="SectionHeader" if kind == "heading" else "Text",
                bbox=[100, 100 + order * 90, 700, 130 + order * 90],
                polygon=[[100, 100 + order * 90], [700, 100 + order * 90], [700, 130 + order * 90], [100, 130 + order * 90]],
                html=f"<{tag}>{text}</{tag}>",
                reading_order=order,
                page_width=1000,
                page_height=1400,
                skipped=False,
                error=False,
                description="",
                width_percent=None,
            )
        )
    return blocks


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
            "probe": "numbered_run_markdown_output",
            "input": "3 kolejne SectionHeader/<h5> numerowane, render Markdown",
            "expected": "0 linii nagłówkowych w Markdownie",
            "actual": f"{len(heading_md_lines)} linii: {heading_md_lines}",
            "passed": len(heading_md_lines) == 0,
            "markdown": heading_md.strip().replace("\n", " | ")[:160],
        },
        {
            "probe": "single_numbered_sectionheader_stays",
            "input": "1 blok SectionHeader/<h5> numerowany",
            "expected": "1 nagłówek (pojedynczy tytuł rozdziału zostaje)",
            "actual": f"nagłówki={single_report.headings}, ol={'<ol' in single_html}",
            "passed": single_report.headings == 1,
        },
    ]


def probe_numbered_intro() -> list[dict]:
    intro_blocks = block_sequence(
        [("1. Intentional Torts", "heading"), ("a. Assault", "text"), ("b. Battery", "text")]
    )
    intro_report, intro_html, intro_md = run_fix_flow(intro_blocks)
    gap_blocks = block_sequence(
        [
            ("1. Chapter One", "heading"),
            ("Body paragraph with enough words that it is clearly not a heading.", "text"),
            ("2. Chapter Two", "heading"),
        ]
    )
    gap_report, gap_html, gap_md = run_fix_flow(gap_blocks)
    return [
        {
            "probe": "numbered_intro_before_lettered_list",
            "input": "1. Intentional Torts + a. Assault + b. Battery",
            "expected": "0 nagłówków — introduktor listy jest demotowany pojedynczo",
            "actual": f"nagłówki={intro_report.headings}, md_headings={markdown_heading_lines(intro_md)}",
            "passed": intro_report.headings == 0 and not markdown_heading_lines(intro_md),
            "markdown": intro_md.strip().replace("\n", " | ")[:160],
        },
        {
            "probe": "known_gap_between_numbered_headings",
            "input": "1. Chapter One, akapit, 2. Chapter Two (nie są kolejne)",
            "expected": "2 nagłówki — reguła wymaga ≥2 KOLEJNYCH bloków",
            "actual": f"nagłówki={gap_report.headings}, html2={gap_html[-90:]!r}",
            "passed": gap_report.headings == 2,
            "expectation": "regression",
            "note": "flush() czyści run także przy len(run)<2, więc akapit kończy serię",
        },
    ]


def probe_numbered_words() -> list[dict]:
    dc_blocks = block_sequence([("DC Date Accessioned", "heading"), ("DC Date Available", "heading")])
    dc_report, dc_html, dc_md = run_fix_flow(dc_blocks)
    upper_blocks = block_sequence([("IV. EXPERIMENTS", "heading"), ("A. INTRODUCTION", "heading")])
    upper_report, upper_html, upper_md = run_fix_flow(upper_blocks)
    after_list = block_sequence(
        [("1. First Topic", "heading"), ("a. Sub Item", "text"), ("2. Second Topic", "heading")]
    )
    list_report, list_html, list_md = run_fix_flow(after_list)
    indented_blocks = [
        SimpleNamespace(
            label="SectionHeader", bbox=[100, 100, 400, 134],
            polygon=[[100, 100], [400, 100], [400, 134], [100, 134]],
            html="<h5>1. First Topic</h5>", reading_order=0,
            page_width=1000, page_height=1400, skipped=False, error=False, description="", width_percent=None,
        ),
        SimpleNamespace(
            label="ListGroup", bbox=[147, 148, 380, 300],
            polygon=[[147, 148], [380, 148], [380, 300], [147, 300]],
            html="<p>a. Sub Item One</p><p>b. Sub Item Two</p>", reading_order=1,
            page_width=1000, page_height=1400, skipped=False, error=False, description="", width_percent=None,
        ),
        SimpleNamespace(
            label="SectionHeader", bbox=[100, 314, 400, 348],
            polygon=[[100, 314], [400, 314], [400, 348], [100, 348]],
            html="<h5>2. Second Topic</h5>", reading_order=2,
            page_width=1000, page_height=1400, skipped=False, error=False, description="", width_percent=None,
        ),
    ]
    indented_report, indented_html, indented_md = run_fix_flow(indented_blocks)
    return [
        {
            "probe": "roman_words_not_demoted",
            "input": "DC Date Accessioned + DC Date Available (SectionHeader)",
            "expected": "2 nagłówki, 0 democji — DC to słowo, nie liczba rzymska",
            "actual": f"nagłówki={dc_report.headings}, demoted={getattr(dc_report, 'demoted', '?')}",
            "passed": dc_report.headings == 2,
            "expectation": "regression",
        },
        {
            "probe": "uppercase_intro_not_list_caption",
            "input": "IV. EXPERIMENTS + A. INTRODUCTION (wersaliki)",
            "expected": "IV. EXPERIMENTS zostaje nagłówkiem (mała litera wymagana dla introduktora)",
            "actual": f"nagłówki={upper_report.headings}, md={markdown_heading_lines(upper_md)}",
            "passed": any("IV. EXPERIMENTS" in line for line in markdown_heading_lines(upper_md)),
            "expectation": "regression",
        },
        {
            "probe": "number_after_lettered_list",
            "input": "1. First Topic + a. Sub Item + 2. Second Topic (ten sam x0)",
            "expected": "0 nagłówków — 2. kontynuuje listę literową",
            "actual": f"nagłówki={list_report.headings}, md={markdown_heading_lines(list_md)}",
            "passed": list_report.headings == 0,
        },
        {
            "probe": "number_after_indented_list",
            "input": "1. First Topic + wcięta lista a. (x0 147 vs 100, Δ47 px) + 2. Second Topic",
            "expected": "0 nagłówków — wcięcie 0..100 px i odstęp pionowy kwalifikują kontynuację",
            "actual": f"nagłówki={indented_report.headings}, demoted={getattr(indented_report, 'demoted', '?')}",
            "passed": indented_report.headings == 0,
        },
    ]


def probe_xycut() -> list[dict]:
    from skanllm_core.flow import _spatial_order

    def block(text: str, x0: int, y0: int, x1: int, y1: int, order: int):
        return SimpleNamespace(
            label="Text",
            bbox=[x0, y0, x1, y1],
            polygon=[[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
            html=f"<p>{text}</p>",
            reading_order=order,
            page_width=1200,
            page_height=1600,
            skipped=False,
            error=False,
            description="",
            width_percent=None,
        )

    newspaper = [
        block("A1", 80, 100, 520, 160, 2),
        block("A2", 80, 180, 520, 240, 3),
        block("B1", 640, 100, 1120, 160, 1),
        block("B2", 640, 180, 1120, 240, 4),
        block("C1", 80, 700, 1120, 760, 0),
    ]
    newspaper_order = _spatial_order(newspaper, (1200, 1600))
    newspaper_texts = [newspaper[index].html[3:-4] for index in (newspaper_order or [])]

    columns = [
        block("L1", 80, 100, 520, 160, 2),
        block("L2", 80, 180, 520, 240, 3),
        block("R1", 640, 100, 1120, 160, 0),
        block("R2", 640, 180, 1120, 240, 1),
    ]
    columns_order = _spatial_order(columns, (1200, 1600))
    columns_texts = [columns[index].html[3:-4] for index in (columns_order or [])]

    single = [
        block("S1", 100, 100, 700, 160, 2),
        block("S2", 100, 180, 700, 240, 0),
        block("S3", 100, 260, 700, 320, 1),
    ]
    single_order = _spatial_order(single, (1200, 1600))
    single_texts = [single[index].html[3:-4] for index in (single_order or [])]

    return [
        {
            "probe": "xycut_newspaper_regions",
            "input": "A1,A2 (lewa) + B1,B2 (prawa) + C1 (pełna szerokość, dół)",
            "expected": "A1, A2, B1, B2, C1 (artykuły nie przeplatają się)",
            "actual": ", ".join(newspaper_texts),
            "passed": newspaper_texts == ["A1", "A2", "B1", "B2", "C1"],
        },
        {
            "probe": "xycut_two_columns_column_major",
            "input": "L1,L2 (lewa) + R1,R2 (prawa), Surya podaje R przed L",
            "expected": "L1, L2, R1, R2",
            "actual": ", ".join(columns_texts),
            "passed": columns_texts == ["L1", "L2", "R1", "R2"],
        },
        {
            "probe": "xycut_single_column_returns_none",
            "input": "S1, S2, S3 w jednej kolumnie (brak przerwy na cięcie)",
            "expected": "None — brak kandydata, kolejność Suryi zostaje (walidator może ją poprawić)",
            "actual": "None" if single_order is None else ", ".join(single_texts),
            "passed": single_order is None,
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
        probe_numbered_intro,
        probe_numbered_words,
        probe_xycut,
    ):
        try:
            probes.extend(probe())
        except Exception as error:  # noqa: BLE001 - pokaż, która sonda padła
            probes.append({"probe": probe.__name__, "passed": False, "actual": f"{type(error).__name__}: {error}"})

    fixes = [probe for probe in probes if probe.get("expectation", "fix") == "fix"]
    limits = [probe for probe in probes if probe.get("expectation") == "known_limit"]
    regressions = [probe for probe in probes if probe.get("expectation") == "regression"]
    passed = sum(1 for probe in fixes if probe["passed"])
    lines = [
        "# Sondy poprawek pipeline'u",
        "",
        f"Poprawki: **{passed}/{len(fixes)}** sond zaliczonych. "
        f"Ograniczenia: **{sum(1 for probe in limits if probe['passed'])}/{len(limits)}** potwierdzone. "
        f"Regresje: **{sum(1 for probe in regressions if probe['passed'])}/{len(regressions)}** czystych.",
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
        if probe["passed"] and probe.get("expectation", "fix") == "fix":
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
    clean = passed == len(fixes) and all(probe["passed"] for probe in regressions)
    return 0 if clean else 1


if __name__ == "__main__":
    raise SystemExit(main())

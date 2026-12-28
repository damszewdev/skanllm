#!/usr/bin/env python3
"""Diff 1:1 OCR vs ground truth.

Metryki: CER, WER (normalizacja Unicode i białych znaków), braki/duplikaty linii,
kolejność czytania, żywa pagina w treści, poprawność nagłówków, listy i tabele.
Do tego uruchamia testy jednostkowe z OmniParseBench / olmOCR-Bench.

    .venv/bin/python bench/diff.py
    .venv/bin/python bench/diff.py --docs legal-00029-p1-d1dbe7
    .venv/bin/python bench/diff.py --json-only

Wynik: bench/results/<dataset>/<doc>/report.json + report.md
oraz zbiorczy bench/results/report.json + report.md.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
import unicodedata
from pathlib import Path

try:  # optional C++ accelerator; falls back to difflib below
    from rapidfuzz import fuzz as _rf_fuzz
except Exception:  # pragma: no cover - optional dependency
    _rf_fuzz = None

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _common import (  # noqa: E402
    CORPUS,
    RESULTS,
    ROOT,
    body_lines,
    cer,
    clean_line,
    find_fuzzy,
    fold_text,
    markdown_headings,
    normalize_text,
    normalize_unicode,
    normalize_whitespace,
    numeric_summary,
    prose_lines,
    search_text,
    sentence_join_pairs,
    strip_math,
    strip_markup,
    wer,
    write_json,
)

FURNITURE = {"header", "footer", "page_number"}
HEADING_TYPES = {"title"}
BODY_TYPES = {
    "text_block",
    "list_group",
    "reference",
    "page_footnote",
    "table_footnote",
    "figure_caption",
    "table_caption",
    "equation_caption",
    "code_txt",
}
SKIP_TYPES = {
    "abandon",
    "figure",
    "text_mask",
    "chart_mask",
    "table_mask",
    "unknown_mask",
    "organic_chemical_formula_mask",
    "need_mask",
    "algorithm_mask",
}
SEVERITY = {
    "missing_line": 3,
    "lost_table": 3,
    "lost_list": 3,
    "order_violation": 3,
    "duplicate_block": 2,
    "running_header_in_body": 2,
    "heading_missing": 2,
    "heading_false": 2,
    "heading_level_jump": 2,
    "merged_paragraph": 2,
    "split_sentence": 1,
    "table_content_missing": 2,
    "char_diff": 1,
    "extra_line": 1,
    "special_token_artefact": 2,
    "malformed_table": 1,
    "test_present_fail": 3,
    "test_order_fail": 3,
    "test_repeat_fail": 2,
    "test_absent_fail": 2,
    "test_layout_kind_fail": 2,
    "test_table_cell_fail": 3,
    "ocr_empty": 5,
}


# ------------------------------------------------------------------ ground truth


def table_text(html: str) -> str:
    if not html:
        return ""
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", html, flags=re.S | re.I)
    if not rows:
        return strip_markup(html)
    lines = []
    for row in rows:
        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, flags=re.S | re.I)
        if not cells:
            cells = [row]
        lines.append(" | ".join(normalize_whitespace(strip_markup(cell)) for cell in cells))
    return "\n".join(line for line in lines if line.strip(" |"))


def normalize_test(test: dict) -> dict:
    """olmOCR-Bench ma płaskie testy; sprowadzamy je do kształtu OmniParseBench."""
    if "test_type" in test:
        return test
    kind = test.get("type") or ""
    max_diffs = test.get("max_diffs", 0)
    if kind in {"present", "absent"}:
        return {
            **test,
            "test_type": kind,
            "args": {
                "content": {"text": test.get("text", ""), "max_diffs": max_diffs},
                "case_sensitive": test.get("case_sensitive", False),
                "first_n": test.get("first_n"),
                "last_n": test.get("last_n"),
            },
        }
    if kind == "order":
        return {
            **test,
            "test_type": "order",
            "args": {
                "before": {"text": test.get("before", ""), "max_diffs": max_diffs},
                "after": {"text": test.get("after", ""), "max_diffs": max_diffs},
            },
        }
    if kind == "table":
        return {
            **test,
            "test_type": "table_cell",
            "args": {
                "content": {"text": test.get("cell", ""), "max_diffs": max_diffs},
                "up": test.get("up"),
                "down": test.get("down"),
                "left": test.get("left"),
                "right": test.get("right"),
                "top_heading": test.get("top_heading"),
                "left_heading": test.get("left_heading"),
            },
        }
    return {**test, "test_type": kind}


def load_reference(doc_dir: Path, dataset: str, gold: dict) -> dict:
    """Ujednolicony ground truth: linie treści, nagłówki, żywa pagina, tabele, listy."""
    reference = {
        "has_text": False,
        "lines": [],
        "blocks": [],
        "paragraphs": [],
        "headings": [],
        "furniture": [],
        "tables": [],
        "lists": [],
        "tests": [],
        "attributes": {},
    }
    if dataset == "omnidocbench":
        reference["has_text"] = True
        reference["attributes"] = gold.get("page_attribute") or {}
        for block in gold.get("blocks", []):
            if block.get("ignore"):
                continue
            kind = block.get("category_type") or ""
            text = normalize_unicode(block.get("text") or "")
            html = block.get("html") or ""
            latex = block.get("latex") or ""
            if kind in SKIP_TYPES:
                continue
            if kind in FURNITURE:
                for line in text.splitlines():
                    line = clean_line(strip_math(line))
                    if line:
                        reference["furniture"].append(line)
                continue
            if kind == "table":
                table = table_text(html) or text
                if table.strip():
                    reference["tables"].append(table)
                continue
            if kind == "equation_isolated":
                continue
            if kind == "title":
                for line in text.splitlines():
                    line = clean_line(strip_math(line))
                    if line:
                        reference["headings"].append(line)
                        reference["blocks"].append({"kind": kind, "text": line})
                        reference["lines"].append(line)
                continue
            if kind == "list_group":
                items = [line for line in text.splitlines() if line.strip()]
                if not items:
                    items = [text] if text.strip() else []
                for item in items:
                    item = clean_line(strip_math(item))
                    if item:
                        reference["lists"].append(item)
                        reference["blocks"].append({"kind": kind, "text": item})
                        reference["lines"].append(item)
                continue
            if kind in BODY_TYPES and text.strip():
                lines = [clean_line(strip_math(line)) for line in text.splitlines()]
                lines = [line for line in lines if line]
                if kind != "list_group" and lines:
                    reference["paragraphs"].append(" ".join(lines))
                for line in lines:
                    reference["blocks"].append({"kind": kind, "text": line})
                    reference["lines"].append(line)
                continue
            if latex and kind not in BODY_TYPES:
                continue
        return reference

    tests = []
    if isinstance(gold.get("tests"), list):
        tests = gold["tests"]
    elif isinstance(gold, dict) and ("before" in gold or "type" in gold):
        tests = [gold]
    reference["tests"] = [normalize_test(test) for test in tests]
    reference["attributes"] = {"category": gold.get("category"), "source": gold.get("source")}
    return reference


# --------------------------------------------------------------------- helpers


def similarity_folded(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    if _rf_fuzz is not None:
        return float(_rf_fuzz.ratio(left, right)) / 100.0
    return difflib.SequenceMatcher(None, left, right, autojunk=False).ratio()


def similarity(left: str, right: str) -> float:
    return similarity_folded(fold_text(left), fold_text(right))


def strip_diacritics(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def classify_char_diff(gt: str, ocr: str) -> str:
    """Powiedz, czy różnica to diakrytyk, spacja czy zwykły błąd znaku."""
    if strip_diacritics(fold_text(gt)) == strip_diacritics(fold_text(ocr)) and fold_text(gt) != fold_text(ocr):
        return "diacritic"
    squeezed_gt = re.sub(r"[\s\-]+", "", fold_text(gt))
    squeezed_ocr = re.sub(r"[\s\-]+", "", fold_text(ocr))
    if squeezed_gt == squeezed_ocr:
        return "spacing"
    return "character"


def pair_lines(gt_lines: list[str], ocr_lines: list[str], threshold: float = 0.75):
    """Dopasuj linie GT↔OCR w obrębie bloku 'replace' z difflib."""
    folded_gt = [fold_text(line) for line in gt_lines]
    folded_ocr = [fold_text(line) for line in ocr_lines]
    matcher = difflib.SequenceMatcher(None, folded_gt, folded_ocr, autojunk=False)
    pairs: list[tuple[int | None, int | None, str]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                pairs.append((i1 + offset, j1 + offset, "equal"))
            continue
        gt_rest = list(range(i1, i2))
        ocr_rest = list(range(j1, j2))
        if tag == "replace":
            scored = []
            for gi in gt_rest:
                for oi in ocr_rest:
                    score = similarity_folded(folded_gt[gi], folded_ocr[oi])
                    if score >= threshold:
                        scored.append((score, gi, oi))
            scored.sort(reverse=True)
            used_gt, used_ocr = set(), set()
            for score, gi, oi in scored:
                if gi in used_gt or oi in used_ocr:
                    continue
                used_gt.add(gi)
                used_ocr.add(oi)
                pairs.append((gi, oi, "replace"))
            for gi in gt_rest:
                if gi not in used_gt:
                    pairs.append((gi, None, "delete"))
            for oi in ocr_rest:
                if oi not in used_ocr:
                    pairs.append((None, oi, "insert"))
        elif tag == "delete":
            for gi in gt_rest:
                pairs.append((gi, None, "delete"))
        elif tag == "insert":
            for oi in ocr_rest:
                pairs.append((None, oi, "insert"))
    return pairs


def page_positions(blocks_path: Path | None) -> dict[str, list[tuple[float, float, float, float]]]:
    """Mapa znormalizowanej treści bloku → lista bboxów względnych (x1,y1,x2,y2)."""
    if not blocks_path or not blocks_path.exists():
        return {}
    data = json.loads(blocks_path.read_text(encoding="utf-8"))
    width = data.get("width") or 1
    height = data.get("height") or 1
    positions: dict[str, list[tuple[float, float, float, float]]] = {}
    for block in data.get("blocks", []):
        bbox = block.get("bbox") or [0, 0, 0, 0]
        text = strip_markup(block.get("html") or "")
        if not text:
            continue
        coords = (bbox[0] / width, bbox[1] / height, bbox[2] / width, bbox[3] / height)
        positions.setdefault(fold_text(text)[:120], []).append(coords)
        for line in text.splitlines():
            line = normalize_whitespace(line)
            if line:
                positions.setdefault(fold_text(line)[:120], []).append(coords)
    return positions


# ----------------------------------------------------------------------- checks


def diff_reference(doc: dict, reference: dict, markdown: str, blocks_path: Path | None) -> tuple[dict, list[dict]]:
    errors: list[dict] = []
    ocr_lines = prose_lines(markdown)
    gt_lines = reference["lines"]
    gt_text = "\n".join(gt_lines)
    ocr_text = "\n".join(ocr_lines)
    raw_gt = "\n".join(gt_lines)
    raw_ocr = "\n".join(body_lines(markdown))
    metrics = {
        "cer": round(cer(gt_text, ocr_text), 4),
        "wer": round(wer(gt_text, ocr_text), 4),
        "cer_raw": round(cer(raw_gt, raw_ocr), 4),
        "wer_raw": round(wer(raw_gt, raw_ocr), 4),
        "gt_lines": len(gt_lines),
        "ocr_lines": len(ocr_lines),
        "gt_chars": len(normalize_text(gt_text)),
        "ocr_chars": len(normalize_text(ocr_text)),
    }

    counter = {"n": 0}

    def add(kind: str, detail: str, *, gt: str = "", ocr: str = "", extra: dict | None = None) -> None:
        counter["n"] += 1
        errors.append(
            {
                "id": f"{doc['dataset']}/{doc['doc']}#{counter['n']:03d}",
                "dataset": doc["dataset"],
                "doc": doc["doc"],
                "kind": kind,
                "severity": SEVERITY.get(kind, 1),
                "detail": detail,
                "gt": gt[:400],
                "ocr": ocr[:400],
                **(extra or {}),
            }
        )

    if not ocr_lines:
        add("ocr_empty", "OCR nie zwróciło żadnej linii treści")
        metrics["order_score"] = 0.0
        return metrics, errors

    folded_gt = [fold_text(line) for line in gt_lines]
    folded_ocr = [fold_text(line) for line in ocr_lines]

    def best_similarity(folded: str, others: list[str]) -> float:
        best = 0.0
        for other in others:
            score = similarity_folded(folded, other)
            if score > best:
                best = score
        return best

    # --- linie: braki, nadmiar, różnice znakowe
    pairs = pair_lines(gt_lines, ocr_lines)
    for gi, oi, tag in pairs:
        if tag == "delete":
            best = best_similarity(folded_gt[gi], folded_ocr)
            add("missing_line", f"linia GT nie występuje w OCR (najbliższa podobna {best:.2f})", gt=gt_lines[gi])
        elif tag == "insert":
            near = best_similarity(folded_ocr[oi], folded_gt)
            add("extra_line", f"linia OCR bez odpowiednika w GT (najbliższa {near:.2f})", ocr=ocr_lines[oi])
        elif tag == "replace":
            kind = classify_char_diff(gt_lines[gi], ocr_lines[oi])
            ratio = similarity_folded(folded_gt[gi], folded_ocr[oi])
            label = {
                "diacritic": "różnica tylko w diakrytykach",
                "spacing": "różnica tylko w spacjach/łącznikach",
                "character": "różnica znakowa",
            }[kind]
            add("char_diff", f"{label} (podobieństwo {ratio:.2f})", gt=gt_lines[gi], ocr=ocr_lines[oi],
                extra={"char_kind": kind})

    # --- duplikaty bloków
    seen: dict[str, int] = {}
    for key in folded_ocr:
        if len(key) < 12:
            continue
        seen[key] = seen.get(key, 0) + 1
    gt_counts: dict[str, int] = {}
    for key in folded_gt:
        gt_counts[key] = gt_counts.get(key, 0) + 1
    for key, count in seen.items():
        if count > 1 and gt_counts.get(key, 0) < count:
            sample = next(line for line, folded in zip(ocr_lines, folded_ocr) if folded == key)
            add("duplicate_block", f"linia powtórzona {count}× (GT: {gt_counts.get(key, 0)}×)", ocr=sample)

    # --- kolejność czytania: inwersje dopasowanych linii GT
    # Powtórzone linie (np. nagłówek listy dwa razy na stronie) dopasowujemy
    # w kolejności wystąpień, inaczej druga kopia zawsze wygląda jak inwersja.
    gt_positions: dict[str, list[int]] = {}
    for index, key in enumerate(folded_gt):
        gt_positions.setdefault(key, []).append(index)
    used: dict[str, int] = {}
    sequence: list[int] = []
    for key in folded_ocr:
        positions = gt_positions.get(key)
        if not positions:
            continue
        cursor = used.get(key, 0)
        if cursor < len(positions):
            sequence.append(positions[cursor])
            used[key] = cursor + 1
    inversions = 0
    violating = []
    for i in range(len(sequence)):
        for j in range(i + 1, len(sequence)):
            if sequence[i] > sequence[j]:
                inversions += 1
                if len(violating) < 5:
                    violating.append((sequence[i], sequence[j]))
    pairs_total = len(sequence) * (len(sequence) - 1) / 2 or 1
    metrics["order_score"] = round(1 - inversions / pairs_total, 4)
    for first, second in violating:
        add(
            "order_violation",
            "linia z dalszej części strony pojawia się przed wcześniejszą",
            gt=gt_lines[first],
            ocr=gt_lines[second],
        )

    # --- żywa pagina w treści
    positions = page_positions(blocks_path)
    furniture = [line for line in reference["furniture"] if len(line) > 1]
    folded_furniture = [fold_text(item) for item in furniture]
    for item, folded_item in zip(furniture, folded_furniture):
        for index, line in enumerate(ocr_lines):
            if similarity_folded(folded_item, folded_ocr[index]) < 0.9:
                continue
            coords = positions.get(fold_text(line)[:120], [])
            if coords:
                in_body = all(0.12 < box[1] and box[3] < 0.93 for box in coords)
            else:
                in_body = 1 < index < len(ocr_lines) - 2
            if in_body:
                add(
                    "running_header_in_body",
                    "tekst żywej paginy/numeru strony trafił do treści",
                    gt=item,
                    ocr=line,
                    extra={"line_index": index},
                )
                break

    # --- nagłówki
    ocr_headings = markdown_headings(markdown)
    heading_texts = [fold_text(text) for _, text in ocr_headings]
    folded_heading_set = set(heading_texts)
    for title in reference["headings"]:
        key = fold_text(title)
        if not any(similarity_folded(key, folded_text) >= 0.85 for folded_text in heading_texts):
            in_body = key in set(folded_ocr)
            add(
                "heading_missing",
                "nagłówek GT nie jest nagłówkiem w OCR"
                + (" (jest jako zwykły tekst)" if in_body else " (brak w ogóle)"),
                gt=title,
            )
    titles = [fold_text(item) for item in reference["headings"]]
    for level, text in ocr_headings:
        key = fold_text(text)
        if any(similarity_folded(key, title) >= 0.85 for title in titles):
            continue
        doubled = key in heading_texts[heading_texts.index(key) + 1 :] if heading_texts.count(key) > 1 else False
        add(
            "heading_false",
            f"nagłówek w OCR (H{level}) bez odpowiednika w GT" + (" i powtórzony" if doubled else ""),
            ocr=f"{'#' * level} {text}",
        )
    for (prev_level, prev_text), (level, text) in zip(ocr_headings, ocr_headings[1:]):
        if level - prev_level > 1:
            add(
                "heading_level_jump",
                f"przeskok poziomów H{prev_level}→H{level}",
                gt=prev_text,
                ocr=text,
            )
            break

    # --- sklejone akapity (dwa akapity GT w jednej linii OCR)
    for first, second in zip(reference["paragraphs"], reference["paragraphs"][1:]):
        glued = normalize_whitespace(f"{first} {second}")
        if len(first) < 20 or len(second) < 20 or len(glued) < 60:
            continue
        folded_glued = fold_text(glued)
        for line, folded_line in zip(ocr_lines, folded_ocr):
            if abs(len(line) - len(glued)) > max(6, len(glued) * 0.08):
                continue
            if similarity_folded(folded_line, folded_glued) >= 0.95:
                add("merged_paragraph", "dwa akapity GT sklejone w jedną linię OCR", gt=f"{first} ⏎ {second}", ocr=line)
                break

    # --- rozbite zdania (jedna linia GT rozbita na dwie linie OCR)
    heading_keys = {fold_text(text) for _, text in ocr_headings}
    for index in range(len(ocr_lines) - 1):
        if folded_ocr[index] in heading_keys or folded_ocr[index + 1] in heading_keys:
            continue  # nagłówek + akapit to struktura, nie rozbite zdanie
        joined = fold_text(normalize_whitespace(f"{ocr_lines[index]} {ocr_lines[index + 1]}"))
        for line, folded_line in zip(gt_lines, folded_gt):
            if len(line) < 30:
                continue
            if similarity_folded(joined, folded_line) >= 0.95 and similarity_folded(folded_ocr[index], folded_line) < 0.95:
                add("split_sentence", "zdanie GT rozbite na dwie linie OCR", gt=line,
                    ocr=f"{ocr_lines[index]} ⏎ {ocr_lines[index + 1]}")
                break

    joined_sentences = sentence_join_pairs(gt_text, ocr_text)
    if joined_sentences:
        add("split_sentence", f"{joined_sentences} miejsce(a), gdzie OCR skleja koniec zdania z następnym", gt="", ocr="")

    # --- listy
    if reference["lists"]:
        found = 0
        for item in reference["lists"]:
            if find_fuzzy(ocr_text, item, max_diffs=2) >= 0:
                found += 1
        has_markers = any(re.match(r"^\s*(?:[-*+]|\d+[.)])\s+", line) for line in markdown.splitlines())
        if found < len(reference["lists"]) or not has_markers:
            missing = [item for item in reference["lists"] if find_fuzzy(ocr_text, item, max_diffs=2) < 0]
            add(
                "lost_list",
                f"lista: {found}/{len(reference['lists'])} pozycji obecnych, markery={'tak' if has_markers else 'nie'}",
                gt=(missing[0] if missing else reference["lists"][0]),
            )

    # --- tabele
    ocr_table_lines = [line for line in markdown.splitlines() if line.strip().startswith("|")]
    for table in reference["tables"]:
        cells = [cell.strip() for row in table.splitlines() for cell in row.split("|") if cell.strip()]
        if not cells:
            continue
        present = [cell for cell in cells if find_fuzzy(ocr_text, cell, max_diffs=2) >= 0]
        if not ocr_table_lines:
            add("lost_table", f"tabela GT ({len(cells)} komórek) nie ma odpowiednika tabelarycznego w OCR", gt=table[:300])
        elif len(present) / len(cells) < 0.7:
            add(
                "table_content_missing",
                f"tabela: {len(present)}/{len(cells)} komórek obecnych",
                gt=table[:300],
            )

    # --- artefakty modelu
    for match in re.finditer(r"<\|[^|>]{1,40}\|>", markdown):
        add("special_token_artefact", "w treści został token specjalny modelu", ocr=match.group(0))

    return metrics, errors


def check_artefacts(doc: dict, markdown: str) -> list[dict]:
    errors: list[dict] = []
    for match in re.finditer(r"<\|[^|>]{1,40}\|>", markdown):
        errors.append(
            {
                "id": f"{doc['dataset']}/{doc['doc']}#artefakt",
                "dataset": doc["dataset"],
                "doc": doc["doc"],
                "kind": "special_token_artefact",
                "severity": SEVERITY["special_token_artefact"],
                "detail": "w treści został token specjalny modelu",
                "gt": "",
                "ocr": match.group(0),
            }
        )
    lines = body_lines(markdown)
    seen: dict[str, int] = {}
    for line in lines:
        key = fold_text(line)
        if len(key) >= 12:
            seen[key] = seen.get(key, 0) + 1
    for key, count in seen.items():
        if count > 1:
            sample = next(line for line in lines if fold_text(line) == key)
            errors.append(
                {
                    "id": f"{doc['dataset']}/{doc['doc']}#duplikat",
                    "dataset": doc["dataset"],
                    "doc": doc["doc"],
                    "kind": "duplicate_block",
                    "severity": SEVERITY["duplicate_block"],
                    "detail": f"linia powtórzona {count}×",
                    "gt": "",
                    "ocr": sample,
                }
            )
    for index, raw in enumerate(markdown.splitlines()):
        stripped = raw.strip()
        if not stripped.startswith("|"):
            continue
        cells = len([cell for cell in stripped.strip("|").split("|")])
        separator = next(
            (line for line in markdown.splitlines()[index + 1 : index + 2] if line.strip().startswith("|")), ""
        )
        if separator:
            sep_cells = len([cell for cell in separator.strip().strip("|").split("|")])
            if cells != sep_cells:
                errors.append(
                    {
                        "id": f"{doc['dataset']}/{doc['doc']}#tabela{index}",
                        "dataset": doc["dataset"],
                        "doc": doc["doc"],
                        "kind": "malformed_table",
                        "severity": SEVERITY["malformed_table"],
                        "detail": f"wiersz tabeli ma {cells} komórek, separator {sep_cells}",
                        "gt": "",
                        "ocr": stripped[:200],
                    }
                )
            break
    return errors


# ------------------------------------------------------------------- test runner


def _as_int(value, default: int = 0) -> int:
    """Read integers that OmniParseBench sometimes wraps as {"value": N}."""

    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return default
    if isinstance(value, dict):
        for key in ("value", "count", "number"):
            if key in value:
                return _as_int(value[key], default)
    return default


def _needle(text: str) -> str:
    """Odetnij niedokończone ostatnie słowo — asercje sprawdzają całe słowa."""
    cleaned = clean_line(text)
    if len(cleaned) > 20 and cleaned[-1] not in ".!?,;:)]\"":
        head, _, tail = cleaned.rpartition(" ")
        if head and len(tail) < 15:
            return head
    return cleaned


def _scope(fold: str, args: dict) -> str:
    """Ogranicz wyszukiwanie do pierwszych/ostatnich N linii, jeśli test tego wymaga."""
    lines = fold.splitlines()
    first_n = args.get("first_n")
    last_n = args.get("last_n")
    if first_n:
        lines = lines[: _as_int(first_n)]
    if last_n:
        lines = lines[-_as_int(last_n) :]
    return "\n".join(lines)


def run_tests(reference: dict, markdown: str, blocks_path: Path | None) -> dict:
    tests = reference.get("tests") or []
    if not tests:
        return {"total": 0, "passed": 0, "failed": 0, "skipped": 0, "details": []}
    fold_all = fold_text(search_text(markdown))
    blocks_data = {}
    if blocks_path and blocks_path.exists():
        blocks_data = json.loads(blocks_path.read_text(encoding="utf-8"))
    result = {"total": len(tests), "passed": 0, "failed": 0, "skipped": 0, "details": []}
    for test in tests:
        kind = test.get("test_type") or test.get("type") or ""
        args = test.get("args") or {}
        identifier = test.get("id", "")
        fold = fold_all
        if kind in {"present", "absent"}:
            fold = _scope(fold_all, args)
        passed = False
        skipped = False
        reason = ""
        subject = ""
        if kind == "present":
            content = args.get("content") or {}
            snippet = content.get("text", "")
            subject = snippet
            passed = find_fuzzy(fold, fold_text(_needle(snippet)), _as_int(content.get("max_diffs"))) >= 0
            reason = "" if passed else "tekst nie znaleziony"
        elif kind == "absent":
            content = args.get("content") or {}
            snippet = content.get("text", "")
            diff_limit = _as_int(content.get("max_diffs"))
            subject = snippet
            passed = find_fuzzy(fold, fold_text(_needle(snippet)), diff_limit) < 0
            reason = "" if passed else f"tekst obecny, choć miał być nieobecny (tolerancja {diff_limit})"
        elif kind == "order":
            before = (args.get("before") or {}).get("text", "")
            after = (args.get("after") or {}).get("text", "")
            subject = f"{before} → {after}"
            before_pos = find_fuzzy(fold, fold_text(_needle(before)), _as_int((args.get("before") or {}).get("max_diffs")))
            after_pos = find_fuzzy(fold, fold_text(_needle(after)), _as_int((args.get("after") or {}).get("max_diffs")))
            passed = before_pos >= 0 and after_pos >= 0 and before_pos < after_pos
            if passed:
                reason = ""
            elif before_pos < 0 and after_pos < 0:
                reason = "brak obu fragmentów w OCR"
            else:
                reason = f"kolejność: before={before_pos}, after={after_pos}"
        elif kind == "repeat":
            content = args.get("content") or {}
            snippet = fold_text(clean_line(content.get("text", "")))
            expected = _as_int(content.get("count") or args.get("count") or 1, 1)
            actual = fold.count(snippet) if snippet else 0
            passed = actual == expected
            reason = "" if passed else f"wystąpień {actual}, oczekiwano {expected}"
        elif kind == "layout_kind":
            content = args.get("content") or {}
            expected = (test.get("settings") or {}).get("kind", "")
            snippet = content.get("text", "")
            subject = f"{expected}: {snippet}"
            place = content.get("place") or []
            if not blocks_data.get("blocks"):
                skipped = True
                reason = "brak blocks.json (tryb CLI) — test pominięty"
            else:
                label = ""
                if place:
                    x1, y1, x2, y2 = place[0]
                    width = blocks_data.get("width") or 1
                    height = blocks_data.get("height") or 1
                    best = None
                    for block in blocks_data["blocks"]:
                        bbox = block.get("bbox") or [0, 0, 0, 0]
                        cx = (bbox[0] + bbox[2]) / 2 / width
                        cy = (bbox[1] + bbox[3]) / 2 / height
                        if x1 <= cx <= x2 and y1 <= cy <= y2:
                            best = block
                            break
                    if best is None:
                        # punkt nie trafił w środek bloku — bierzemy najbliższy blok
                        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
                        ranked = []
                        for block in blocks_data["blocks"]:
                            bbox = block.get("bbox") or [0, 0, 0, 0]
                            bx = (bbox[0] + bbox[2]) / 2 / width
                            by = (bbox[1] + bbox[3]) / 2 / height
                            ranked.append(((bx - cx) ** 2 + (by - cy) ** 2, block))
                        if ranked:
                            best = min(ranked, key=lambda item: item[0])[1]
                    label = (best or {}).get("label", "")
                normalized = label.lower()
                if expected == "heading":
                    passed = normalized in {"sectionheader", "title"}
                elif expected == "table":
                    passed = normalized == "table"
                else:
                    passed = normalized in {"text", "textblock", "listgroup", "list"} or (
                        not label
                        and find_fuzzy(fold, fold_text(_needle(snippet)), int(content.get("max_diffs") or 0)) >= 0
                    )
                reason = "" if passed else f"blok {label!r} zamiast {expected!r}"
        elif kind == "table_cell":
            content = args.get("content") or {}
            cell = _needle(content.get("text", ""))
            subject = content.get("text", "")
            diff_limit = _as_int(content.get("max_diffs"))
            cell_pos = find_fuzzy(fold, fold_text(cell), diff_limit)
            if cell_pos < 0:
                reason = "komórka nie znaleziona"
            else:
                lines = fold.splitlines()
                cell_line = fold.count("\n", 0, cell_pos)
                neighbours = {key: args.get(key) for key in ("up", "down", "left", "right") if args.get(key)}
                passed = True
                for direction, value in neighbours.items():
                    other = find_fuzzy(fold, fold_text(_needle(str(value))), diff_limit)
                    if other < 0:
                        continue
                    other_line = fold.count("\n", 0, other)
                    if abs(other_line - cell_line) > 1:
                        continue  # nie da się potwierdzić sąsiedztwa w tekście ciągłym
                    if direction in {"left", "right"} and other_line == cell_line:
                        wrong = (direction == "left" and other > cell_pos) or (direction == "right" and other < cell_pos)
                    else:
                        wrong = (direction == "up" and other_line > cell_line) or (
                            direction == "down" and other_line < cell_line
                        )
                    if wrong:
                        passed = False
                        reason = f"sąsiad {direction}={value!r} po niewłaściwej stronie komórki"
                        break
        else:
            skipped = True
            reason = f"nieobsługiwany typ testu {kind!r}"
        if skipped:
            result["skipped"] += 1
        elif passed:
            result["passed"] += 1
        else:
            result["failed"] += 1
        result["details"].append(
            {
                "id": identifier,
                "type": kind,
                "passed": passed,
                "skipped": skipped,
                "reason": reason,
                "text": subject,
                "missing": kind == "order" and "brak obu" in reason,
                "tags": test.get("tags", []),
            }
        )
    return result


def summarize_tests_by_type(details) -> dict[str, dict]:
    """Group test details by ``test_type``/``type`` with result counts."""
    grouped: dict[str, dict] = {}
    for detail in details or []:
        if not isinstance(detail, dict):
            continue
        kind = str(detail.get("test_type") or detail.get("type") or "unknown")
        bucket = grouped.setdefault(kind, {"total": 0, "passed": 0, "failed": 0, "skipped": 0})
        bucket["total"] += 1
        if detail.get("skipped"):
            bucket["skipped"] += 1
        elif detail.get("passed"):
            bucket["passed"] += 1
        else:
            bucket["failed"] += 1
    return _finalize_tests_by_type(grouped)


def _merge_tests_by_type(target: dict[str, dict], source: dict | None) -> None:
    for kind, stats in (source or {}).items():
        if not isinstance(stats, dict):
            continue
        bucket = target.setdefault(kind, {"total": 0, "passed": 0, "failed": 0, "skipped": 0})
        for key in ("total", "passed", "failed", "skipped"):
            bucket[key] += int(stats.get(key) or 0)


def _finalize_tests_by_type(grouped: dict[str, dict]) -> dict[str, dict]:
    result = {}
    for kind, stats in sorted(grouped.items()):
        total = int(stats.get("total") or 0)
        passed = int(stats.get("passed") or 0)
        result[kind] = {
            "total": total,
            "passed": passed,
            "failed": int(stats.get("failed") or 0),
            "skipped": int(stats.get("skipped") or 0),
            "pass_rate": round(passed / total, 4) if total else None,
        }
    return result


def tests_to_errors(doc: dict, tests: dict) -> list[dict]:
    errors = []
    for detail in tests["details"]:
        if detail["passed"] or detail.get("skipped"):
            continue
        kind = {
            "present": "test_present_fail",
            "order": "test_present_fail" if detail.get("missing") else "test_order_fail",
            "repeat": "test_repeat_fail",
            "layout_kind": "test_layout_kind_fail",
            "table_cell": "test_table_cell_fail",
            "absent": "test_absent_fail",
        }.get(detail["type"], "test_present_fail")
        errors.append(
            {
                "id": f"{doc['dataset']}/{doc['doc']}#test{len(errors) + 1:02d}",
                "dataset": doc["dataset"],
                "doc": doc["doc"],
                "kind": kind,
                "severity": SEVERITY.get(kind, 2),
                "detail": f"{detail['type']}: {detail['reason']}",
                "gt": (detail.get("text") or detail["id"])[:400],
                "ocr": "",
                "test": detail,
            }
        )
    return errors


# ------------------------------------------------------------------------ report


def analyse_document(
    doc_dir: Path,
    results_dir: Path = RESULTS,
    markdown_name: str = "ocr.md",
    blocks_name: str = "blocks.json",
) -> dict | None:
    dataset = doc_dir.parent.name
    meta_path = doc_dir / "meta.json"
    if not meta_path.exists():
        return None
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    result_dir = results_dir / dataset / doc_dir.name
    run_path = result_dir / "run.json"
    ocr_path = result_dir / markdown_name
    if not ocr_path.exists():
        return {
            "dataset": dataset,
            "doc": doc_dir.name,
            "chunk": meta.get("chunk", ""),
            "error": f"brak {markdown_name} — uruchom bench/run_baseline.py albo bench/replay.py",
            "meta": meta,
        }
    run = json.loads(run_path.read_text(encoding="utf-8")) if run_path.exists() else {}
    markdown = ocr_path.read_text(encoding="utf-8")
    gold = json.loads((doc_dir / "gold.json").read_text(encoding="utf-8"))
    reference = load_reference(doc_dir, dataset, gold)
    doc = {"dataset": dataset, "doc": doc_dir.name}
    blocks_path = result_dir / blocks_name

    errors: list[dict] = []
    metrics: dict = {"cer": None, "wer": None, "order_score": None}
    if reference["has_text"]:
        metrics, line_errors = diff_reference(doc, reference, markdown, blocks_path)
        errors.extend(line_errors)
    errors.extend(check_artefacts(doc, markdown))
    tests = run_tests(reference, markdown, blocks_path)
    tests_by_type = summarize_tests_by_type(tests.get("details"))
    errors.extend(tests_to_errors(doc, tests))

    metrics["headings_ocr"] = len(markdown_headings(markdown))
    metrics["headings_gt"] = len(reference["headings"])
    metrics["tables_gt"] = len(reference["tables"])
    metrics["lists_gt"] = len(reference["lists"])
    metrics["errors"] = len(errors)
    metrics["error_score"] = round(sum(error["severity"] for error in errors), 2)

    return {
        "dataset": dataset,
        "doc": doc_dir.name,
        "chunk": meta.get("chunk", ""),
        "page": meta.get("source_path"),
        "attributes": meta.get("page_attribute") or reference["attributes"],
        "engine": run.get("engine", "?"),
        "elapsed_s": run.get("elapsed_s"),
        "has_reference_text": reference["has_text"],
        "metrics": metrics,
        "tests": {key: tests[key] for key in ("total", "passed", "failed", "skipped")},
        "tests_by_type": tests_by_type,
        "errors": errors,
    }


def write_doc_report(report: dict, results_dir: Path = RESULTS) -> None:
    out_dir = results_dir / report["dataset"] / report["doc"]
    write_json(out_dir / "report.json", report)
    lines = [f"# {report['dataset']}/{report['doc']}", ""]
    if "error" in report:
        lines.append(f"**Błąd:** {report['error']}")
        (out_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return
    metrics = report["metrics"]
    lines += [
        f"- strona: `{report.get('page')}`",
        f"- silnik: **{report['engine']}**, czas: {report.get('elapsed_s')} s",
        f"- CER: **{metrics['cer'] if metrics['cer'] is not None else '—'}**, "
        f"WER: **{metrics['wer'] if metrics['wer'] is not None else '—'}**, "
        f"kolejność: **{metrics['order_score'] if metrics['order_score'] is not None else '—'}**",
        f"- linie GT/OCR: {metrics.get('gt_lines', '—')}/{metrics.get('ocr_lines', '—')}",
        f"- nagłówki GT/OCR: {metrics['headings_gt']}/{metrics['headings_ocr']}",
        f"- testy: {report['tests']['passed']}/{report['tests']['total']} zaliczone"
        + (f" ({report['tests']['skipped']} pominiętych)" if report['tests'].get("skipped") else ""),
        f"- błędy: {len(report['errors'])} (waga {metrics['error_score']})",
    ]
    test_types = report.get("tests_by_type") or {}
    if test_types:
        lines += [
            "",
            "## Testy według typu",
            "",
            "| typ | razem | zaliczone | niezaliczone | pominięte |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
        for kind, stats in test_types.items():
            lines.append(
                f"| {kind} | {stats['total']} | {stats['passed']} | {stats['failed']} | {stats['skipped']} |"
            )
    lines += ["", "## Błędy", ""]
    if not report["errors"]:
        lines.append("Brak wykrytych błędów.")
    for error in sorted(report["errors"], key=lambda item: -item["severity"]):
        lines.append(f"- **{error['kind']}** (waga {error['severity']}): {error['detail']}")
        if error.get("gt"):
            lines.append(f"  - GT: `{error['gt']}`")
        if error.get("ocr"):
            lines.append(f"  - OCR: `{error['ocr']}`")
    (out_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _new_aggregate_bucket() -> dict:
    return {
        "docs": 0,
        "cer": [],
        "wer": [],
        "tests": 0,
        "tests_passed": 0,
        "tests_failed": 0,
        "tests_skipped": 0,
        "errors": 0,
        "error_scores": [],
        "tests_by_type": {},
    }


def _accumulate_aggregate_bucket(bucket: dict, report: dict) -> None:
    bucket["docs"] += 1
    if "error" in report:
        return
    metrics = report.get("metrics") or {}
    if metrics.get("cer") is not None:
        bucket["cer"].append(metrics["cer"])
    if metrics.get("wer") is not None:
        bucket["wer"].append(metrics["wer"])
    if metrics.get("error_score") is not None:
        bucket["error_scores"].append(metrics["error_score"])
    tests = report.get("tests") or {}
    total = int(tests.get("total") or 0)
    passed = int(tests.get("passed") or 0)
    skipped = int(tests.get("skipped") or 0)
    failed = tests.get("failed")
    failed = int(failed) if failed is not None else max(total - passed - skipped, 0)
    bucket["tests"] += total
    bucket["tests_passed"] += passed
    bucket["tests_failed"] += failed
    bucket["tests_skipped"] += skipped
    bucket["errors"] += len(report.get("errors") or [])
    tests_by_type = report.get("tests_by_type")
    if not tests_by_type:
        tests_by_type = summarize_tests_by_type(tests.get("details"))
    if not tests_by_type and total:
        tests_by_type = {
            "unknown": {"total": total, "passed": passed, "failed": failed, "skipped": skipped}
        }
    _merge_tests_by_type(bucket["tests_by_type"], tests_by_type)


def _rounded(value, digits: int = 4):
    return round(value, digits) if value is not None else None


def _summarize_aggregate_bucket(bucket: dict) -> dict:
    cer = numeric_summary(bucket["cer"])
    wer = numeric_summary(bucket["wer"])
    error_scores = numeric_summary(bucket["error_scores"])
    total = bucket["tests"]
    rate = _rounded(bucket["tests_passed"] / total) if total else None
    return {
        "docs": bucket["docs"],
        "cer": _rounded(cer["mean"]),
        "wer": _rounded(wer["mean"]),
        "cer_median": _rounded(cer["median"]),
        "cer_stdev": _rounded(cer["stdev"]),
        "wer_median": _rounded(wer["median"]),
        "wer_stdev": _rounded(wer["stdev"]),
        "tests": total,
        "tests_passed": bucket["tests_passed"],
        "tests_failed": bucket["tests_failed"],
        "tests_skipped": bucket["tests_skipped"],
        "tests_rate": rate,
        "tests_pass_rate": rate,
        "tests_pass_percent": _rounded(rate * 100, 2) if rate is not None else None,
        "errors": bucket["errors"],
        "error_score_total": round(sum(bucket["error_scores"]), 2) if bucket["error_scores"] else None,
        "error_score_mean": _rounded(error_scores["mean"]),
        "error_score_median": _rounded(error_scores["median"]),
        "error_score_stdev": _rounded(error_scores["stdev"]),
        "tests_by_type": _finalize_tests_by_type(bucket["tests_by_type"]),
    }


def aggregate(reports: list[dict], model: str = "datalab-to/surya-ocr-2.5-gguf") -> dict:
    ok = [report for report in reports if "error" not in report and report.get("has_reference_text")]
    per_dataset: dict[str, dict] = {}
    chunks: dict[str, dict] = {}
    by_kind: dict[str, int] = {}
    all_tests_by_type: dict[str, dict] = {}
    for report in reports:
        dataset_bucket = per_dataset.setdefault(report["dataset"], _new_aggregate_bucket())
        _accumulate_aggregate_bucket(dataset_bucket, report)
        chunk = str(report.get("chunk") or (report.get("meta") or {}).get("chunk") or "")
        if chunk:
            chunk_bucket = chunks.setdefault(chunk, _new_aggregate_bucket())
            _accumulate_aggregate_bucket(chunk_bucket, report)
        for error in report.get("errors") or []:
            by_kind[error["kind"]] = by_kind.get(error["kind"], 0) + 1
        if "error" not in report:
            tests = report.get("tests") or {}
            tests_by_type = report.get("tests_by_type")
            if not tests_by_type:
                tests_by_type = summarize_tests_by_type(tests.get("details"))
            if not tests_by_type and int(tests.get("total") or 0):
                total = int(tests.get("total") or 0)
                passed = int(tests.get("passed") or 0)
                skipped = int(tests.get("skipped") or 0)
                failed = tests.get("failed")
                tests_by_type = {
                    "unknown": {
                        "total": total,
                        "passed": passed,
                        "failed": int(failed) if failed is not None else max(total - passed - skipped, 0),
                        "skipped": skipped,
                    }
                }
            _merge_tests_by_type(all_tests_by_type, tests_by_type)

    cers = [report["metrics"]["cer"] for report in ok]
    wers = [report["metrics"]["wer"] for report in ok]
    error_scores = [
        report["metrics"]["error_score"]
        for report in reports
        if "error" not in report and (report.get("metrics") or {}).get("error_score") is not None
    ]
    cer_summary = numeric_summary(cers)
    wer_summary = numeric_summary(wers)
    error_summary = numeric_summary(error_scores)
    all_tests_by_type = _finalize_tests_by_type(all_tests_by_type)
    tests_total = sum(item["total"] for item in all_tests_by_type.values())
    tests_passed = sum(item["passed"] for item in all_tests_by_type.values())
    tests_failed = sum(item["failed"] for item in all_tests_by_type.values())
    tests_skipped = sum(item["skipped"] for item in all_tests_by_type.values())
    tests_rate = round(tests_passed / tests_total, 4) if tests_total else None
    return {
        "generated_at": __import__("time").strftime("%Y-%m-%dT%H:%M:%S"),
        "model": model,
        "docs": len(reports),
        "docs_with_reference": len(ok),
        "mean_cer": _rounded(cer_summary["mean"]),
        "median_cer": _rounded(cer_summary["median"]),
        "cer_stdev": _rounded(cer_summary["stdev"]),
        "mean_wer": _rounded(wer_summary["mean"]),
        "median_wer": _rounded(wer_summary["median"]),
        "wer_stdev": _rounded(wer_summary["stdev"]),
        "tests": tests_total,
        "tests_passed": tests_passed,
        "tests_failed": tests_failed,
        "tests_skipped": tests_skipped,
        "tests_rate": tests_rate,
        "tests_pass_rate": tests_rate,
        "tests_pass_percent": round(tests_rate * 100, 2) if tests_rate is not None else None,
        "tests_by_type": all_tests_by_type,
        "errors": sum(len(report.get("errors") or []) for report in reports),
        "error_score_total": round(sum(error_scores), 2) if error_scores else None,
        "error_score_mean": _rounded(error_summary["mean"]),
        "error_score_median": _rounded(error_summary["median"]),
        "error_score_stdev": _rounded(error_summary["stdev"]),
        "datasets": {name: _summarize_aggregate_bucket(bucket) for name, bucket in per_dataset.items()},
        "chunks": {name: _summarize_aggregate_bucket(bucket) for name, bucket in chunks.items()},
        "errors_by_kind": dict(sorted(by_kind.items(), key=lambda item: -item[1])),
        "reports": reports,
    }


def write_aggregate(data: dict, results_dir: Path = RESULTS) -> None:
    write_json(results_dir / "report.json", data)
    lines = [
        "# Baseline OCR — raport zbiorczy",
        "",
        f"Model: `{data['model']}`  ·  dokumentów: {data['docs']}  ·  ze złotym tekstem: {data['docs_with_reference']}",
        "",
        f"**CER**: {data['mean_cer']} (mediana {data['median_cer']})  ·  "
        f"**WER**: {data['mean_wer']} (mediana {data['median_wer']})",
        "",
        "| dataset | strony | CER | WER | testy | błędy |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, bucket in data["datasets"].items():
        tests = f"{bucket['tests_passed']}/{bucket['tests']}" if bucket["tests"] else "—"
        lines.append(
            f"| {name} | {bucket['docs']} | {bucket['cer'] if bucket['cer'] is not None else '—'} | "
            f"{bucket['wer'] if bucket['wer'] is not None else '—'} | {tests} | {bucket['errors']} |"
        )
    if data.get("chunks"):
        lines += ["", "| chunk | strony | CER | WER | testy | błędy |", "| --- | ---: | ---: | ---: | ---: | ---: |"]
        for name, bucket in data["chunks"].items():
            tests = f"{bucket['tests_passed']}/{bucket['tests']}" if bucket["tests"] else "—"
            lines.append(
                f"| {name} | {bucket['docs']} | {bucket['cer'] if bucket['cer'] is not None else '—'} | "
                f"{bucket['wer'] if bucket['wer'] is not None else '—'} | {tests} | {bucket['errors']} |"
            )
    lines += ["", "| strona | CER | WER | kolejność | testy | błędy |", "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for report in data["reports"]:
        if "error" in report:
            lines.append(f"| {report['dataset']}/{report['doc']} | — | — | — | — | błąd OCR |")
            continue
        metrics = report["metrics"]
        tests = f"{report['tests']['passed']}/{report['tests']['total']}"
        lines.append(
            f"| {report['dataset']}/{report['doc']} | {metrics['cer']} | {metrics['wer']} | "
            f"{metrics['order_score']} | {tests} | {metrics['errors']} |"
        )
    if data.get("tests_by_type"):
        lines += [
            "",
            "## Testy według typu",
            "",
            "| typ | razem | zaliczone | niezaliczone | pominięte | skuteczność |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for kind, stats in data["tests_by_type"].items():
            rate = stats.get("pass_rate")
            rate_text = f"{rate * 100:.1f}%" if rate is not None else "—"
            lines.append(
                f"| {kind} | {stats['total']} | {stats['passed']} | {stats['failed']} | "
                f"{stats['skipped']} | {rate_text} |"
            )
    lines += ["", "## Błędy według rodzaju", ""]
    for kind, count in data["errors_by_kind"].items():
        lines.append(f"- `{kind}`: {count}")
    (results_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def chunk_matches(chunk: str, selected: list[str]) -> bool:
    """Match a chunk id against comma-separated prefixes/exact ids."""
    if not selected:
        return True
    chunk = str(chunk or "")
    return any(chunk == item or chunk.startswith(item) for item in selected)


def main() -> int:
    parser = argparse.ArgumentParser(description="Porównaj OCR z ground truth")
    parser.add_argument("--datasets", default="", help="lista datasetów, domyślnie wszystkie")
    parser.add_argument("--docs", default="", help="lista dokumentów, domyślnie wszystkie")
    parser.add_argument("--chunks", default="", help="lista chunków (dokładne lub prefiksy), domyślnie wszystkie")
    parser.add_argument("--json-only", action="store_true", help="nie pisz raportów Markdown")
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=RESULTS,
        help="katalog wyników OCR, np. bench/results/after-fix",
    )
    parser.add_argument(
        "--corpus",
        type=Path,
        default=CORPUS,
        help="katalog korpusu z meta.json i gold.json (domyślnie bench/corpus)",
    )
    parser.add_argument(
        "--model",
        default="datalab-to/surya-ocr-2.5-gguf",
        help="nazwa modelu zapisywana w raporcie zbiorczym",
    )
    parser.add_argument(
        "--markdown",
        default="ocr.md",
        help="nazwa pliku z treścią w katalogu wyniku (dla replay: replay.md)",
    )
    parser.add_argument(
        "--blocks",
        default="blocks.json",
        help="nazwa pliku z blokami (dla replay: replay.blocks.json)",
    )
    args = parser.parse_args()

    results_dir = args.results_dir
    if not (results_dir / "omni_parse_bench").exists() and not any(results_dir.glob("*/*/ocr.md")):
        # --results-dir może być podany względnie; sprawdź też wariant od root repo
        alt = (ROOT / results_dir) if not results_dir.is_absolute() else results_dir
        if any(alt.glob("*/*/ocr.md")):
            results_dir = alt

    datasets = [name.strip() for name in args.datasets.split(",") if name.strip()]
    docs = [name.strip() for name in args.docs.split(",") if name.strip()]
    chunks = [name.strip() for name in args.chunks.split(",") if name.strip()]

    reports = []
    for meta in sorted(args.corpus.glob("*/*/meta.json")):
        doc_dir = meta.parent
        dataset = doc_dir.parent.name
        if dataset.startswith("_"):
            continue
        if datasets and dataset not in datasets:
            continue
        if docs and doc_dir.name not in docs:
            continue
        if chunks:
            meta_data = json.loads(meta.read_text(encoding="utf-8"))
            if not chunk_matches(meta_data.get("chunk", ""), chunks):
                continue
        report = analyse_document(doc_dir, results_dir, args.markdown, args.blocks)
        if report is None:
            continue
        reports.append(report)
        if not args.json_only:
            write_doc_report(report, results_dir)
        status = "błąd" if "error" in report else f"CER {report['metrics']['cer']}"
        print(f"{dataset}/{doc_dir.name}: {status}")

    if not reports:
        print("brak wyników OCR — uruchom bench/run_baseline.py", file=sys.stderr)
        return 2
    data = aggregate(reports, args.model)
    write_json(results_dir / "report.json", data)
    if not args.json_only:
        write_aggregate(data, results_dir)
        print(f"\nraport: {results_dir / 'report.md'}")
    else:
        print(f"\nraport: {results_dir / 'report.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

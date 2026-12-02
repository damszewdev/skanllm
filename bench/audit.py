#!/usr/bin/env python3
"""Audyt kategorii `extra_text` przed/po: co zniknęło, co zostało i dlaczego.

Dla każdej linii, która po fix flow nadal jest nadmiarowa, dopasowuje blok z
`replay.blocks.json` (etykieta, bbox), sprawdza położenie względem krawędzi strony
i pokrycie z figurą z ground truth. Dzięki temu widać, czy reguła żywej paginy
nie zadziałała, czy linia w ogóle nie jest żywą paginą (np. etykieta infografiki).

    .venv/bin/python bench/audit.py
    .venv/bin/python bench/audit.py --before bench/results/report.json \
        --after bench/results/after-fix/report.json \
        --out bench/results/after-fix/EXTRA_TEXT_AUDIT.md
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _common import RESULTS, clean_line, find_fuzzy, strip_markup, strip_math  # noqa: E402

EDGE_LABELS = {"pageheader", "pagefooter", "pagenumber", "header", "footer"}
FIGURE_TYPES = {"figure", "chart_mask", "figure_caption", "figure_footnote", "table", "table_mask"}
PLACEHOLDER = re.compile(r"^\[(?:obraz|image|ilustracja|figure|rycina)\]$", re.IGNORECASE)
MATHISH = re.compile(r"[\\^_{}]{2,}")


def extra_text(report: dict) -> list[dict]:
    found = []
    for doc in report.get("reports", []):
        for error in doc.get("errors", []):
            if error["kind"] == "extra_line":
                found.append(
                    {
                        "dataset": doc["dataset"],
                        "doc": doc["doc"],
                        "text": error.get("ocr") or "",
                    }
                )
    return found


def block_text(block: dict) -> str:
    return clean_line(strip_markup(block.get("html") or ""))


def locate(blocks: dict, line: str) -> dict | None:
    needle = clean_line(line)
    if not needle:
        return None
    best = None
    for block in blocks.get("blocks", []):
        text = block_text(block)
        if not text:
            continue
        if text == needle or needle in text or text in needle:
            score = abs(len(text) - len(needle))
            if best is None or score < best[0]:
                best = (score, block)
    return best[1] if best else None


def gt_texts(doc_dir: Path) -> list[str]:
    gold_path = doc_dir / "gold.json"
    if not gold_path.exists():
        return []
    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    texts = []
    for block in gold.get("blocks", []):
        text = clean_line(strip_math(block.get("text") or ""))
        if text and block.get("category_type") not in {"figure", "table"}:
            texts.append(text)
    return texts


def gt_figure_boxes(doc_dir: Path) -> list[list[float]]:
    gold_path = doc_dir / "gold.json"
    if not gold_path.exists():
        return []
    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    boxes = []
    for block in gold.get("blocks", []):
        if block.get("category_type") not in FIGURE_TYPES:
            continue
        poly = block.get("poly") or []
        if len(poly) >= 4:
            if isinstance(poly[0], (list, tuple)):
                xs = [point[0] for point in poly]
                ys = [point[1] for point in poly]
            else:  # płaska lista x0,y0,x1,y1,…
                xs = list(poly[0::2])
                ys = list(poly[1::2])
            boxes.append([min(xs), min(ys), max(xs), max(ys)])
    return boxes


def inside(box: list[float], outer: list[float], padding: float = 8) -> bool:
    cx = (box[0] + box[2]) / 2
    cy = (box[1] + box[3]) / 2
    return (
        outer[0] - padding <= cx <= outer[2] + padding
        and outer[1] - padding <= cy <= outer[3] + padding
    )


def explain(item: dict, after_dir: Path, corpus_dir: Path) -> dict:
    dataset, doc = item["dataset"], item["doc"]
    result_dir = after_dir / dataset / doc
    blocks_path = result_dir / "replay.blocks.json"
    doc_dir = corpus_dir / dataset / doc
    note = {"edge": None, "label": "", "bbox": None, "y_center": None, "reason": ""}

    if PLACEHOLDER.match(item["text"].strip()):
        note["reason"] = "placeholder obrazu — marker, nie treść (diff liczy go jako nadmiar)"
        return note
    if MATHISH.search(item["text"]):
        note["reason"] = "resztka wzoru/LaTeX-a, nie żywa pagina"
        return note

    gt_lines = gt_texts(doc_dir)
    needle = clean_line(item["text"])
    if any(needle and (needle in line or line in needle) for line in gt_lines):
        note["reason"] = (
            "treść obecna w GT, ale diff widzi ją jako nadmiar, bo GT ma inną kolejność "
            "czytania na tej stronie (kategoria column_order, nie żywa pagina)"
        )
        return note
    if not blocks_path.exists():
        note["reason"] = "brak replay.blocks.json — nie da się ustalić bloku"
        return note

    payload = json.loads(blocks_path.read_text(encoding="utf-8"))
    block = locate(payload, item["text"])
    if block is None:
        note["reason"] = "linia powstała ze scalenia bloków — nie odpowiada jednemu bboxowi"
        return note

    height = payload.get("height") or 1
    bbox = [float(value) for value in block.get("bbox") or [0, 0, 0, 0]]
    edge = bbox[1] < height * 0.12 or bbox[3] > height * 0.88
    note.update({"label": block.get("label", ""), "bbox": [round(value) for value in bbox], "edge": edge})
    note["y_center"] = round((bbox[1] + bbox[3]) / 2 / height, 3)

    if block.get("label", "").lower() in EDGE_LABELS:
        note["reason"] = "etykieta krawędziowa — reguła powinna usunąć; sprawdź scalanie bloków"
        return note

    boxes = gt_figure_boxes(doc_dir)
    if any(inside(bbox, box) for box in boxes):
        note["reason"] = "etykieta figury/infografiki — GT nie ma jej w linach treści"
        return note

    if not edge:
        note["reason"] = (
            f"blok nie leży przy krawędzi (y={note['y_center']:.2f} wysokości, próg 0,12/0,88) — "
            "reguła żywej paginy go nie obejmuje"
        )
        return note

    note["reason"] = (
        "przy krawędzi, ale dokument ma 1 stronę: brak drugiego wystąpienia "
        "(klucz z cyframi→# nadal wymaga ≥2 stron), etykieta nie jest PageHeader/Footer"
    )
    return note


def main() -> int:
    parser = argparse.ArgumentParser(description="Audyt extra_text przed/po")
    parser.add_argument("--before", type=Path, default=RESULTS / "report.json")
    parser.add_argument("--after", type=Path, default=RESULTS / "after-fix/report.json")
    parser.add_argument("--after-dir", type=Path, default=RESULTS / "after-fix")
    parser.add_argument("--corpus", type=Path, default=RESULTS.parent / "corpus")
    parser.add_argument("--out", type=Path, default=RESULTS / "after-fix/EXTRA_TEXT_AUDIT.md")
    args = parser.parse_args()

    before = extra_text(json.loads(args.before.read_text(encoding="utf-8")))
    after = extra_text(json.loads(args.after.read_text(encoding="utf-8")))
    key = lambda item: (item["doc"], clean_line(item["text"]))  # noqa: E731
    before_keys = {key(item) for item in before}
    after_keys = {key(item) for item in after}
    survived = [item for item in after if key(item) in before_keys]
    new = [item for item in after if key(item) not in before_keys]

    after_text: dict[str, str] = {}
    for item in before:
        if item["doc"] in after_text:
            continue
        path = args.after_dir / item["dataset"] / item["doc"] / "replay.md"
        after_text[item["doc"]] = path.read_text(encoding="utf-8") if path.exists() else ""

    gone, reflowed = [], []
    for item in before:
        if key(item) in after_keys:
            continue
        text = after_text.get(item["doc"], "")
        (gone if find_fuzzy(text, item["text"], 2) < 0 else reflowed).append(item)

    explained = [(item, explain(item, args.after_dir, args.corpus)) for item in survived]

    lines = [
        "# Audyt `extra_text` przed/po (replay)",
        "",
        f"- przed: **{len(before)}**, po: **{len(after)}**, zniknęło z treści: **{len(gone)}**, "
        f"przepływ (scalenie/reflow): **{len(reflowed)}**, przetrwałe: **{len(survived)}**, nowe: **{len(new)}**",
        "",
        "## Zniknęło z treści (żywa pagina, numer strony, nagłówek działu)",
        "",
    ]
    for item in gone:
        lines.append(f"- `{item['doc']}`: {item['text'][:120]}")
    lines += ["", "## Reflow: linia zniknęła jako osobna, ale treść jest w scalonej linii", ""]
    for item in reflowed:
        lines.append(f"- `{item['doc']}`: {item['text'][:120]}")
    lines += ["", "## Przetrwałe — dlaczego", "", "| dokument | linia | etykieta | bbox | y | powód |",
              "| --- | --- | --- | --- | ---: | --- |"]
    for item, note in explained:
        bbox = note.get("bbox") or "—"
        lines.append(
            f"| `{item['doc']}` | {item['text'][:60].replace('|', chr(92) + '|')} | {note.get('label') or '—'} | "
            f"{bbox} | {note.get('y_center') if note.get('y_center') is not None else '—'} | {note['reason']} |"
        )
    if new:
        lines += ["", "## Nowe (po fix flow)", ""]
        for item in new:
            lines.append(f"- `{item['doc']}`: {item['text'][:120]}")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\nzapisano: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

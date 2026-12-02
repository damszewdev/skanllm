#!/usr/bin/env python3
"""Prototyp XY-cut dla `_spatial_order` — walidacja planu na realnych blokach.

Nie jest częścią pipeline'u: liczy kolejność bloków proponowanym algorytmem
i porównuje ją z ground truth (OmniDocBench) oraz z obecną kolejnością Suryi.
Wynik trafia do `COLUMN_ORDER_PLAN.md` jako zmierzona oczekiwana poprawa.

    .venv/bin/python bench/xycut_prototype.py
    .venv/bin/python bench/xycut_prototype.py --docs tables-0147a2fc,columns-083a6ecb
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _common import RESULTS, clean_line, strip_markup  # noqa: E402

FURNITURE = {"pageheader", "pagefooter", "pagenumber", "header", "footer"}
GAP_RATIO = 0.015  # próg przerwy: 1,5% mediany szerokości bloku tekstowego
MIN_GAP_PX = 6.0
MIN_COVERAGE = 0.55
SPANNING_WIDTH = 1.25  # blok szerszy niż 1.25 × mediana = spanning (tytuł/ramka)
MAX_DEPTH = 12


def text_of(block: dict) -> str:
    return clean_line(strip_markup(block.get("html") or ""))


def bbox(block: dict) -> list[float]:
    return [float(value) for value in block.get("bbox") or [0, 0, 0, 0]]


def label_of(block: dict) -> str:
    return str(block.get("label") or "").lower()


def is_furniture(block: dict) -> bool:
    return label_of(block) in FURNITURE


def is_spanning(block: dict, median_width: float) -> bool:
    box = bbox(block)
    return (box[2] - box[0]) > SPANNING_WIDTH * median_width


def gaps(intervals: list[tuple[float, float]]) -> list[tuple[float, float, float]]:
    merged: list[list[float]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1] + 0.5:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(merged[i][1], merged[i + 1][0], merged[i + 1][0] - merged[i][1]) for i in range(len(merged) - 1)]


def candidate_cuts(items: list[int], blocks: list[dict], median_width: float) -> list[tuple]:
    boxes = [bbox(blocks[index]) for index in items]
    min_gap = max(MIN_GAP_PX, GAP_RATIO * median_width)
    height = max(box[3] for box in boxes) - min(box[1] for box in boxes) or 1.0
    width = max(box[2] for box in boxes) - min(box[0] for box in boxes) or 1.0
    found = []

    for start, end, gap in gaps([(box[0], box[2]) for box in boxes]):
        if gap < min_gap:
            continue
        first = [index for index, box in zip(items, boxes) if box[2] <= start + 0.5]
        second = [index for index, box in zip(items, boxes) if box[0] >= end - 0.5]
        if not first or not second:
            continue
        span_first = max(box[3] for index in first for box in [bbox(blocks[index])]) - min(
            box[1] for index in first for box in [bbox(blocks[index])]
        )
        span_second = max(box[3] for index in second for box in [bbox(blocks[index])]) - min(
            box[1] for index in second for box in [bbox(blocks[index])]
        )
        share = min(1.0, min(span_first, span_second) / height)
        if share >= MIN_COVERAGE:
            found.append((gap * share, "x", start, end, first, second))

    for start, end, gap in gaps([(box[1], box[3]) for box in boxes]):
        if gap < min_gap:
            continue
        first = [index for index, box in zip(items, boxes) if box[3] <= start + 0.5]
        second = [index for index, box in zip(items, boxes) if box[1] >= end - 0.5]
        if not first or not second:
            continue
        span_first = max(bbox(blocks[index])[2] for index in first) - min(bbox(blocks[index])[0] for index in first)
        span_second = max(bbox(blocks[index])[2] for index in second) - min(bbox(blocks[index])[0] for index in second)
        share = min(1.0, min(span_first, span_second) / width)
        if share >= MIN_COVERAGE:
            found.append((gap * share, "y", start, end, first, second))

    return found


def cut(items: list[int], blocks: list[dict], median_width: float, depth: int = 0) -> list[int]:
    if len(items) <= 1 or depth > MAX_DEPTH:
        return sorted(items, key=lambda index: (bbox(blocks[index])[1], bbox(blocks[index])[0]))

    content = [index for index in items if text_of(blocks[index]) and not is_furniture(blocks[index])]
    cut_blocks = [index for index in content if not is_spanning(blocks[index], median_width)]
    spanning = [index for index in items if index not in cut_blocks]
    if len(cut_blocks) < 2:
        return sorted(items, key=lambda index: (bbox(blocks[index])[1], bbox(blocks[index])[0]))

    candidates = candidate_cuts(cut_blocks, blocks, median_width)
    if not candidates:
        return sorted(items, key=lambda index: (bbox(blocks[index])[1], bbox(blocks[index])[0]))

    candidates.sort(key=lambda item: (-item[0], item[1] != "x"))
    _, axis, start, end, first, second = candidates[0]

    glue = []
    for index in spanning:
        box = bbox(blocks[index])
        if axis == "x":
            if box[2] <= start + 0.5:
                first.append(index)
            elif box[0] >= end - 0.5:
                second.append(index)
            else:
                glue.append(index)
        else:
            if box[3] <= start + 0.5:
                first.append(index)
            elif box[1] >= end - 0.5:
                second.append(index)
            else:
                glue.append(index)

    first_order = cut(first, blocks, median_width, depth + 1)
    second_order = cut(second, blocks, median_width, depth + 1)

    # Glue (blok przecinający to cięcie) wchodzi w miejscu y względem dzieci,
    # ale dzieci pozostają zwartymi jednostkami (A przed B, B przed C).
    pending = sorted(glue, key=lambda item: (bbox(blocks[item])[1], bbox(blocks[item])[0]))
    result: list[int] = []
    for order in (first_order, second_order):
        if not order:
            continue
        top = min(bbox(blocks[index])[1] for index in order)
        while pending and bbox(blocks[pending[0]])[1] <= top:
            result.append(pending.pop(0))
        result.extend(order)
    result.extend(pending)
    return result


def gt_order(doc_dir: Path) -> dict[str, int]:
    gold_path = doc_dir / "gold.json"
    if not gold_path.exists():
        return {}
    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    mapping = {}
    for block in gold.get("blocks", []):
        if block.get("order") is None or block.get("category_type") in FURNITURE:
            continue
        text = clean_line(block.get("text") or "")
        if text:
            mapping.setdefault(text.casefold(), int(block["order"]))
    return mapping


def match(text: str, mapping: dict[str, int]) -> int | None:
    key = text.casefold()
    if not key:
        return None
    if key in mapping:
        return mapping[key]
    for gt_text, order in mapping.items():
        if len(key) > 20 and (key in gt_text or gt_text in key):
            return order
    return None


def inversions(sequence: list[int]) -> int:
    return sum(1 for i in range(len(sequence)) for j in range(i + 1, len(sequence)) if sequence[i] > sequence[j])


def order_score(sequence: list[int]) -> float:
    pairs = len(sequence) * (len(sequence) - 1) / 2 or 1
    return 1 - inversions(sequence) / pairs


def evaluate(doc_dir: Path, corpus_dir: Path) -> dict | None:
    blocks_path = doc_dir / "blocks.json"
    if not blocks_path.exists():
        return None
    payload = json.loads(blocks_path.read_text(encoding="utf-8"))
    blocks = payload.get("blocks") or []
    mapping = gt_order(corpus_dir / doc_dir.parent.name / doc_dir.name)
    if not mapping:
        return None

    widths = sorted(bbox(block)[2] - bbox(block)[0] for block in blocks if text_of(block)) or [100.0]
    median_width = widths[len(widths) // 2]

    current = sorted(range(len(blocks)), key=lambda index: blocks[index].get("reading_order", index))
    proposed = cut(list(range(len(blocks))), blocks, median_width)

    def score(order: list[int]) -> dict:
        sequence = [
            value
            for index in order
            if not is_furniture(blocks[index])
            for value in [match(text_of(blocks[index]), mapping)]
            if value is not None
        ]
        return {"matched": len(sequence), "order_score": round(order_score(sequence), 4), "inversions": inversions(sequence)}

    return {
        "doc": doc_dir.name,
        "blocks": len(blocks),
        "median_text_width": round(median_width, 1),
        "min_gap_px": round(max(MIN_GAP_PX, GAP_RATIO * median_width), 1),
        "current": score(current),
        "proposed": score(proposed),
        "proposed_sequence": [
            (label_of(blocks[index]), [round(value) for value in bbox(blocks[index])], text_of(blocks[index])[:50])
            for index in proposed
            if not is_furniture(blocks[index]) and text_of(blocks[index])
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Prototyp XY-cut")
    parser.add_argument("--results-dir", type=Path, default=RESULTS)
    parser.add_argument("--corpus", type=Path, default=RESULTS.parent / "corpus")
    parser.add_argument("--docs", default="")
    args = parser.parse_args()

    docs = [name.strip() for name in args.docs.split(",") if name.strip()]
    reports = []
    for blocks_path in sorted(args.results_dir.glob("*/*/blocks.json")):
        doc_dir = blocks_path.parent
        if docs and doc_dir.name not in docs:
            continue
        report = evaluate(doc_dir, args.corpus)
        if report is None:
            continue
        reports.append(report)
        print(
            f"{report['doc']}: order_score {report['current']['order_score']} → "
            f"{report['proposed']['order_score']} (inwersje {report['current']['inversions']} → "
            f"{report['proposed']['inversions']}, min_gap {report['min_gap_px']} px)"
        )
        for label, box, text in report["proposed_sequence"][:10]:
            print(f"   {label:13} {box} {text!r}")

    out = RESULTS / "XYCUT_PROTOTYPE.json"
    out.write_text(json.dumps(reports, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nzapisano: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Audyt nagłówków: co zniknęło/ doszło między dwoma przebiegami.

Porównuje listy nagłówków z Markdownu (baseline `ocr.md` vs `replay.md`), a dla
każdej zmiany pokazuje blok źródłowy (label, bbox, html) i typ w ground truth
(jeśli dataset go ma). Pozwala odróżnić prawdziwe nagłówki od zdemotowanych
elementów listy.

    .venv/bin/python bench/audit_headings.py \
        --before bench/results --before-name ocr.md \
        --after bench/results/after-fix4 --after-name replay.md \
        --out bench/results/after-fix4/HEADING_AUDIT.md
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _common import RESULTS, clean_line, markdown_headings, strip_markup  # noqa: E402


def headings(path: Path) -> list[str]:
    return [
        text
        for _, text in markdown_headings(path.read_text(encoding="utf-8"))
        if text not in {"page", "page.png", "page.jpg"}
    ]


def find_block(blocks_path: Path, text: str) -> dict | None:
    if not blocks_path.exists():
        return None
    payload = json.loads(blocks_path.read_text(encoding="utf-8"))
    needle = clean_line(strip_markup(text)).casefold()
    for block in payload.get("blocks", []):
        candidate = clean_line(strip_markup(block.get("html") or "")).casefold()
        if needle and (candidate == needle or needle in candidate or candidate in needle):
            return block
    return None


def gt_kind(doc_dir: Path, text: str) -> str:
    gold_path = doc_dir / "gold.json"
    if not gold_path.exists():
        return "brak GT"
    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    needle = clean_line(text).casefold()
    kinds = [
        block.get("category_type")
        for block in gold.get("blocks", [])
        if needle and clean_line(block.get("text") or "").casefold() == needle
    ]
    return ", ".join(kind for kind in kinds if kind) if kinds else "brak w GT"


def main() -> int:
    parser = argparse.ArgumentParser(description="Audyt zmian nagłówków")
    parser.add_argument("--before", type=Path, default=RESULTS)
    parser.add_argument("--before-name", default="ocr.md")
    parser.add_argument("--after", type=Path, default=RESULTS / "after-fix4")
    parser.add_argument("--after-name", default="replay.md")
    parser.add_argument("--corpus", type=Path, default=RESULTS.parent / "corpus")
    parser.add_argument("--out", type=Path, default=RESULTS / "after-fix4/HEADING_AUDIT.md")
    args = parser.parse_args()

    rows = []
    for md in sorted(args.before.glob("*/*/ocr.md")):
        rel = md.parent.relative_to(args.before)
        if rel.parts[0].startswith("after"):
            continue
        after_path = args.after / rel / args.after_name
        if not after_path.exists():
            continue
        old, new = headings(md), headings(after_path)
        if old == new:
            continue
        removed = [text for text in old if text not in new]
        added = [text for text in new if text not in old]
        rows.append({"doc": f"{rel}", "removed": removed, "added": added})

    lines = [
        "# Audyt nagłówków",
        "",
        f"Przed: `{args.before}/{args.before_name}`  ·  po: `{args.after}/{args.after_name}`",
        "",
    ]
    if not rows:
        lines.append("Brak zmian w listach nagłówków.")
    for row in rows:
        lines += [f"## {row['doc']}", ""]
        if not row["removed"] and not row["added"]:
            lines += ["- tylko kolejność nagłówków się zmieniła (bez ubytków)", ""]
        for text in row["removed"]:
            block = find_block(args.before / row["doc"] / "blocks.json", text)
            label = (block or {}).get("label", "—")
            bbox = [round(value) for value in (block or {}).get("bbox", [])] or "—"
            html = re.sub(r"\s+", " ", (block or {}).get("html", ""))[:90]
            lines.append(
                f"- **zniknął**: {text}  ·  label `{label}` · bbox `{bbox}` · GT: {gt_kind(args.corpus / row['doc'], text)}"
            )
            if html:
                lines.append(f"  - html: `{html}`")
        for text in row["added"]:
            lines.append(f"- **doszedł**: {text}")
        lines.append("")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"zapisano: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

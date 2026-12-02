#!/usr/bin/env python3
"""Replay post-processingu: fix flow bez OCR.

Pętla benchmarku jest replay-based: OCR robimy **raz** na korpus (wynik w
`bench/results/<dataset>/<doc>/{ocr.md,blocks.json}`), a każdą zmianę w `flow.py`,
`markdown.py` czy promptach redaktora mierzymy przez ponowne przetworzenie tych
samych bloków. Serwer OCR nie jest dotykany — ten skrypt nie importuje
`_ocr_uploads`, nie woła ramalama i nie potrzebuje modelu.

Dla każdego dokumentu:

1. wczytuje `blocks.json` (`{width, height, blocks: [{label, bbox, html, …}]}`),
2. odtwarza `ExportDocument` z jedną stroną `(None, blocks)`, ustawia
   `page_width`/`page_height` i `polygon` z `bbox`, gdy brakuje,
3. przepuszcza dokument przez `skanllm_core.flow.fix_document_flow`,
4. zapisuje `replay.md` (treść po fix flow, tym samym konwerterem co baseline),
   `replay.blocks.json` (bloki po fix flow) i `replay.flow.json` (liczniki FlowReport).

    .venv/bin/python bench/replay.py                       # → bench/results/after-fix/
    .venv/bin/python bench/replay.py --docs legal-00029-p1-d1dbe7
    .venv/bin/python bench/replay.py --out-dir bench/results/after-fix-v2

Potem: `bench/diff.py --results-dir bench/results/after-fix --markdown replay.md`.
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from dataclasses import dataclass, field
from pathlib import Path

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

from _common import RESULTS, write_json  # noqa: E402


@dataclass
class ReplayBlock:
    """Minimalny blok zgodny z tym, czego oczekuje fix flow (atrybuty, nie dict)."""

    label: str
    bbox: list[float]
    html: str
    reading_order: int = 0
    polygon: list[list[float]] = field(default_factory=list)
    page_width: int | None = None
    page_height: int | None = None
    skipped: bool = False
    error: bool = False
    description: str = ""
    width_percent: float | None = None
    crop: bytes | None = None


def polygon_from_bbox(bbox: list[float]) -> list[list[float]]:
    x0, y0, x1, y1 = bbox
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def replay_blocks(payload: dict) -> list[ReplayBlock]:
    width = payload.get("width") or 1
    height = payload.get("height") or 1
    blocks = []
    for raw in payload.get("blocks", []):
        bbox = [float(value) for value in (raw.get("bbox") or [0, 0, 0, 0])]
        polygon = raw.get("polygon") or polygon_from_bbox(bbox)
        blocks.append(
            ReplayBlock(
                label=str(raw.get("label") or ""),
                bbox=bbox,
                html=str(raw.get("html") or ""),
                reading_order=int(raw.get("reading_order") or 0),
                polygon=polygon,
                page_width=width,
                page_height=height,
                skipped=bool(raw.get("skipped")),
                error=bool(raw.get("error")),
                description=str(raw.get("description") or ""),
                width_percent=raw.get("width_percent"),
            )
        )
    return blocks


def blocks_payload(document) -> dict:
    """Bloki po fix flow, bez syntetycznego placeholdera spisu treści."""
    width = height = None
    blocks = []
    for image, page_blocks in document.pages:
        if image is not None:
            width, height = image.size
        for block in page_blocks:
            if str(getattr(block, "label", "")).lower() == "tocplaceholder":
                continue  # syntetyczny placeholder TOC z fix flow, nie treść OCR
            if width is None:
                width = getattr(block, "page_width", None)
                height = getattr(block, "page_height", None)
            blocks.append(
                {
                    "label": str(getattr(block, "label", "") or ""),
                    "bbox": list(getattr(block, "bbox", []) or []),
                    "reading_order": getattr(block, "reading_order", 0),
                    "html": str(getattr(block, "html", "") or ""),
                    "skipped": bool(getattr(block, "skipped", False)),
                    "error": bool(getattr(block, "error", False)),
                }
            )
    return {"width": width or 1, "height": height or 1, "blocks": blocks}


def markdown_for(document) -> str:
    from skanllm_core.markdown import document_to_markdown

    text = document_to_markdown(document.name, [blocks for _, blocks in document.pages])
    return "\n".join(text.splitlines()[1:]).strip() + "\n"  # bez H1 z nazwą pliku


def process_document(doc_dir: Path, out_dir: Path) -> dict:
    from skanllm_core.export import DocumentMetadata, ExportDocument
    from skanllm_core.flow import document_markdown, fix_document_flow

    blocks_path = doc_dir / "blocks.json"
    if not blocks_path.exists():
        return {"doc": doc_dir.name, "dataset": doc_dir.parent.name, "skipped": "brak blocks.json"}

    payload = json.loads(blocks_path.read_text(encoding="utf-8"))
    if not payload.get("blocks"):
        return {"doc": doc_dir.name, "dataset": doc_dir.parent.name, "skipped": "puste blocks.json"}

    document = ExportDocument(
        name=(doc_dir / "page.png").name,
        pages=[(None, replay_blocks(payload))],
        layout=True,
        metadata=DocumentMetadata(title=doc_dir.name),
    )
    report = fix_document_flow(document, validate_order=True)

    out_dir.mkdir(parents=True, exist_ok=True)
    replay_md = markdown_for(document)
    (out_dir / "replay.md").write_text(replay_md, encoding="utf-8")
    (out_dir / "replay_export.md").write_text(document_markdown(document), encoding="utf-8")
    write_json(out_dir / "replay.blocks.json", blocks_payload(document))
    flow = {
        "repeated_removed": report.repeated_removed,
        "blocks_merged": report.blocks_merged,
        "pages_reordered": report.pages_reordered,
        "headings": report.headings,
        "scanned_toc_removed": report.scanned_toc_removed,
        "dialogue_unlisted": report.dialogue_unlisted,
        "demoted": getattr(report, "demoted", 0),
        "model_requests": report.model_requests,
    }
    write_json(out_dir / "replay.flow.json", flow)

    baseline = doc_dir / "ocr.md"
    changed = None
    if baseline.exists():
        changed = baseline.read_text(encoding="utf-8").strip() != replay_md.strip()
    return {
        "doc": doc_dir.name,
        "dataset": doc_dir.parent.name,
        "chars": len(replay_md),
        "blocks": len(document.pages[0][1]),
        "changed_vs_baseline": changed,
        "flow": flow,
    }


def iter_docs(results_dir: Path, datasets: list[str], docs: list[str]) -> list[Path]:
    found = []
    directories = {path.parent for pattern in ("*/*/ocr.md", "*/*/blocks.json") for path in results_dir.glob(pattern)}
    for doc_dir in sorted(directories):
        dataset = doc_dir.parent.name
        if dataset.startswith("_") or dataset.startswith("after"):
            continue
        if datasets and dataset not in datasets:
            continue
        if docs and doc_dir.name not in docs:
            continue
        found.append(doc_dir)
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description="Post-processing bez OCR (replay)")
    parser.add_argument("--results-dir", type=Path, default=RESULTS, help="źródło blocks.json")
    parser.add_argument("--out-dir", type=Path, default=RESULTS / "after-fix", help="miejsce na replay.*")
    parser.add_argument("--datasets", default="")
    parser.add_argument("--docs", default="")
    args = parser.parse_args()

    datasets = [name.strip() for name in args.datasets.split(",") if name.strip()]
    docs = [name.strip() for name in args.docs.split(",") if name.strip()]
    targets = iter_docs(args.results_dir, datasets, docs)
    if not targets:
        print(f"brak blocks.json w {args.results_dir} — najpierw zrób OCR (bench/run_baseline.py)", file=sys.stderr)
        return 2

    summary = []
    skipped = 0
    for doc_dir in targets:
        target = args.out_dir / doc_dir.parent.name / doc_dir.name
        try:
            result = process_document(doc_dir, target)
        except Exception as error:  # noqa: BLE001 - jeden dokument nie może zabić pętli
            print(f"ERROR {doc_dir.parent.name}/{doc_dir.name}: {type(error).__name__}: {error}", file=sys.stderr)
            traceback.print_exc()
            summary.append({"dataset": doc_dir.parent.name, "doc": doc_dir.name, "error": str(error)})
            continue
        if result.get("skipped"):
            print(f"SKIP {doc_dir.parent.name}/{doc_dir.name}: {result['skipped']}")
            skipped += 1
            continue
        summary.append(result)
        flow = result["flow"]
        print(
            f"{result['dataset']}/{result['doc']}: {result['chars']} znaków, "
            f"powtórzenia -{flow['repeated_removed']}, scalone {flow['blocks_merged']}, "
            f"nagłówki {flow['headings']}"
            + ("  [zmiana vs baseline]" if result.get("changed_vs_baseline") else "")
        )

    write_json(args.out_dir / "replay-summary.json", {"documents": summary, "skipped": skipped})
    print(f"\nreplay: {len(summary)} dokumentów, pominięte: {skipped} → {args.out_dir}")
    return 0 if not any(document.get("error") for document in summary) else 1


if __name__ == "__main__":
    raise SystemExit(main())

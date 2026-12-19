"""Uruchamia OCR przez pipeline aplikacji z fix flow (bez CLI).

CLI (`skanllm ocr`) robi surowy OCR i zapisuje Markdown — omija
`fix_document_flow`. Ten helper woła `skanllm_core.pipeline._ocr_uploads`
z `fix_flow=True`, czyli dokładnie tę ścieżkę, którą przechodzi web/desktop,
i zapisuje:

- `ocr.md` — treść po fix flow, wyrenderowana tym samym konwerterem co CLI
  (`document_to_markdown`), bez generowanego spisu treści (to artefakt eksportu),
- `blocks.json` — bloki po fix flow (etykiety, bbox, kolejność),
- `pipeline_export.md` — pełny eksport pipeline'u (z TOC), do wglądu,
- `flow.json` — liczniki FlowReport (usunięte powtórzenia, scalone bloki, nagłówki).

Flow jest scripts-only (`flow_qwen=False`): redaktor AI nie jest uruchamiany,
więc nie zatrzymujemy serwera OCR i nie ładujemy drugiego modelu.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from pathlib import Path

BENCH = Path(__file__).resolve().parent
ROOT = BENCH.parent
for source in (
    ROOT / "packages/skanllm-core/src",
    ROOT / "packages/skanllm-cli/src",
    ROOT / "packages/skanllm-redactor/src",
    ROOT / "packages/skanllm-scripts/src",
):
    if source.exists():
        sys.path.insert(0, str(source))


def blocks_payload(document) -> dict:
    pages = []
    width = height = None
    for image, blocks in document.pages:
        if image is not None:
            width, height = image.size
        else:
            for block in blocks:
                if getattr(block, "page_width", None) and getattr(block, "page_height", None):
                    width, height = block.page_width, block.page_height
                    break
        for block in blocks:
            pages.append(
                {
                    "label": str(getattr(block, "label", "") or ""),
                    "bbox": list(getattr(block, "bbox", []) or []),
                    "reading_order": getattr(block, "reading_order", 0),
                    "html": str(getattr(block, "html", "") or ""),
                    "skipped": bool(getattr(block, "skipped", False)),
                    "error": bool(getattr(block, "error", False)),
                }
            )
    return {"width": width or 1, "height": height or 1, "blocks": pages}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("page")
    parser.add_argument("--out", required=True)
    parser.add_argument("--url", default="http://127.0.0.1:18080/v1")
    parser.add_argument("--parallel", type=int, default=2)
    parser.add_argument("--dpi", type=int, default=192)
    args = parser.parse_args()

    page = Path(args.page)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    from skanllm_core.config import RunConfig
    from skanllm_core.flow import document_markdown
    from skanllm_core.markdown import document_to_markdown
    from skanllm_core.pipeline import _ocr_uploads

    captured: dict = {}
    events: list[dict] = []

    started = time.time()
    try:
        payload = _ocr_uploads(
            RunConfig(
                ocr_url=args.url,
                parallel=args.parallel,
                dpi=args.dpi,
                filename=page.stem,
                fix_flow=True,
                flow_qwen=False,
                webp_images=False,
                keep_ocr_formats=False,
            ),
            [(page.name, page.read_bytes())],
            retain_exports=lambda documents: captured.setdefault("exports", documents),
            progress=events.append,
        )
    except Exception as error:  # noqa: BLE001 - raportujemy każdy błąd pipeline'u
        print(json.dumps({"ok": False, "error": f"{type(error).__name__}: {error}"}))
        traceback.print_exc()
        return 2

    if not payload.get("ok") and payload.get("errors"):
        print(json.dumps({"ok": False, "error": "; ".join(payload["errors"])[:500]}))
        return 2

    documents = captured.get("exports") or []
    if not documents:
        print(json.dumps({"ok": False, "error": "pipeline nie zwrócił dokumentu"}))
        return 2
    document = documents[0]

    # Treść po fix flow, bez H1 z nazwą pliku i bez generowanego spisu treści.
    markdown = document_to_markdown(document.name, [blocks for _, blocks in document.pages])
    markdown = "\n".join(markdown.splitlines()[1:]).strip() + "\n"
    (out / "ocr.md").write_text(markdown, encoding="utf-8")
    (out / "blocks.json").write_text(
        json.dumps(blocks_payload(document), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out / "pipeline_export.md").write_text(document_markdown(document), encoding="utf-8")

    flow_done = next((event for event in reversed(events) if event.get("type") == "flow-done"), {})
    (out / "flow.json").write_text(json.dumps(flow_done, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        json.dumps(
            {
                "ok": True,
                "chars": len(markdown),
                "blocks": len([block for _, blocks in document.pages for block in blocks]),
                "elapsed_s": round(time.time() - started, 2),
                "flow": {key: value for key, value in flow_done.items() if key != "type"},
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

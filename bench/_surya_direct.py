"""Fallback: uruchamia Suryę bezpośrednio przeciw serwerowi Ramalama.

Wywoływany przez run_baseline.py, gdy publiczne CLI nie jest dostępne (np. w trakcie
refaktoru pakietów). Zapisuje ocr.md, blocks.json i page.json w katalogu wyniku.

Nie jest to drugi pipeline: korzysta z tego samego `surya` RecognitionPredictor
i tego samego konwertera Markdown co aplikacja, jeśli pakiet jest importowalny.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

SURYA_ALIAS = "datalab-to/surya-ocr-2.5-gguf"


def configure(url: str, parallel: int) -> None:
    base = url.rstrip("/")
    base = base if base.endswith("/v1") else f"{base}/v1"
    os.environ.update(
        {
            "SURYA_INFERENCE_BACKEND": "llamacpp",
            "SURYA_INFERENCE_URL": base,
            "SURYA_MODEL_CHECKPOINT": SURYA_ALIAS,
            "SURYA_INFERENCE_PARALLEL": str(parallel),
            "DISABLE_TQDM": "true",
            "SURYA_INFERENCE_LOGPROBS": "false",
        }
    )
    from surya.settings import settings

    settings.SURYA_INFERENCE_BACKEND = "llamacpp"
    settings.SURYA_INFERENCE_URL = base
    settings.SURYA_MODEL_CHECKPOINT = SURYA_ALIAS
    settings.SURYA_INFERENCE_PARALLEL = parallel
    settings.DISABLE_TQDM = True


def block_markdown(block) -> str:
    try:
        from skanllm_core.markdown import blocks_to_markdown

        return blocks_to_markdown([block])
    except Exception:
        from markdownify import markdownify

        html = (block.html or "").strip()
        if not html:
            return ""
        text = markdownify(html, heading_style="ATX", bullets="-").strip()
        if block.label == "SectionHeader" and not text.lstrip().startswith("#"):
            return f"## {text}" if text else ""
        return text


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("page")
    parser.add_argument("--out", required=True)
    parser.add_argument("--url", default="http://127.0.0.1:18080/v1")
    parser.add_argument("--parallel", type=int, default=2)
    args = parser.parse_args()

    configure(args.url, args.parallel)

    from surya.inference import SuryaInferenceManager
    from surya.input.load import load_from_file
    from surya.recognition import RecognitionPredictor

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    started = time.time()
    images, _ = load_from_file(args.page, dpi=192)
    if not images:
        print(json.dumps({"ok": False, "error": "brak stron w obrazie"}))
        return 2

    manager = SuryaInferenceManager()
    recognizer = RecognitionPredictor(manager)
    results = recognizer(images, full_page=True)
    elapsed = round(time.time() - started, 2)

    page = images[0]
    blocks = []
    for result in results:
        for block in sorted(result.blocks, key=lambda item: getattr(item, "reading_order", 0)):
            blocks.append(
                {
                    "label": getattr(block, "label", ""),
                    "bbox": list(getattr(block, "bbox", []) or []),
                    "reading_order": getattr(block, "reading_order", 0),
                    "html": getattr(block, "html", ""),
                    "skipped": bool(getattr(block, "skipped", False)),
                    "error": bool(getattr(block, "error", False)),
                }
            )

    parts = []
    for block in blocks:
        if block["skipped"] or block["error"]:
            continue
        text = block_markdown(_BlockView(block))
        if text:
            parts.append(text)
    markdown = "\n\n".join(parts).strip() + "\n"

    (out / "ocr.md").write_text(markdown, encoding="utf-8")
    (out / "blocks.json").write_text(
        json.dumps({"width": page.width, "height": page.height, "blocks": blocks}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps({"ok": True, "blocks": len(blocks), "elapsed_s": elapsed, "width": page.width, "height": page.height}))
    return 0


class _BlockView:
    """Minimal duck-typed block for skanllm_core.markdown.blocks_to_markdown."""

    def __init__(self, data: dict):
        self.label = data["label"]
        self.bbox = data["bbox"]
        self.reading_order = data["reading_order"]
        self.html = data["html"]
        self.skipped = data["skipped"]
        self.error = data["error"]
        self.description = ""


if __name__ == "__main__":
    raise SystemExit(main())

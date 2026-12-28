"""Run one OCR engine over the whole benchmark corpus in a single process.

The model/runtime is opened once, then each page is passed through the same
adapter contract used by the desktop/CLI pipeline. Results are written per page
as raw ``ocr.md``, optional ``blocks.json`` and ``run.json`` so ``bench/diff.py``
can score them against the corpus ground truth.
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

from _common import CORPUS, write_json  # noqa: E402


def raw_markdown(document) -> str:
    if getattr(document, "markdown_pages", None) is not None:
        pages = [str(page).strip() for page in document.markdown_pages if str(page).strip()]
        return "\n\n".join(pages).strip() + "\n"
    from skanllm_core.markdown import document_to_markdown

    markdown = document_to_markdown(document.name, [blocks for _, blocks in document.pages])
    return "\n".join(markdown.splitlines()[1:]).strip() + "\n"


def blocks_payload(document, page_path: Path) -> dict | None:
    pages = list(getattr(document, "pages", None) or [])
    blocks = []
    width = height = None
    for image, page_blocks in pages:
        if image is not None:
            width, height = image.size
        for block in page_blocks:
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
                    "description": str(getattr(block, "description", "") or ""),
                }
            )
    if not blocks:
        return None
    if width is None or height is None:
        try:
            from PIL import Image

            with Image.open(page_path) as image:
                width, height = image.size
        except OSError:
            width, height = 1, 1
    return {"width": width or 1, "height": height or 1, "blocks": blocks}


def iter_pages(corpus: Path, datasets: list[str], docs: list[str]) -> list[Path]:
    found = []
    for meta in sorted(corpus.glob("*/*/meta.json")):
        doc_dir = meta.parent
        dataset = doc_dir.parent.name
        if dataset.startswith("_"):
            continue
        if datasets and dataset not in datasets:
            continue
        if docs and doc_dir.name not in docs:
            continue
        found.append(doc_dir)
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description="OCR corpus jednym silnikiem (benchmark modeli)")
    parser.add_argument("--engine", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--url", default="http://127.0.0.1:18080/v1")
    parser.add_argument("--parallel", type=int, default=1)
    parser.add_argument("--dpi", type=int, default=192)
    parser.add_argument("--no-grounding", action="store_true")
    parser.add_argument("--datasets", default="")
    parser.add_argument("--docs", default="")
    parser.add_argument("--shard-index", type=int, default=0, help="partition pages for parallel workers")
    parser.add_argument("--shard-count", type=int, default=1, help="number of parallel shards")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()

    from skanllm_core import engines
    from skanllm_core.config import RunConfig
    from skanllm_core.engines.base import FileContext

    adapter = engines.get(args.engine)
    datasets = [name.strip() for name in args.datasets.split(",") if name.strip()]
    docs = [name.strip() for name in args.docs.split(",") if name.strip()]
    targets = iter_pages(args.corpus, datasets, docs)
    if args.shard_count > 1:
        targets = [
            target
            for index, target in enumerate(targets)
            if index % args.shard_count == args.shard_index % args.shard_count
        ]
    if not targets:
        print(json.dumps({"ok": False, "error": "brak stron w korpusie"}))
        return 2

    config = RunConfig(
        engine=adapter.key,
        model=adapter.default_model,
        ocr_url=args.url,
        parallel=max(1, args.parallel),
        dpi=args.dpi,
        grounding=not args.no_grounding,
        fix_flow=False,
        flow_qwen=False,
        auto_edit=False,
        auto_export=False,
        webp_images=False,
        keep_ocr_formats=False,
    )
    started_all = time.time()
    done = 0
    skipped = 0
    errors = 0
    try:
        adapter.preflight(config)
        runtime = adapter.open(config)
    except Exception as error:  # noqa: BLE001 - report setup errors to the runner
        print(json.dumps({"ok": False, "error": f"{type(error).__name__}: {error}"}))
        traceback.print_exc()
        return 2

    try:
        for target in targets:
            dataset = target.parent.name
            out_dir = args.out / dataset / target.name
            out_dir.mkdir(parents=True, exist_ok=True)
            run_file = out_dir / "run.json"
            if args.resume and (out_dir / "ocr.md").is_file() and run_file.is_file():
                skipped += 1
                continue
            page = target / "page.png"
            try:
                meta = json.loads((target / "meta.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = {}
            page_started = time.time()
            try:
                runtime.before_file()
                ctx = FileContext(
                    name=page.name,
                    path=page,
                    index=0,
                    config=config,
                    runtime=runtime,
                    session=None,
                    progress=None,
                    report=lambda *unused: None,
                    check_cancel=lambda: None,
                    should_pause=lambda: False,
                    ensure_server=runtime.ensure_server,
                    pages_dir=None,
                    render_dpi=adapter.render_dpi(config.dpi),
                )
                _markdown, document = adapter.recognize_file(ctx)
                markdown = raw_markdown(document)
                (out_dir / "ocr.md").write_text(markdown, encoding="utf-8")
                payload = blocks_payload(document, page)
                blocks_file = out_dir / "blocks.json"
                if payload:
                    write_json(blocks_file, payload)
                else:
                    blocks_file.unlink(missing_ok=True)
                record = {
                    "dataset": dataset,
                    "doc": target.name,
                    "page": str(page.relative_to(args.corpus)),
                    "chunk": meta.get("chunk", ""),
                    "engine": adapter.key,
                    "model": adapter.default_model,
                    "model_label": adapter.label,
                    "grounding": not args.no_grounding,
                    "elapsed_s": round(time.time() - page_started, 3),
                    "chars": len(markdown),
                    "lines": len([line for line in markdown.splitlines() if line.strip()]),
                    "blocks": len((payload or {}).get("blocks", [])),
                }
                write_json(run_file, record)
                done += 1
            except Exception as error:  # noqa: BLE001 - one page must not kill the corpus run
                errors += 1
                message = f"{type(error).__name__}: {error}"
                write_json(
                    run_file,
                    {
                        "dataset": dataset,
                        "doc": target.name,
                        "page": str(page.relative_to(args.corpus)),
                        "chunk": meta.get("chunk", ""),
                        "engine": adapter.key,
                        "model": adapter.default_model,
                        "model_label": adapter.label,
                        "error": message[:800],
                        "elapsed_s": round(time.time() - page_started, 3),
                    },
                )
                print(f"ERROR {dataset}/{target.name}: {message}", file=sys.stderr)
    finally:
        try:
            runtime.close()
        except Exception:
            pass

    summary = {
        "ok": errors == 0,
        "done": done,
        "skipped": skipped,
        "errors": errors,
        "elapsed_s": round(time.time() - started_all, 2),
    }
    print(json.dumps(summary))
    return 0 if errors == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

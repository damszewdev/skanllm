#!/usr/bin/env python3
"""Pobiera małe, konkretne podzbiory benchmarków OCR do bench/corpus/.

Nie ściąga całych datasetów: wybiera kilka stron na dataset, zapisuje obraz
strony, ground truth i wpis w manifest.json z URL-em, rozmiarem i SHA256.

    .venv/bin/python bench/fetch.py                 # 5 stron z każdego datasetu
    .venv/bin/python bench/fetch.py --pages 3
    .venv/bin/python bench/fetch.py --datasets omni_parse_bench
    .venv/bin/python bench/fetch.py --force

Wybór jest deterministyczny (sortowanie po SHA1 nazwy), więc kolejne uruchomienia
dają ten sam korpus.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from urllib.parse import quote
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _common import (  # noqa: E402
    CORPUS,
    download,
    load_manifest,
    manifest_add,
    save_manifest,
    sha256_file,
    write_json,
)

HF = "https://huggingface.co"
HF_API = f"{HF}/api/datasets"
HF_RESOLVE = f"{HF}/datasets"

DATASETS = {
    "omni_parse_bench": {
        "repo": "datalab-to/omni_parse_bench",
        "label": "OmniParseBench (Datalab) — testy jednostkowe present/order/layout_kind",
    },
    "omnidocbench": {
        "repo": "opendatalab/OmniDocBench",
        "label": "OmniDocBench — pełny ground truth markdown/layout, CER/WER",
    },
    "olmocr_bench": {
        "repo": "sarvamai/olmOCR-Bench-English",
        "label": "olmOCR-Bench English — testy order/present na PDF-ach",
    },
}

DATASET_WEIGHTS = {
    "omnidocbench": 0.40,
    "olmocr_bench": 0.35,
    "omni_parse_bench": 0.25,
}

CACHE = CORPUS / "_cache"


def balanced_targets(total: int, selected: list[str]) -> dict[str, int]:
    """Split a total page budget across selected datasets deterministically."""

    selected = [name for name in selected if name in DATASETS]
    if not selected or total <= 0:
        return {name: 0 for name in selected}
    weights = {name: DATASET_WEIGHTS.get(name, 1.0) for name in selected}
    weight_sum = sum(weights.values()) or 1.0
    raw = {name: total * weights[name] / weight_sum for name in selected}
    targets = {name: int(raw[name]) for name in selected}
    remainder = total - sum(targets.values())
    order = sorted(selected, key=lambda name: (raw[name] - targets[name], weights[name]), reverse=True)
    for name in order[:remainder]:
        targets[name] += 1
    return targets


def stable_key(name: str) -> str:
    return hashlib.sha1(name.encode("utf-8")).hexdigest()


def resolve_url(repo: str, path: str) -> str:
    return f"{HF_RESOLVE}/{repo}/resolve/main/{quote(path, safe='/')}"


def list_tree(repo: str, path: str) -> list[dict]:
    """List a dataset directory, following HF's Link-header pagination."""
    import urllib.request

    entries: list[dict] = []
    url = f"{HF_API}/{repo}/tree/main/{path}?limit=1000"
    while url:
        request = urllib.request.Request(url, headers={"User-Agent": "skanllm-bench/1.0"})
        with urllib.request.urlopen(request, timeout=60) as response:
            entries.extend(json.load(response))
            link = response.headers.get("Link", "")
        match = re.search(r'<([^>]+)>;\s*rel="next"', link)
        url = match.group(1) if match else None
    return entries


def fetch_gold(repo: str, path: str, target: Path, force: bool) -> dict:
    download(resolve_url(repo, path), target, force=force)
    return json.loads(target.read_text(encoding="utf-8"))


# ------------------------------------------------------------------ OmniParseBench


def fetch_omni_parse_bench(
    out: Path,
    wanted: int,
    force: bool,
    timeout: float,
    manifest: dict,
    cache: Path = CACHE,
    exclude: set[str] | None = None,
) -> list[dict]:
    exclude = exclude or set()
    repo = DATASETS["omni_parse_bench"]["repo"]
    listing = list_tree(repo, "pages")
    pages = sorted(
        (item for item in listing if item["path"].endswith(".png")),
        key=lambda item: stable_key(item["path"]),
    )
    buckets: dict[str, list[dict]] = {
        "education": [],
        "legal": [],
        "operations": [],
        "finance": [],
        "research": [],
    }
    for item in pages:
        name = item["path"]
        if "_education_english" in name:
            buckets["education"].append(item)
        elif "_legal_" in name:
            buckets["legal"].append(item)
        elif "_operation_sop" in name or "_manufacturing_" in name:
            buckets["operations"].append(item)
        elif "_finance_" in name:
            buckets["finance"].append(item)
        elif "_research_" in name:
            buckets["research"].append(item)

    accepted: list[dict] = []
    seen_candidates = 0
    max_candidates = max(400, wanted * 12)
    while len(accepted) < wanted and seen_candidates < max_candidates:
        progressed = False
        for key, items in buckets.items():
            if len(accepted) >= wanted:
                break
            while items:
                item = items.pop(0)
                seen_candidates += 1
                stem = Path(item["path"]).stem
                doc = f"{key}-{stem.split('_')[-1]}-{stable_key(stem)[:6]}"
                if doc in exclude or item["path"] in exclude:
                    continue
                gold_path = f"gold/{stem}.json"
                try:
                    gold = fetch_gold(repo, gold_path, cache / repo / gold_path, force)
                except RuntimeError:
                    continue
                tests = gold.get("tests") or []
                tags = {tag for test in tests for tag in test.get("tags", [])}
                if "eng" not in tags or len(tests) < 2:
                    continue
                document = out / "omni_parse_bench" / doc
                page_file = download(resolve_url(repo, item["path"]), document / "page.png", force=force, timeout=timeout)
                write_json(document / "gold.json", gold)
                write_json(
                    document / "meta.json",
                    {
                        "dataset": "omni_parse_bench",
                        "doc": doc,
                        "page_file": "page.png",
                        "source_path": item["path"],
                        "gold_tests": len(tests),
                        "tags": sorted(tags),
                        "license": "per-source, patrz licenses/README.md w repo",
                    },
                )
                entry = {
                    "doc": doc,
                    "page": "page.png",
                    "url_page": resolve_url(repo, item["path"]),
                    "url_gold": resolve_url(repo, gold_path),
                    "page_bytes": page_file.stat().st_size,
                    "page_sha256": sha256_file(page_file),
                    "gold_sha256": sha256_file(document / "gold.json"),
                    "tests": len(tests),
                    "tags": sorted(tags),
                }
                manifest_add(manifest, "omni_parse_bench", repo, entry)
                accepted.append(entry)
                progressed = True
                break
        if not progressed:
            break
    return accepted


# -------------------------------------------------------------------- OmniDocBench

OMNI_LINE_FIELDS = (
    "category_type",
    "poly",
    "order",
    "ignore",
    "text",
    "latex",
    "html",
    "attribute",
)


def _block_sort_key(block: dict) -> tuple:
    order = block.get("order")
    poly = block.get("poly") or [0, 0, 0, 0]
    return (order is None, order if order is not None else 0, poly[1], poly[0])


def _page_text_length(page: dict) -> int:
    total = 0
    for block in page.get("layout_dets", []):
        total += len(block.get("text") or "") + len(block.get("html") or "")
    return total


def fetch_omnidocbench(
    out: Path,
    wanted: int,
    force: bool,
    timeout: float,
    manifest: dict,
    cache: Path = CACHE,
    exclude: set[str] | None = None,
) -> list[dict]:
    exclude = exclude or set()
    import collections

    repo = DATASETS["omnidocbench"]["repo"]
    annotation_url = resolve_url(repo, "OmniDocBench.json")
    annotation = fetch_gold(repo, "OmniDocBench.json", cache / repo / "OmniDocBench.json", force)
    if not isinstance(annotation, list):
        raise RuntimeError("OmniDocBench.json ma nieoczekiwany format")

    buckets: dict[str, list[dict]] = collections.OrderedDict(
        (name, []) for name in ("tables", "lists", "furniture", "columns")
    )
    for page in annotation:
        info = page.get("page_info") or {}
        attributes = info.get("page_attribute") or {}
        kinds = {block.get("category_type") for block in page.get("layout_dets", [])}
        if attributes.get("language") != "english":
            continue
        if not {"title", "text_block"} <= kinds:
            continue
        if _page_text_length(page) < 800:
            continue
        width = info.get("width") or 0
        height = info.get("height") or 0
        if width * height > 5_000_000:  # gazety i skany 300+ DPI: za wolne na CPU
            continue
        if "table" in kinds:
            buckets["tables"].append(page)
        elif "list_group" in kinds:
            buckets["lists"].append(page)
        elif ("header" in kinds or "footer" in kinds) and "page_number" in kinds:
            buckets["furniture"].append(page)
        elif attributes.get("layout") in {"double_column", "1andmore_column", "three_column"}:
            buckets["columns"].append(page)

    for name in buckets:
        buckets[name].sort(key=lambda page: stable_key(page["page_info"]["image_path"]))

    accepted: list[dict] = []
    used: set[str] = set()
    while len(accepted) < wanted:
        progressed = False
        for name, pages in buckets.items():
            if len(accepted) >= wanted:
                break
            while pages:
                page = pages.pop(0)
                image_path = page["page_info"]["image_path"]
                if image_path in used or image_path in exclude:
                    continue
                used.add(image_path)
                doc = f"{name}-{stable_key(image_path)[:8]}"
                if doc in exclude:
                    continue
                document = out / "omnidocbench" / doc
                page_file = download(
                    resolve_url(repo, f"images/{image_path}"), document / "page.png", force=force, timeout=timeout
                )
                blocks = sorted(page.get("layout_dets", []), key=_block_sort_key)
                gold = {
                    "source": "OmniDocBench",
                    "image_path": image_path,
                    "width": page["page_info"].get("width"),
                    "height": page["page_info"].get("height"),
                    "page_attribute": page["page_info"].get("page_attribute"),
                    "blocks": [
                        {key: block[key] for key in OMNI_LINE_FIELDS if key in block} for block in blocks
                    ],
                }
                write_json(document / "gold.json", gold)
                write_json(
                    document / "meta.json",
                    {
                        "dataset": "omnidocbench",
                        "doc": doc,
                        "page_file": "page.png",
                        "source_path": image_path,
                        "page_attribute": page["page_info"].get("page_attribute"),
                        "reference_text": True,
                        "license": "patrz README datasetu",
                    },
                )
                entry = {
                    "doc": doc,
                    "page": "page.png",
                    "url_page": resolve_url(repo, f"images/{image_path}"),
                    "url_gold": annotation_url,
                    "page_bytes": page_file.stat().st_size,
                    "page_sha256": sha256_file(page_file),
                    "gold_sha256": sha256_file(document / "gold.json"),
                    "tests": 0,
                    "tags": sorted({block.get("category_type") for block in blocks if block.get("category_type")}),
                }
                manifest_add(manifest, "omnidocbench", repo, entry)
                accepted.append(entry)
                progressed = True
                break
        if not progressed:
            break
    return accepted


# ------------------------------------------------------------------ olmOCR-Bench


def _render_pdf_page(pdf_path: Path, page_index: int, target: Path, dpi: int = 200) -> None:
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(str(pdf_path))
    try:
        page = document[page_index]
        bitmap = page.render(scale=dpi / 72)
        image = bitmap.to_pil()
        if max(image.size) > 2600:  # skany 300+ DPI: przycinamy, inaczej CPU mieli minutami
            ratio = 2600 / max(image.size)
            image = image.resize((int(image.width * ratio), int(image.height * ratio)))
        target.parent.mkdir(parents=True, exist_ok=True)
        image.save(target, format="PNG")
    finally:
        document.close()


OLMOCR_CATEGORIES = ("multi_column", "headers_footers", "old_scans", "long_tiny_text", "table_tests")


def fetch_olmocr(
    out: Path,
    wanted: int,
    force: bool,
    timeout: float,
    manifest: dict,
    cache: Path = CACHE,
    exclude: set[str] | None = None,
) -> list[dict]:
    exclude = exclude or set()
    repo = DATASETS["olmocr_bench"]["repo"]
    queues: dict[str, list[tuple[str, list[dict]]]] = {}
    for category in OLMOCR_CATEGORIES:
        jsonl_path = cache / repo / f"{category}.jsonl"
        download(resolve_url(repo, f"bench_data/{category}.jsonl"), jsonl_path, force=force, timeout=timeout)
        entries = [json.loads(line) for line in jsonl_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        by_pdf: dict[str, list[dict]] = {}
        for entry in entries:
            by_pdf.setdefault(entry["pdf"], []).append(entry)
        queues[category] = sorted(by_pdf.items(), key=lambda pair: (stable_key(pair[0]), len(pair[1])))
    positions = {category: 0 for category in OLMOCR_CATEGORIES}
    accepted: list[dict] = []

    while len(accepted) < wanted:
        progressed = False
        for category in OLMOCR_CATEGORIES:
            if len(accepted) >= wanted:
                break
            while positions[category] < len(queues[category]):
                pdf_name, tests = queues[category][positions[category]]
                positions[category] += 1
                doc = f"{category}-{stable_key(pdf_name)[:8]}"
                if doc in exclude:
                    continue
                document_dir = out / "olmocr_bench" / doc
                page_file = document_dir / "page.png"
                gold_path = document_dir / "gold.json"
                meta_path = document_dir / "meta.json"
                if not force and page_file.is_file() and gold_path.is_file() and meta_path.is_file():
                    gold = json.loads(gold_path.read_text(encoding="utf-8"))
                    page_tests = gold.get("tests") or []
                else:
                    pdf_path = cache / repo / "pdfs" / pdf_name
                    try:
                        download(resolve_url(repo, f"bench_data/pdfs/{pdf_name}"), pdf_path, force=force, timeout=timeout)
                    except RuntimeError:
                        continue
                    try:
                        import pypdfium2 as pdfium

                        document = pdfium.PdfDocument(str(pdf_path))
                        page_count = len(document)
                        document.close()
                    except Exception:  # pragma: no cover - corrupt pdf
                        continue
                    page_number = int(tests[0].get("page") or 1)
                    page_index = 0 if page_count == 1 else max(0, min(page_count - 1, page_number - 1))
                    try:
                        _render_pdf_page(pdf_path, page_index, page_file)
                    except Exception:  # pragma: no cover - corrupt pdf
                        continue
                    page_tests = [test for test in tests if int(test.get("page") or 1) in {page_number, page_index + 1}]
                    gold = {
                        "source": "olmOCR-Bench-English",
                        "category": category,
                        "pdf": pdf_name,
                        "page": page_number,
                        "tests": page_tests,
                    }
                    write_json(gold_path, gold)
                    write_json(
                        meta_path,
                        {
                            "dataset": "olmocr_bench",
                            "doc": doc,
                            "page_file": "page.png",
                            "source_path": f"bench_data/pdfs/{pdf_name}",
                            "reference_text": False,
                            "license": "patrz README datasetu",
                        },
                    )
                entry = {
                    "doc": doc,
                    "page": "page.png",
                    "url_page": resolve_url(repo, f"bench_data/pdfs/{pdf_name}"),
                    "url_gold": resolve_url(repo, f"bench_data/{category}.jsonl"),
                    "page_bytes": page_file.stat().st_size,
                    "page_sha256": sha256_file(page_file),
                    "gold_sha256": sha256_file(gold_path),
                    "tests": len(page_tests),
                    "tags": [category],
                }
                manifest_add(manifest, "olmocr_bench", repo, entry)
                accepted.append(entry)
                progressed = True
                break
        if not progressed:
            break
    return accepted


# --------------------------------------------------------------------------- CLI


CHUNK_DATASETS = ("omnidocbench", "olmocr_bench", "omni_parse_bench")


def chunk_plan(count: int, pages: int, selected: list[str]) -> list[tuple[str, str, int]]:
    """Return ``(chunk_id, dataset, target_pages)`` for a multi-chunk corpus.

    Each chunk is a 100-page slice from one benchmark source; the first chunks
    follow ``CHUNK_DATASETS`` so every source in ``--datasets all`` gets its own
    100-page slice before any source is reused.
    """
    order = [name for name in CHUNK_DATASETS if name in selected]
    order.extend(name for name in selected if name not in order)
    if not order:
        return []
    return [
        (f"chunk-{index + 1:02d}-{order[index % len(order)]}", order[index % len(order)], pages)
        for index in range(max(0, count))
    ]


def _tag_chunk(out: Path, dataset: str, chunk_id: str, entries: list[dict], manifest: dict) -> None:
    """Write the chunk id into every fetched page meta and manifest entry."""

    docs = {entry["doc"] for entry in entries}
    for doc in docs:
        meta_path = out / dataset / doc / "meta.json"
        if meta_path.is_file():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["chunk"] = chunk_id
            write_json(meta_path, meta)
    for bucket in manifest.get("datasets", []):
        if bucket.get("name") != dataset:
            continue
        for item in bucket.get("items", []):
            if item.get("doc") in docs:
                item["chunk"] = chunk_id


def main() -> int:
    parser = argparse.ArgumentParser(description="Pobierz mały korpus benchmarkowy OCR")
    parser.add_argument("--pages", type=int, default=5, help="ile stron na dataset (domyślnie 5)")
    parser.add_argument(
        "--total-pages",
        type=int,
        default=0,
        help="łączna liczba stron rozdzielona między wybrane datasety (np. 100)",
    )
    parser.add_argument(
        "--chunks",
        type=int,
        default=0,
        help="liczba chunków; każdy chunk to osobny zbiór stron (np. 3 × 100 stron z różnych datasetów)",
    )
    parser.add_argument(
        "--chunk-pages",
        type=int,
        default=100,
        help="liczba stron w jednym chunku przy --chunks (domyślnie 100)",
    )
    parser.add_argument("--datasets", default="all", help="all albo lista: omni_parse_bench,omnidocbench,olmocr_bench")
    parser.add_argument("--force", action="store_true", help="pobierz ponownie mimo cache")
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--out", type=Path, default=CORPUS)
    args = parser.parse_args()

    selected = list(DATASETS) if args.datasets == "all" else [name.strip() for name in args.datasets.split(",")]
    fetchers = {
        "omni_parse_bench": fetch_omni_parse_bench,
        "omnidocbench": fetch_omnidocbench,
        "olmocr_bench": fetch_olmocr,
    }
    selected = [name for name in selected if name in fetchers]
    if not selected:
        print("brak znanych datasetów", file=sys.stderr)
        return 1

    args.out.mkdir(parents=True, exist_ok=True)
    manifest_path = args.out / "manifest.json"
    cache = args.out / "_cache"
    manifest = load_manifest(manifest_path)
    summary: list[tuple[str, int, int]] = []

    if args.chunks > 0:
        plan = chunk_plan(args.chunks, args.chunk_pages, selected)
        manifest["chunks"] = []
        used: set[str] = set()
        for chunk_id, name, wanted in plan:
            print(f"→ {chunk_id}: {DATASETS[name]['label']} (cel: {wanted} stron)")
            entries = fetchers[name](
                args.out,
                wanted,
                args.force,
                args.timeout,
                manifest,
                cache=cache,
                exclude=used,
            )
            used.update(entry["doc"] for entry in entries)
            _tag_chunk(args.out, name, chunk_id, entries, manifest)
            total = sum(entry["page_bytes"] for entry in entries)
            chunk = {
                "id": chunk_id,
                "dataset": name,
                "datasets": [name],
                "target_pages": wanted,
                "pages": len(entries),
                "bytes": total,
                "items": [entry["doc"] for entry in entries],
            }
            manifest["chunks"].append(chunk)
            save_manifest(manifest, manifest_path)
            if len(entries) < wanted:
                print(
                    f"   uwaga: dostępne {len(entries)}/{wanted} stron w {name}; "
                    "dopełniam chunk z pozostałych zbiorów",
                    file=sys.stderr,
                )
            for entry in entries:
                print(f"   {entry['doc']}: {entry['page_bytes'] / 1024:.0f} KiB, testy={entry['tests']}")

        # Some benchmark sources have fewer qualifying pages than the requested
        # chunk size.  Top up short chunks from the other selected sources so the
        # total still equals chunks * chunk_pages without pretending a short
        # dataset has more pages than it really has.
        for chunk in manifest["chunks"]:
            missing = int(chunk["target_pages"]) - int(chunk["pages"])
            for fill_name in selected:
                if missing <= 0:
                    break
                if fill_name == chunk["dataset"]:
                    continue
                extra = fetchers[fill_name](
                    args.out,
                    missing,
                    args.force,
                    args.timeout,
                    manifest,
                    cache=cache,
                    exclude=used,
                )
                if not extra:
                    continue
                used.update(entry["doc"] for entry in extra)
                _tag_chunk(args.out, fill_name, chunk["id"], extra, manifest)
                if fill_name not in chunk["datasets"]:
                    chunk["datasets"].append(fill_name)
                chunk["dataset"] = "+".join(chunk["datasets"])
                chunk["items"].extend(entry["doc"] for entry in extra)
                chunk["pages"] += len(extra)
                chunk["bytes"] += sum(entry["page_bytes"] for entry in extra)
                missing -= len(extra)
                save_manifest(manifest, manifest_path)
                for entry in extra:
                    print(f"   + {entry['doc']} ({fill_name}): {entry['page_bytes'] / 1024:.0f} KiB, testy={entry['tests']}")

        for chunk in manifest["chunks"]:
            summary.append((f"{chunk['id']} ({chunk['dataset']})", int(chunk["pages"]), int(chunk["bytes"])))
    else:
        targets = balanced_targets(args.total_pages, selected) if args.total_pages else {name: args.pages for name in selected}
        collected: dict[str, list[dict]] = {}
        for name in selected:
            if targets.get(name, 0) <= 0:
                collected[name] = []
                continue
            print(f"→ {DATASETS[name]['label']} (cel: {targets[name]} stron)")
            collected[name] = fetchers[name](
                args.out, targets[name], args.force, args.timeout, manifest, cache=cache
            )
            save_manifest(manifest, manifest_path)

        if args.total_pages:
            shortfall = args.total_pages - sum(len(entries) for entries in collected.values())
            for name in sorted(selected, key=lambda item: DATASET_WEIGHTS.get(item, 1.0), reverse=True):
                if shortfall <= 0:
                    break
                current = len(collected[name])
                upgraded = fetchers[name](
                    args.out, current + shortfall, args.force, args.timeout, manifest, cache=cache
                )
                gained = max(0, len(upgraded) - current)
                if gained:
                    collected[name] = upgraded
                    shortfall -= gained
                    save_manifest(manifest, manifest_path)

        for name in selected:
            entries = collected[name]
            total = sum(entry["page_bytes"] for entry in entries)
            summary.append((name, len(entries), total))
            for entry in entries:
                print(f"   {entry['doc']}: {entry['page_bytes'] / 1024:.0f} KiB, testy={entry['tests']}")

    print("\nmanifest:", manifest_path)
    for name, count, total in summary:
        print(f"{name}: {count} stron, {total / 1024 / 1024:.2f} MiB")
    if not summary:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

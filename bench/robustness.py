#!/usr/bin/env python3
"""Validation and resilience tooling for the OCR/redaction corpus.

Two modes are available:

* ``split`` — deterministic hash-based holdout/fold split manifest (no RNG
  state, independent of input ordering).
* ``augment`` — write augmented copies of corpus pages (rotations, grayscale,
  seeded noise, brightness) with ``meta.json`` and ``gold.json`` copied next to
  each generated page image.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path
from typing import Any, Iterable, Sequence

BENCH = Path(__file__).resolve().parent
DEFAULT_CORPUS = BENCH / "corpus"
DEFAULT_OUT = BENCH / "results" / "robustness"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
AUGMENTATIONS = (
    "rotate90",
    "rotate180",
    "rotate270",
    "grayscale",
    "noise",
    "brightness",
)
AUGMENT_ALIASES = {
    "rot90": "rotate90",
    "rot180": "rotate180",
    "rot270": "rotate270",
    "grey": "grayscale",
    "gray": "grayscale",
    "gaussian_noise": "noise",
    "brighten": "brightness",
    "brightness_up": "brightness",
}
SPLIT_SCHEMA = "skanllm-robustness-split-v1"
AUGMENT_SCHEMA = "skanllm-robustness-augment-v1"


def _doc_ids(doc_ids: Iterable[str]) -> list[str]:
    return sorted({str(item) for item in doc_ids})


def stable_hash(doc_id: str, seed: int | str = 0) -> str:
    return hashlib.sha256(f"{seed}:{doc_id}".encode("utf-8")).hexdigest()


def hash_rank(doc_id: str, seed: int | str = 0) -> int:
    return int(stable_hash(doc_id, seed)[:16], 16)


def select_holdout(
    doc_ids: Iterable[str],
    fraction: float = 0.2,
    seed: int | str = 0,
) -> list[str]:
    if not 0.0 <= fraction <= 1.0:
        raise ValueError("fraction must be between 0 and 1")
    ids = _doc_ids(doc_ids)
    if fraction <= 0.0:
        return []
    if fraction >= 1.0:
        return ids
    threshold = fraction * float(1 << 64)
    return [doc_id for doc_id in ids if hash_rank(doc_id, seed) < threshold]


def assign_folds(
    doc_ids: Iterable[str],
    folds: int = 5,
    seed: int | str = 0,
) -> dict[int, list[str]]:
    if folds < 1:
        raise ValueError("folds must be >= 1")
    buckets: dict[int, list[str]] = {index: [] for index in range(folds)}
    for doc_id in _doc_ids(doc_ids):
        buckets[hash_rank(doc_id, seed) % folds].append(doc_id)
    return buckets


def select_fold(
    doc_ids: Iterable[str],
    folds: int = 5,
    fold_index: int = 0,
    seed: int | str = 0,
) -> list[str]:
    if not 0 <= fold_index < folds:
        raise ValueError("fold_index must be in [0, folds)")
    return assign_folds(doc_ids, folds=folds, seed=seed)[fold_index]


def build_split_manifest(
    doc_ids: Iterable[str],
    *,
    seed: int | str = 0,
    fraction: float = 0.2,
    folds: int = 5,
    fold_index: int = 0,
) -> dict[str, Any]:
    if folds < 1:
        raise ValueError("folds must be >= 1")
    if not 0 <= fold_index < folds:
        raise ValueError("fold_index must be in [0, folds)")
    ids = _doc_ids(doc_ids)
    holdout = set(select_holdout(ids, fraction=fraction, seed=seed))
    fold_map = assign_folds(ids, folds=folds, seed=seed)
    return {
        "schema": SPLIT_SCHEMA,
        "seed": seed,
        "fraction": fraction,
        "folds": folds,
        "fold_index": fold_index,
        "total": len(ids),
        "documents": ids,
        "holdout": [doc_id for doc_id in ids if doc_id in holdout],
        "train": [doc_id for doc_id in ids if doc_id not in holdout],
        "fold_buckets": {str(index): fold_map[index] for index in range(folds)},
        "selected_fold": list(fold_map[fold_index]),
    }


def normalize_augmentations(value: str | Iterable[str] | None) -> list[str]:
    if value is None:
        return list(AUGMENTATIONS)
    raw = value.split(",") if isinstance(value, str) else list(value)
    names: list[str] = []
    for item in raw:
        name = str(item).strip().lower()
        if not name:
            continue
        if name == "all":
            names.extend(AUGMENTATIONS)
            continue
        name = AUGMENT_ALIASES.get(name, name)
        if name not in AUGMENTATIONS:
            raise ValueError(f"unknown augmentation: {item!r} (available: {', '.join(AUGMENTATIONS)})")
        names.append(name)
    if not names:
        return list(AUGMENTATIONS)
    return list(dict.fromkeys(names))


def find_page_file(doc_dir: Path, meta: dict[str, Any] | None = None) -> Path | None:
    if isinstance(meta, dict):
        page_file = meta.get("page_file")
        if page_file:
            candidate = doc_dir / str(page_file)
            if candidate.is_file():
                return candidate
    for path in sorted(doc_dir.iterdir()):
        if path.is_file() and path.suffix.lower() in IMAGE_EXTS:
            return path
    return None


def discover_corpus_docs(corpus: Path | str) -> list[dict[str, Any]]:
    root = Path(corpus)
    if not root.is_dir():
        return []
    docs: list[dict[str, Any]] = []
    for dataset_dir in sorted(root.iterdir()):
        if not dataset_dir.is_dir() or dataset_dir.name.startswith((".", "_")):
            continue
        for doc_dir in sorted(dataset_dir.iterdir()):
            if not doc_dir.is_dir() or doc_dir.name.startswith((".", "_")):
                continue
            if "__aug-" in doc_dir.name:
                continue
            meta_path = doc_dir / "meta.json"
            if not meta_path.is_file():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = {}
            page = find_page_file(doc_dir, meta if isinstance(meta, dict) else None)
            if page is None:
                continue
            docs.append(
                {
                    "dataset": dataset_dir.name,
                    "doc": doc_dir.name,
                    "doc_id": f"{dataset_dir.name}/{doc_dir.name}",
                    "dir": doc_dir,
                    "page": page,
                }
            )
    return docs


def _rng_seed(seed: int | str, key: str, method: str) -> int:
    digest = hashlib.sha256(f"{seed}:{key}:{method}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def apply_augmentation(
    image: Any,
    method: str,
    *,
    seed: int | str = 0,
    key: str = "",
) -> Any:
    from PIL import Image, ImageEnhance

    name = normalize_augmentations([method])[0]
    if name == "rotate90":
        return image.transpose(Image.Transpose.ROTATE_90)
    if name == "rotate180":
        return image.transpose(Image.Transpose.ROTATE_180)
    if name == "rotate270":
        return image.transpose(Image.Transpose.ROTATE_270)
    if name == "grayscale":
        return image.convert("L")
    if name == "noise":
        import numpy as np

        rgb = image.convert("RGB")
        array = np.asarray(rgb, dtype=np.float32)
        rng = np.random.default_rng(_rng_seed(seed, key, name))
        noisy = np.clip(np.rint(array + rng.normal(0.0, 12.0, array.shape)), 0, 255).astype(np.uint8)
        return Image.fromarray(noisy, "RGB")
    if name == "brightness":
        if image.mode == "L":
            return image.point(lambda value: min(255, int(round(value * 1.2))))
        return ImageEnhance.Brightness(image.convert("RGB")).enhance(1.2)
    raise ValueError(f"unknown augmentation: {method!r}")


def _save_image(image: Any, target: Path) -> None:
    suffix = target.suffix.lower()
    if suffix in {".jpg", ".jpeg"} and image.mode not in {"RGB", "L"}:
        image = image.convert("RGB")
    if suffix in {".jpg", ".jpeg"}:
        image.save(target, quality=95)
    else:
        image.save(target)


def augment_corpus(
    corpus: Path | str,
    out: Path | str,
    *,
    augmentations: str | Iterable[str] | None = None,
    seed: int | str = 0,
) -> dict[str, Any]:
    from PIL import Image

    root = Path(corpus)
    target_root = Path(out)
    names = normalize_augmentations(augmentations)
    docs = discover_corpus_docs(root)
    target_root.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    for item in docs:
        doc_dir: Path = item["dir"]
        page_path: Path = item["page"]
        for name in names:
            target_dir = target_root / item["dataset"] / f"{item['doc']}__aug-{name}"
            target_dir.mkdir(parents=True, exist_ok=True)
            for metadata_name in ("meta.json", "gold.json"):
                source = doc_dir / metadata_name
                if source.is_file():
                    shutil.copy2(source, target_dir / metadata_name)
            with Image.open(page_path) as source_image:
                source_image.load()
                original_size = list(source_image.size)
                augmented = apply_augmentation(source_image, name, seed=seed, key=item["doc_id"])
                output_page = target_dir / page_path.name
                _save_image(augmented, output_page)
                output_size = list(augmented.size)
                output_mode = augmented.mode
            augmentation_meta = {
                "schema": AUGMENT_SCHEMA,
                "dataset": item["dataset"],
                "doc": item["doc"],
                "augmentation": name,
                "seed": seed,
                "source_page": page_path.name,
                "page_file": page_path.name,
                "source_size": original_size,
                "output_size": output_size,
                "output_mode": output_mode,
                "meta_copied": (target_dir / "meta.json").is_file(),
                "gold_copied": (target_dir / "gold.json").is_file(),
            }
            (target_dir / "augmentation.json").write_text(
                json.dumps(augmentation_meta, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            records.append(
                {
                    "dataset": item["dataset"],
                    "doc": item["doc"],
                    "doc_id": item["doc_id"],
                    "augmentation": name,
                    "output_doc": f"{item['doc']}__aug-{name}",
                    "output_page": str(output_page),
                    "source_size": original_size,
                    "output_size": output_size,
                }
            )
    manifest = {
        "schema": AUGMENT_SCHEMA,
        "corpus": str(root),
        "out": str(target_root),
        "seed": seed,
        "augmentations": names,
        "documents": len(docs),
        "generated": len(records),
        "items": records,
    }
    (target_root / "augmentation_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return manifest


def _split_output_path(out: Path | str) -> Path:
    path = Path(out)
    if path.suffix.lower() == ".json":
        return path
    if path.exists() and path.is_dir() or not path.suffix:
        return path / "split.json"
    return path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic corpus splits and augmentations")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--mode", choices=("split", "augment"), default="split")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--fraction", type=float, default=0.2)
    parser.add_argument("--folds", type=int, default=5)
    parser.add_argument("--fold-index", type=int, default=0)
    parser.add_argument(
        "--augment",
        default="all",
        help="comma-separated augmentations, 'all', or 'list' to print supported names",
    )
    args = parser.parse_args(argv)

    if str(args.augment).strip().lower() == "list":
        for name in AUGMENTATIONS:
            print(name)
        return 0

    if not args.corpus.is_dir():
        print(f"error: corpus directory not found: {args.corpus}", file=sys.stderr)
        return 2

    if args.mode == "split":
        docs = discover_corpus_docs(args.corpus)
        if not docs:
            print(f"error: no corpus documents found under {args.corpus}", file=sys.stderr)
            return 2
        try:
            manifest = build_split_manifest(
                [doc["doc_id"] for doc in docs],
                seed=args.seed,
                fraction=args.fraction,
                folds=args.folds,
                fold_index=args.fold_index,
            )
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        manifest["corpus"] = str(args.corpus)
        target = _split_output_path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(
            f"split {manifest['total']} docs: holdout={len(manifest['holdout'])} "
            f"train={len(manifest['train'])} fold={args.fold_index}/{args.folds} "
            f"({len(manifest['selected_fold'])} docs) -> {target}"
        )
        return 0

    try:
        manifest = augment_corpus(
            args.corpus,
            args.out,
            augmentations=args.augment,
            seed=args.seed,
        )
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(
        f"augmented {manifest['documents']} docs × {len(manifest['augmentations'])} transforms "
        f"= {manifest['generated']} outputs -> {Path(args.out) / 'augmentation_manifest.json'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

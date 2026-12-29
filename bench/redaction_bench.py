#!/usr/bin/env python3
"""Redaction-improvement benchmark for every OCR engine and redactor version.

The three redactor versions are fixed:

* ``v1`` — local LFM3 1.7B redactor (``skanllm_core.editors.FlowEditor``)
* ``v2`` — local Nanbeige 4.3 3B redactor
* ``v3`` — DeepSeek V4.1 Flash from ``opencode-go`` (subagent reviewer/redactor)

For every OCR engine already benchmarked in ``bench/results/models/<engine>``
and every redactor version the script runs five benchmark iterations.  A block
of five runs is followed by a review: the stronger reviewer analyses the
differences, reduces inequalities between versions and emits a correction set
split into the target structure:

    core/                  shared prompt rules + safe post rules
    ocr/<engine>/          OCR-engine-specific rules
    redactor/<version>/    redactor-specific snippet / rules

Two execution modes are supported:

* ``--mode improvement`` (legacy, fast): script replay + model-proposed correction
  rules; ``prompt_rules`` do not change page outputs in this mode.
* ``--mode flow`` (real per-redactor breakdown): v1/v2 call the local
  ``FlowEditor`` per page and v3 uses ``SubagentFlowEditor`` (one opencode-go
  DeepSeek subagent decision per FlowEditor task); every version runs five
  independent iterations on the same pages.

``--correction-scope isolated`` (default) keeps a separate correction store per
``(engine, version)`` at ``ocr/<engine>/<version>/corrections.json`` so versions
never inherit each other's rules; ``shared`` preserves the legacy cumulative
global stores.  Global ``core/``, ``ocr/<engine>/`` and ``redactor/<version>/``
files are published at summary time as aggregate views.  Without a live
opencode-go reviewer (``--review-mode deterministic``) a small deterministic
analyser emits the same structure from the measured error deltas.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import hashlib
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Iterator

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

sys.path.insert(0, str(BENCH))

from _common import (  # noqa: E402
    CORPUS,
    RESULTS,
    clean_line,
    fold_text,
    load_json,
    strip_markup,
    write_json,
)

from skanllm_core.editors import FlowEditor as _FlowEditor  # noqa: E402
from skanllm_core.editors.json_repair import parse_json_object as _parse_json_object  # noqa: E402

DEFAULT_OCR_RESULTS = RESULTS / "models"
DEFAULT_OUT = RESULTS / "redaction"
DEFAULT_URL = os.environ.get("BENCH_OCR_URL", "http://127.0.0.1:18080/v1")
DEEPSEEK_MODEL = os.environ.get("BENCH_DEEPSEEK_MODEL", "opencode-go/deepseek-v4.1-flash")
REVIEWS_PER_CYCLE = 5
CORRECTION_SCOPES = ("isolated", "shared")
DEFAULT_CORRECTION_SCOPE = "isolated"
PLACEHOLDER_VALUES = {
    "shared rule",
    "engine-specific rule",
    "small individual rule",
    "allowed_rule_name",
    "short snippet",
    "short diagnosis",
    "v1/v2",
    "string",
    "<string>",
    "rule",
    "prompt rule",
    "post rule",
    "concrete rule",
    "example",
    "example rule",
    "placeholder",
    "todo",
    "n/a",
    "none",
    "null",
    "empty",
    "no rule",
}

REDACTOR_VERSIONS = {
    "v1": {
        "key": "v1",
        "kind": "local",
        "editor_key": "lfm3-1.7b",
        "label": "LFM3 1.7B Q4_K_M",
        "model": "hf://LiquidAI/LFM3-1.7B-GGUF:Q4_K_M",
    },
    "v2": {
        "key": "v2",
        "kind": "local",
        "editor_key": "nanbeige-4.3-3b",
        "label": "Nanbeige 4.3 3B Q4_K_M",
        "model": "hf://prithivMLmods/Nanbeige4.3-3B-GGUF:Q4_K_M",
    },
    "v3": {
        "key": "v3",
        "kind": "subagent",
        "editor_key": "",
        "label": "DeepSeek V4.1 Flash (opencode-go)",
        "model": DEEPSEEK_MODEL,
    },
}

# Post rules the reviewer may select.  They are deterministic, conservative and
# act on the rendered page markdown after the regular fix flow.
POST_RULES = {
    "strip_special_tokens": "Remove leftover model special tokens such as <|Section-Header|>.",
    "dedupe_repeated_lines": (
        "Collapse identical consecutive lines and repeated content lines (normalized text of "
        "12+ characters), keeping the first occurrence."
    ),
    "drop_standalone_page_number": (
        "Drop a standalone 1-4 digit line only when the page has exactly one such line (table-safe), "
        "plus 'Page N' margin markers."
    ),
    "collapse_spaced_punctuation": "Remove whitespace between a word/digit and .,;:!?.",
    "normalize_bullet_markers": "Replace bullet glyphs (•, ▪, ◦) at line start with '-'.",
    "normalize_typographic_dashes_quotes": (
        "Fold typographic single/double quotes to ASCII quotes and dash variants to '-'."
    ),
    "strip_invisible_control_chars": (
        "Remove zero-width, bidi-control, soft-hyphen, BOM and non-printing control characters."
    ),
    "collapse_repeated_spaces_inside_lines": (
        "Collapse runs of spaces/tabs inside each line while preserving leading indentation and line breaks."
    ),
    "join_hyphenated_linebreaks": (
        "Join an alphabetic word split with '-' at a line end when the next line starts lowercase."
    ),
}


IMPROVEMENT_SAFE_POST_RULES = ("collapse_spaced_punctuation",)

_TYPOGRAPHIC_FOLD = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "‚": "'",
        "‛": "'",
        "“": '"',
        "”": '"',
        "„": '"',
        "‟": '"',
        "‐": "-",
        "‑": "-",
        "‒": "-",
        "–": "-",
        "—": "-",
        "―": "-",
        "−": "-",
    }
)
_INVISIBLE_CONTROL_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]"
)


def _collapse_spaces_in_line(line: str) -> str:
    prefix_match = re.match(r"[ \t]*", line)
    prefix = prefix_match.group(0) if prefix_match else ""
    body = line[len(prefix):]
    return prefix + re.sub(r"[ \t]{2,}", " ", body)


def apply_post_rules(markdown: str, names: list[str]) -> str:
    text = markdown
    for name in names:
        if name == "strip_special_tokens":
            text = re.sub(r"(?:<|&lt;)\|[^|<>]{1,60}\|(?:>|&gt;)\s*", "", text)
        elif name == "dedupe_repeated_lines":
            lines: list[str] = []
            previous = None
            seen_long: set[str] = set()
            for line in text.splitlines():
                stripped = line.strip()
                if stripped and stripped == previous:
                    continue
                key = fold_text(clean_line(strip_markup(line)))
                if len(key) >= 12:
                    if key in seen_long:
                        continue
                    seen_long.add(key)
                lines.append(line)
                previous = stripped
            text = "\n".join(lines) + ("\n" if text.endswith("\n") else "")
        elif name == "drop_standalone_page_number":
            lines = text.splitlines()
            numeric = [
                index
                for index, line in enumerate(lines)
                if re.fullmatch(r"\s*[-–—]?\s*\d{1,4}\s*[-–—]?\s*", line)
            ]
            page_markers = {
                index
                for index, line in enumerate(lines)
                if re.fullmatch(r"\s*(?:page|p\.?)\s*\d{1,4}\s*", line, re.IGNORECASE)
            }
            drop = set(page_markers)
            if len(numeric) == 1:
                drop.update(numeric)
            if drop:
                text = "\n".join(line for index, line in enumerate(lines) if index not in drop)
                if markdown.endswith("\n") and not text.endswith("\n"):
                    text += "\n"
        elif name == "collapse_spaced_punctuation":
            text = re.sub(r"(?<=[\w\)\]])[ \t]+([.,;:!?])", r"\1", text)
        elif name == "normalize_bullet_markers":
            text = "\n".join(
                re.sub(r"^(\s*)[•●▪◦‣⁃]\s+", r"\1- ", line) for line in text.splitlines()
            ) + ("\n" if text.endswith("\n") else "")
        elif name == "normalize_typographic_dashes_quotes":
            text = text.translate(_TYPOGRAPHIC_FOLD)
        elif name == "strip_invisible_control_chars":
            text = _INVISIBLE_CONTROL_RE.sub("", text)
        elif name == "collapse_repeated_spaces_inside_lines":
            lines = [_collapse_spaces_in_line(line) for line in text.splitlines()]
            text = "\n".join(lines) + ("\n" if text.endswith("\n") else "")
        elif name == "join_hyphenated_linebreaks":
            text = re.sub(
                r"(?<=[A-Za-z])-[ \t]*\n[ \t]*(?=[a-z])",
                "",
                text,
            )
    return text


def is_placeholder_text(value) -> bool:
    text = " ".join(str(value or "").split())
    key = text.strip(" .\"'`").casefold()
    return (
        not text
        or key in PLACEHOLDER_VALUES
        or (text.startswith("<") and text.endswith(">"))
    )


def clean_rules(value, *, allowed: set[str] | None = None) -> list[str]:
    """Keep short, non-empty unique strings; optionally restrict to a catalog."""

    result: list[str] = []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return result
    for item in value:
        if not isinstance(item, str):
            continue
        text = " ".join(item.split())
        if not text or len(text) > 600 or is_placeholder_text(text):
            continue
        if allowed is not None and text not in allowed:
            continue
        if text not in result:
            result.append(text)
    return result


def empty_corrections() -> dict:
    return {"prompt_rules": [], "post_rules": []}


def merge_corrections(target: dict, incoming: dict) -> dict:
    if not isinstance(incoming, dict):
        incoming = {}
    target.setdefault("prompt_rules", [])
    target.setdefault("post_rules", [])
    for rule in clean_rules(incoming.get("prompt_rules")):
        if rule not in target["prompt_rules"]:
            target["prompt_rules"].append(rule)
    for name in clean_rules(incoming.get("post_rules"), allowed=set(POST_RULES)):
        if name not in target["post_rules"]:
            target["post_rules"].append(name)
    if isinstance(incoming.get("snippet"), str) and incoming["snippet"].strip():
        target["snippet"] = incoming["snippet"].strip()[:1200]
    return target


def load_corrections(path: Path) -> dict:
    if not path.is_file():
        return empty_corrections()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty_corrections()
    return merge_corrections(empty_corrections(), data)


def empty_correction_store(engine: str = "", version: str = "") -> dict:
    return {
        "schema": "skanllm-redaction-corrections-v1",
        "engine": engine,
        "version": version,
        "core": empty_corrections(),
        "ocr": empty_corrections(),
        "redactor": empty_corrections(),
    }


def isolated_corrections_path(out: Path, engine: str, version: str) -> Path:
    """One correction store per (OCR engine, redactor version)."""

    return out / "ocr" / engine / version / "corrections.json"


def load_correction_store(path: Path, engine: str = "", version: str = "") -> dict:
    store = empty_correction_store(engine, version)
    if not path.is_file():
        return store
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return store
    if not isinstance(raw, dict):
        return store
    for layer in ("core", "ocr", "redactor"):
        merge_corrections(store[layer], raw.get(layer) or {})
    return store


def save_correction_store(path: Path, store: dict) -> None:
    write_json(path, store)


def parse_versions(value: str) -> list[dict]:
    keys = [item.strip() for item in value.split(",") if item.strip()]
    versions = []
    for key in keys:
        if key not in REDACTOR_VERSIONS:
            raise SystemExit(f"nieznana wersja redaktora: {key} (dostępne: {', '.join(REDACTOR_VERSIONS)})")
        versions.append(dict(REDACTOR_VERSIONS[key]))
    return versions


def correction_paths(out: Path, engine: str, version: str, isolated: bool = False) -> dict[str, Path]:
    if isolated:
        base = isolated_corrections_path(out, engine, version).parent / "corrections"
        return {
            "core": base / "core.json",
            "ocr": base / "ocr.json",
            "redactor": base / "redactor.json",
        }
    return {
        "core": out / "core" / "corrections.json",
        "ocr": out / "ocr" / engine / "corrections.json",
        "redactor": out / "redactor" / version / "corrections.json",
    }


def active_corrections(out: Path, engine: str, version: str, isolated: bool = False) -> dict:
    merged = empty_corrections()
    if isolated:
        store = load_correction_store(isolated_corrections_path(out, engine, version), engine, version)
        for layer in ("core", "ocr", "redactor"):
            merge_corrections(merged, store[layer])
        return merged
    paths = correction_paths(out, engine, version)
    for path in paths.values():
        merge_corrections(merged, load_corrections(path))
    return merged


def correction_metrics(report: dict | None) -> dict:
    """Extract the comparable metrics used to accept or roll back corrections."""

    if not report:
        return {}
    return {
        "errors": int(report.get("errors") or 0),
        "tests": int(report.get("tests") or 0),
        "tests_passed": int(report.get("tests_passed") or 0),
        "mean_cer": report.get("mean_cer"),
        "mean_wer": report.get("mean_wer"),
    }


def _metric_number(value) -> float:
    return float(value) if value is not None else float("inf")


def correction_rank(report: dict | None) -> tuple:
    """Lower is better: fewer failed tests/errors first, then CER/WER."""

    metrics = correction_metrics(report)
    if not metrics:
        return (float("inf"),)
    return (
        metrics["tests"] - metrics["tests_passed"],
        metrics["errors"],
        _metric_number(metrics["mean_cer"]),
        _metric_number(metrics["mean_wer"]),
    )


def metric_degraded(candidate: dict | None, baseline: dict | None) -> bool:
    """True when a candidate worsens any primary metric compared with baseline."""

    cand = correction_metrics(candidate)
    base = correction_metrics(baseline)
    if not cand or not base:
        return False
    if cand["errors"] > base["errors"]:
        return True
    if cand["tests_passed"] < base["tests_passed"]:
        return True
    for key in ("mean_cer", "mean_wer"):
        cand_value, base_value = cand.get(key), base.get(key)
        if cand_value is not None and base_value is not None and float(cand_value) > float(base_value) + 1e-9:
            return True
    return False


def metric_better(candidate: dict | None, baseline: dict | None) -> bool:
    if not baseline:
        return bool(correction_metrics(candidate))
    if not correction_metrics(candidate):
        return False
    if metric_degraded(candidate, baseline):
        return False
    return correction_rank(candidate) < correction_rank(baseline)


def correction_store_snapshot(out: Path, engine: str, version: str, isolated: bool = False) -> dict:
    if isolated:
        return {
            "isolated": copy.deepcopy(
                load_correction_store(isolated_corrections_path(out, engine, version), engine, version)
            )
        }
    return {
        "shared": {
            layer: copy.deepcopy(load_corrections(path))
            for layer, path in correction_paths(out, engine, version).items()
        }
    }


def restore_correction_store(
    out: Path, engine: str, version: str, snapshot: dict, isolated: bool = False
) -> None:
    if isolated:
        save_correction_store(isolated_corrections_path(out, engine, version), snapshot["isolated"])
        return
    shared = snapshot.get("shared") or {}
    for layer, path in correction_paths(out, engine, version).items():
        write_json(path, shared.get(layer) or empty_corrections())


def merge_review_corrections(current: dict, review: dict, engine: str, version: str) -> dict:
    candidate = {
        "prompt_rules": list(current.get("prompt_rules") or []),
        "post_rules": list(current.get("post_rules") or []),
    }
    if current.get("snippet"):
        candidate["snippet"] = current["snippet"]
    merge_corrections(candidate, review.get("core") or {})
    merge_corrections(candidate, (review.get("ocr") or {}).get(engine) or {})
    merge_corrections(candidate, (review.get("redactor") or {}).get(version) or {})
    return candidate


def evaluate_post_rules_on_cache(
    *,
    base_cache: dict | None,
    diff_cache: dict | None,
    doc_dirs: list[Path],
    engine: str,
    post_rules: list[str],
    cache_lock: threading.Lock | None = None,
) -> dict | None:
    """Replay candidate post rules on cached base markdown without rerunning OCR/flow."""

    if not base_cache:
        return None
    import diff as diff_mod

    reports: list[dict] = []
    lock = cache_lock or contextlib.nullcontext()
    with tempfile.TemporaryDirectory(prefix="redaction-accept-") as directory:
        pages_dir = Path(directory) / "pages"
        for doc_dir in doc_dirs:
            dataset = doc_dir.parent.name
            key = (engine, dataset, doc_dir.name)
            if key not in base_cache:
                continue
            base_markdown, blocks_payload, _flow = base_cache[key]
            markdown = apply_post_rules(base_markdown, post_rules)
            blocks_blob = (
                json.dumps(blocks_payload, ensure_ascii=False, sort_keys=True)
                if blocks_payload is not None
                else ""
            )
            cache_key = (
                dataset,
                doc_dir.name,
                hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
                hashlib.sha256(blocks_blob.encode("utf-8")).hexdigest(),
            )
            with lock:
                cached = diff_cache.get(cache_key) if diff_cache is not None else None
            if cached is None:
                target_dir = pages_dir / dataset / doc_dir.name
                target_dir.mkdir(parents=True, exist_ok=True)
                (target_dir / "ocr.md").write_text(markdown, encoding="utf-8")
                if blocks_payload is not None:
                    write_json(target_dir / "blocks.json", blocks_payload)
                else:
                    (target_dir / "blocks.json").unlink(missing_ok=True)
                report = diff_mod.analyse_document(doc_dir, pages_dir, "ocr.md", "blocks.json")
                if diff_cache is not None:
                    with lock:
                        diff_cache[cache_key] = report
            else:
                report = cached
            reports.append(report)
    if not reports:
        return None
    data = diff_mod.aggregate(reports, model="candidate")
    errors = sum(len(item.get("errors") or []) for item in reports if "error" not in item)
    errors += sum(1 for item in reports if "error" in item)
    return {
        "mean_cer": data.get("mean_cer"),
        "mean_wer": data.get("mean_wer"),
        "errors": errors,
        "tests": sum((item.get("tests") or {}).get("total", 0) for item in reports if "error" not in item),
        "tests_passed": sum(
            (item.get("tests") or {}).get("passed", 0) for item in reports if "error" not in item
        ),
        "errors_by_kind": data.get("errors_by_kind") or {},
    }


def prompt_overlay_text(corrections: dict) -> str:
    rules = corrections.get("prompt_rules", [])
    if not rules:
        return ""
    lines = ["Additional benchmark correction rules (follow them strictly):"]
    lines.extend(f"- {rule}" for rule in rules)
    return "\n".join(lines)


@contextlib.contextmanager
def prompt_overlay(extra: str) -> Iterator[None]:
    """Append benchmark correction rules to the shared redactor system prompt."""

    if not extra:
        yield
        return
    from skanllm_redactor import rules as redactor_rules

    original = redactor_rules.SYSTEM_RULES
    redactor_rules.SYSTEM_RULES = original.rstrip() + "\n\n" + extra.strip() + "\n"
    try:
        yield
    finally:
        redactor_rules.SYSTEM_RULES = original


def discover_engines(ocr_results: Path) -> list[str]:
    if not ocr_results.is_dir():
        return []
    engines = []
    for engine_dir in sorted(ocr_results.iterdir()):
        if not engine_dir.is_dir() or engine_dir.name.startswith("_"):
            continue
        if any(engine_dir.glob("*/*/ocr.md")):
            engines.append(engine_dir.name)
    return engines


def discover_docs(corpus: Path, datasets: list[str], docs: list[str], chunks: list[str]) -> list[Path]:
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
        if chunks:
            try:
                meta_data = json.loads(meta.read_text(encoding="utf-8"))
            except ValueError:
                meta_data = {}
            chunk = str(meta_data.get("chunk") or "")
            if not any(chunk == item or chunk.startswith(item) for item in chunks):
                continue
        found.append(doc_dir)
    return found


def select_prompt_eval_docs(doc_dirs: list[Path], limit: int) -> list[Path]:
    """Pick a deterministic, evenly spread probe subset for real redactor prompt evaluation."""

    if limit <= 0 or not doc_dirs:
        return []
    if len(doc_dirs) <= limit:
        return list(doc_dirs)
    if limit == 1:
        return [doc_dirs[len(doc_dirs) // 2]]
    last = len(doc_dirs) - 1
    indices = []
    for slot in range(limit):
        index = round(slot * last / (limit - 1))
        if not indices or index != indices[-1]:
            indices.append(index)
    return [doc_dirs[index] for index in indices]


def _remove_title(markdown: str) -> str:
    lines = markdown.splitlines()
    if lines and lines[0].startswith("# "):
        return "\n".join(lines[1:]).strip() + "\n"
    return markdown.strip() + "\n"


def redact_document(
    doc_dir: Path,
    result_dir: Path,
    *,
    validator=None,
    post_rules: list[str] | None = None,
) -> tuple[str, dict | None, dict]:
    """Run the post-OCR redaction flow on one saved OCR result and return artifacts."""

    from skanllm_core.export import ExportDocument
    from skanllm_core.flow import fix_document_flow
    from skanllm_core.markdown import document_to_markdown, text_pages_to_markdown
    from replay import blocks_payload, markdown_for, replay_blocks

    name = f"{doc_dir.name}.png"
    blocks_path = result_dir / "blocks.json"
    payload = load_json(blocks_path) if blocks_path.is_file() else None
    blocks = replay_blocks(payload) if payload and payload.get("blocks") else None
    raw_path = result_dir / "ocr.md"
    raw_markdown = raw_path.read_text(encoding="utf-8") if raw_path.is_file() else ""
    if blocks:
        document = ExportDocument(name=name, pages=[(None, blocks)], layout=True)
    else:
        document = ExportDocument(name=name, pages=[], markdown_pages=[raw_markdown.strip()])
    report = fix_document_flow(document, validator=validator, validate_order=True)
    if document.pages:
        markdown = markdown_for(document)
        out_blocks = blocks_payload(document)
    else:
        markdown = _remove_title(text_pages_to_markdown(name, document.markdown_pages or []))
        out_blocks = None
    markdown = apply_post_rules(markdown, post_rules or [])
    flow = {
        "repeated_removed": report.repeated_removed,
        "blocks_merged": report.blocks_merged,
        "pages_reordered": report.pages_reordered,
        "headings": report.headings,
        "scanned_toc_removed": report.scanned_toc_removed,
        "dialogue_unlisted": report.dialogue_unlisted,
        "demoted": getattr(report, "demoted", 0),
        "model_requests": report.model_requests,
        "llm_skipped": report.llm_skipped,
    }
    return markdown, out_blocks, flow


def _sample_errors(reports: list[dict], limit: int = 16) -> list[dict]:
    samples: list[dict] = []
    seen_kinds: dict[str, int] = {}
    for report in sorted(reports, key=lambda item: -(item.get("metrics") or {}).get("errors", 0)):
        for error in (report.get("errors") or []):
            kind = str(error.get("kind") or "")
            if seen_kinds.get(kind, 0) >= 3:
                continue
            seen_kinds[kind] = seen_kinds.get(kind, 0) + 1
            samples.append(
                {
                    "dataset": report.get("dataset"),
                    "doc": report.get("doc"),
                    "kind": kind,
                    "severity": error.get("severity"),
                    "detail": str(error.get("detail") or "")[:180],
                    "gt": str(error.get("gt") or "")[:180],
                    "ocr": str(error.get("ocr") or "")[:180],
                }
            )
            if len(samples) >= limit:
                return samples
    return samples


def _compact_documents(reports: list[dict]) -> list[dict]:
    rows = []
    for report in reports:
        if "error" in report:
            rows.append({"dataset": report["dataset"], "doc": report["doc"], "error": report["error"]})
            continue
        metrics = report.get("metrics") or {}
        tests = report.get("tests") or {}
        rows.append(
            {
                "dataset": report["dataset"],
                "doc": report["doc"],
                "cer": metrics.get("cer"),
                "wer": metrics.get("wer"),
                "order_score": metrics.get("order_score"),
                "errors": metrics.get("errors", 0),
                "error_score": metrics.get("error_score"),
                "tests": tests.get("total", 0),
                "tests_passed": tests.get("passed", 0),
            }
        )
    return rows


def write_iteration_report(iteration_dir: Path, report: dict) -> None:
    lines = [
        f"# Redakcja {report['engine']} / {report['version']} / iteracja {report['iteration']}",
        "",
        f"- model: `{report['model']}`",
        f"- strony: {report['docs']}",
        f"- tryb: `{report.get('mode')}` (zakres korekt: {report.get('correction_scope')})",
        f"- reguły promptu efektywne: {'tak' if report.get('prompt_rules_effective') else 'nie'}",
        f"- średni CER: {report.get('mean_cer')} (mediana {report.get('median_cer')})",
        f"- średni WER: {report.get('mean_wer')} (mediana {report.get('median_wer')})",
        f"- testy: {report.get('tests_passed', 0)}/{report.get('tests', 0)}",
        f"- błędy: {report.get('errors', 0)}",
        f"- czas: {report.get('elapsed_s', 0)} s",
        "",
        "| błąd | liczba |",
        "| --- | ---: |",
    ]
    for kind, count in (report.get("errors_by_kind") or {}).items():
        lines.append(f"| `{kind}` | {count} |")
    (iteration_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_iteration(
    *,
    engine: str,
    version: dict,
    iteration: int,
    doc_dirs: list[Path],
    ocr_results: Path,
    iteration_dir: Path,
    corrections: dict,
    validator=None,
    validator_factory=None,
    flow_workers: int = 1,
    keep_pages: bool = False,
    diff_cache: dict | None = None,
    base_cache: dict | None = None,
    cache_lock: threading.Lock | None = None,
    mode: str = "improvement",
    correction_scope: str = "shared",
    verbose: bool = True,
) -> dict:
    import diff as diff_mod

    started = time.time()
    pages_dir = iteration_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    workers = max(1, int(flow_workers or 1))
    lock = cache_lock or threading.Lock()
    created_validators: list = []
    validator_lock = threading.Lock()
    post_rules = list(corrections.get("post_rules") or [])

    eligible: list[tuple[Path, str, Path]] = []
    for doc_dir in doc_dirs:
        dataset = doc_dir.parent.name
        result_dir = ocr_results / engine / dataset / doc_dir.name
        if not (result_dir / "ocr.md").is_file():
            continue
        eligible.append((doc_dir, dataset, result_dir))

    def _resolve_validator():
        current = validator_factory() if validator_factory is not None else validator
        if current is not None:
            with validator_lock:
                created_validators.append(current)
        return current

    def _process_doc(doc_dir: Path, dataset: str, result_dir: Path) -> dict:
        try:
            current_editor = _resolve_validator()
            target_dir = pages_dir / dataset / doc_dir.name
            cache_key_base = (engine, dataset, doc_dir.name)
            with lock:
                cached_base = base_cache.get(cache_key_base) if base_cache is not None else None
            if cached_base is not None:
                base_markdown, blocks_payload, flow = cached_base
                markdown = apply_post_rules(base_markdown, post_rules)
            else:
                markdown, blocks_payload, flow = redact_document(
                    doc_dir,
                    result_dir,
                    validator=current_editor,
                    post_rules=None if base_cache is not None else post_rules,
                )
                if base_cache is not None:
                    with lock:
                        base_cache[cache_key_base] = (markdown, blocks_payload, flow)
                    markdown = apply_post_rules(markdown, post_rules)
            blocks_blob = (
                json.dumps(blocks_payload, ensure_ascii=False, sort_keys=True)
                if blocks_payload is not None
                else ""
            )
            cache_key = (
                dataset,
                doc_dir.name,
                hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
                hashlib.sha256(blocks_blob.encode("utf-8")).hexdigest(),
            )
            with lock:
                cached = diff_cache.get(cache_key) if diff_cache is not None else None
            if cached is None or keep_pages:
                target_dir.mkdir(parents=True, exist_ok=True)
                (target_dir / "ocr.md").write_text(markdown, encoding="utf-8")
                if blocks_payload is not None:
                    write_json(target_dir / "blocks.json", blocks_payload)
                else:
                    (target_dir / "blocks.json").unlink(missing_ok=True)
                report = diff_mod.analyse_document(doc_dir, pages_dir, "ocr.md", "blocks.json")
                if diff_cache is not None:
                    with lock:
                        diff_cache[cache_key] = report
            else:
                report = cached
            return {"report": report, "flow": flow, "error": None}
        except Exception as error:  # noqa: BLE001 - one page must not stop the benchmark
            message = f"{type(error).__name__}: {error}"
            return {
                "report": {"dataset": dataset, "doc": doc_dir.name, "error": message[:800]},
                "flow": None,
                "error": message,
            }

    if workers > 1 and len(eligible) > 1:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [
                executor.submit(_process_doc, doc_dir, dataset, result_dir)
                for doc_dir, dataset, result_dir in eligible
            ]
            results: list[dict] = []
            for future, (doc_dir, dataset, _result_dir) in zip(futures, eligible):
                try:
                    results.append(future.result())
                except Exception as error:  # noqa: BLE001 - defensive per-page isolation
                    message = f"{type(error).__name__}: {error}"
                    results.append(
                        {
                            "report": {"dataset": dataset, "doc": doc_dir.name, "error": message[:800]},
                            "flow": None,
                            "error": message,
                        }
                    )
    else:
        results = [_process_doc(*item) for item in eligible]

    reports: list[dict] = []
    flows: list[dict] = []
    for (doc_dir, dataset, _result_dir), result in zip(eligible, results):
        if result["error"] is not None:
            print(
                f"ERROR {engine}/{version['key']}/i{iteration}/{dataset}/{doc_dir.name}: {result['error']}",
                file=sys.stderr,
            )
        reports.append(result["report"])
        if result["flow"] is not None:
            flows.append(result["flow"])

    if validator_factory is None and validator is not None:
        created_validators.append(validator)
    editor_requests = 0
    seen_validators: set[int] = set()
    for item in created_validators:
        if id(item) in seen_validators:
            continue
        seen_validators.add(id(item))
        editor_requests += int(getattr(item, "total_requests", 0) or 0)
    validator_used = any(item is not None for item in created_validators)
    prompt_rules_effective = bool(mode == "flow" and validator_used)

    model_name = version["label"]
    data = diff_mod.aggregate(reports, model=model_name)
    compact = {
        key: value
        for key, value in data.items()
        if key not in {"reports"}
    }
    compact.update(
        {
            "engine": engine,
            "version": version["key"],
            "version_label": version["label"],
            "iteration": iteration,
            "mode": mode,
            "correction_scope": correction_scope,
            "validator_used": bool(validator_used),
            "prompt_rules_effective": prompt_rules_effective,
            "flow_workers": workers,
            "post_rules": post_rules,
            "prompt_rules": list(corrections.get("prompt_rules") or []),
            "model_requests": editor_requests,
            "flow_totals": {
                key: sum(int(flow.get(key) or 0) for flow in flows)
                for key in (
                    "repeated_removed",
                    "blocks_merged",
                    "pages_reordered",
                    "headings",
                    "dialogue_unlisted",
                    "demoted",
                )
            },
            "documents": _compact_documents(reports),
            "samples": _sample_errors([item for item in reports if "error" not in item]),
            "tests": sum((item.get("tests") or {}).get("total", 0) for item in reports if "error" not in item),
            "tests_passed": sum((item.get("tests") or {}).get("passed", 0) for item in reports if "error" not in item),
            "errors": sum(len(item.get("errors") or []) for item in reports if "error" not in item)
            + sum(1 for item in reports if "error" in item),
            "elapsed_s": round(time.time() - started, 2),
        }
    )
    write_json(iteration_dir / "report.json", compact)
    write_iteration_report(iteration_dir, compact)
    if not keep_pages:
        shutil.rmtree(pages_dir, ignore_errors=True)
    elif diff_cache is not None:
        # final iteration keeps the rendered pages for inspection
        pass
    if verbose:
        print(
            f"{engine}/{version['key']}/i{iteration}: pages={compact['docs']} "
            f"CER={compact.get('mean_cer')} WER={compact.get('mean_wer')} "
            f"tests={compact.get('tests_passed', 0)}/{compact.get('tests', 0)} "
            f"errors={compact.get('errors', 0)} ({compact['elapsed_s']}s)",
            flush=True,
        )
    return compact


def _metric_delta(previous: dict | None, current: dict) -> dict | None:
    if not previous:
        return None
    return {
        "cer": round((current.get("mean_cer") or 0) - (previous.get("mean_cer") or 0), 4),
        "wer": round((current.get("mean_wer") or 0) - (previous.get("mean_wer") or 0), 4),
        "errors": int(current.get("errors") or 0) - int(previous.get("errors") or 0),
        "tests_passed": int(current.get("tests_passed") or 0) - int(previous.get("tests_passed") or 0),
    }


def deterministic_review(
    engine: str,
    version: dict,
    engine_reports: dict[str, list[dict]],
    current_iteration: int,
) -> dict:
    """Fallback reviewer: derive conservative rules from error-kind deltas."""

    current_rows = engine_reports.get(version["key"], [])
    latest = current_rows[-1] if current_rows else {}
    previous = current_rows[0] if len(current_rows) > 1 else None
    counts = latest.get("errors_by_kind") or {}
    rules: list[str] = []
    post_rules: list[str] = list(IMPROVEMENT_SAFE_POST_RULES)
    if counts.get("extra_text", 0) > 0:
        rules.append("Do not treat running headers, footers or page numbers as body paragraphs; omit them.")
        rules.append("Keep body text exactly once; do not duplicate repeated lines.")
        post_rules.extend(["dedupe_repeated_lines", "drop_standalone_page_number"])
    if counts.get("wrong_heading_levels", 0) > 0:
        rules.append("Use headings only for real titles; running headers and short body lines are not headings.")
    if counts.get("column_order", 0) > 0:
        rules.append("Read multi-column pages one column at a time, never interleave columns.")
    if counts.get("joined_paragraphs", 0) > 0:
        rules.append("Reject merges that join two different paragraphs or a heading with body text.")
    if counts.get("lost_lists_tables", 0) > 0:
        rules.append("Preserve every list item and table cell; do not collapse list items into paragraphs.")
    if counts.get("special_token_artefacts", 0) > 0:
        rules.append("Never emit model special tokens or HTML comments in the redacted text.")
        post_rules.append("strip_special_tokens")
    if counts.get("spacing_in_numbers_hyphens", 0) > 0:
        rules.append("Remove stray whitespace before punctuation and inside numbers.")
        post_rules.append("collapse_spaced_punctuation")
    if counts.get("duplicate_block", 0) > 0:
        rules.append("Never repeat a line or block that appears once on the page.")
        post_rules.append("dedupe_repeated_lines")
    if counts.get("test_present_fail", 0) > 0:
        rules.append("Keep every printed line, caption, note and table cell present in the page text.")
    if counts.get("test_order_fail", 0) > 0:
        rules.append("Preserve the printed reading order of columns, headers and captions.")
    if counts.get("test_table_cell_fail", 0) > 0:
        rules.append("Preserve table rows and cells in reading order; never drop cell text.")
    if counts.get("test_absent_fail", 0) > 0:
        rules.append("Do not add absent running headers, footers or standalone page numbers.")
        post_rules.append("drop_standalone_page_number")
    # Compare against weaker versions already evaluated for this engine.
    comparisons = {}
    for other_key, rows in engine_reports.items():
        if other_key == version["key"] or not rows:
            continue
        other = rows[-1]
        comparisons[other_key] = {
            "cer_delta": round((latest.get("mean_cer") or 0) - (other.get("mean_cer") or 0), 4),
            "wer_delta": round((latest.get("mean_wer") or 0) - (other.get("mean_wer") or 0), 4),
            "errors_delta": int(latest.get("errors") or 0) - int(other.get("errors") or 0),
        }
    core_rules = rules[:3]
    individual = rules[3:] or ["Follow the shared correction rules strictly."]
    return {
        "schema": "skanllm-redaction-review-v1",
        "engine": engine,
        "version": version["key"],
        "iteration": current_iteration,
        "reviewer": {"kind": "deterministic-fallback", "model": "rule-analyzer"},
        "analysis": (
            f"{engine}/{version['key']} iteration {current_iteration}: "
            f"CER={latest.get('mean_cer')} WER={latest.get('mean_wer')} "
            f"errors={latest.get('errors', 0)} tests={latest.get('tests_passed', 0)}/{latest.get('tests', 0)}."
        ),
        "differences": [
            {"compared_to": key, **value} for key, value in comparisons.items()
        ],
        "iteration_delta": _metric_delta(previous, latest) if previous else None,
        "core": {
            "prompt_rules": clean_rules(core_rules),
            "post_rules": clean_rules(post_rules, allowed=set(POST_RULES)),
        },
        "ocr": {
            engine: {
                "prompt_rules": [],
                "post_rules": [],
            }
        },
        "redactor": {
            version["key"]: {
                "prompt_rules": clean_rules(individual),
                "post_rules": [],
                "snippet": f"{version['key']} ({version['label']}): " + " ".join(individual[:2]),
            }
        },
    }


def _review_payload(engine: str, version: dict, engine_reports: dict[str, list[dict]],
                    current_iteration: int, latest: dict, *, compact: bool = False) -> dict:
    previous_versions = {
        key: {
            "label": REDACTOR_VERSIONS.get(key, {}).get("label", key),
            "latest": {
                key2: rows[-1].get(key2)
                for key2 in ("mean_cer", "mean_wer", "errors", "tests_passed", "tests", "errors_by_kind")
            } if rows else None,
        }
        for key, rows in engine_reports.items()
    }
    iterations = [
        {
            "iteration": row.get("iteration"),
            "mean_cer": row.get("mean_cer"),
            "mean_wer": row.get("mean_wer"),
            "errors": row.get("errors"),
            "tests_passed": row.get("tests_passed"),
            "tests": row.get("tests"),
            "errors_by_kind": row.get("errors_by_kind"),
        }
        for row in engine_reports.get(version["key"], [])
    ]
    sample_limit = 6 if compact else 12
    payload = {
        "engine": engine,
        "version": version["key"],
        "version_label": version["label"],
        "iteration": current_iteration,
        "iterations": iterations,
        "versions": previous_versions,
        "latest": {
            "mean_cer": latest.get("mean_cer"),
            "mean_wer": latest.get("mean_wer"),
            "errors": latest.get("errors"),
            "tests_passed": latest.get("tests_passed"),
            "tests": latest.get("tests"),
            "errors_by_kind": latest.get("errors_by_kind"),
            "samples": (latest.get("samples") or [])[:sample_limit],
        },
        "allowed_post_rules": (
            dict(POST_RULES) if compact else list(POST_RULES)
        ),
    }
    if compact:
        payload["versions"] = {
            key: {"label": item["label"], "latest": item["latest"]}
            for key, item in previous_versions.items()
            if item.get("latest")
        }
    return payload


def _review_contract(engine: str, version: str) -> str:
    return (
        'Return exactly one complete JSON object with keys "analysis", "differences", "core", '
        f'"ocr" and "redactor", with no markdown fences or text outside it. "core" has '
        '"prompt_rules" and "post_rules" arrays. '
        f'"ocr" is an object keyed by "{engine}" with the same two arrays. '
        f'"redactor" is an object keyed by "{version}" with "prompt_rules", '
        '"post_rules" arrays and a "snippet" string. '
        'Every prompt_rules entry must be a concrete correction-rule sentence grounded in '
        'the measured errors_by_kind and samples; never emit a field name, placeholder text '
        'or an empty rule. Prompt rules are appended to the redactor system prompt and must target '
        'structural redactor tasks only (reorder, merge, image_break, list, dialogue, heading, metadata): '
        'reading order, block merges/splits, list nesting, dialogue detection, heading levels and metadata. '
        'Do not ask the model to transcribe missing text, delete or deduplicate text, or fix spelling/punctuation; '
        'the redactor may only decide structure, never wording. Keep rules general and short, without '
        'document-specific phrases from samples. post_rules may contain only exact names from allowed_post_rules. '
        '"differences" is an array of objects with compared_to, cer_delta, wer_delta and errors_delta. '
        'Keep the response compact so it is not cut off: at most 6 core prompt_rules, '
        '4 ocr prompt_rules, 4 redactor prompt_rules, one short sentence per rule, and a '
        'snippet of at most 240 characters. Always emit every closing quote, bracket and brace.'
    )


def build_review_prompt(engine: str, version: dict, engine_reports: dict[str, list[dict]],
                        current_iteration: int, latest: dict) -> str:
    payload = _review_payload(
        engine, version, engine_reports, current_iteration, latest, compact=False
    )
    return (
        "You review an OCR redaction benchmark. Do not call tools. "
        "Analyse differences between redactor versions and iterations, reduce inequalities, "
        "and derive a shared correction set for redactor models plus optional small individual snippets. "
        f"{_review_contract(engine, version['key'])} "
        "Fill the prompt rules with real, concrete structural rules derived from the measured errors. "
        f"Input JSON:\n{json.dumps(payload, ensure_ascii=False)}"
    )


def build_local_review_prompt(engine: str, version: dict, engine_reports: dict[str, list[dict]],
                              current_iteration: int, latest: dict) -> str:
    payload = _review_payload(
        engine, version, engine_reports, current_iteration, latest, compact=True
    )
    return (
        "You improve an OCR redaction pipeline. Do not call tools. "
        "Study the measured error counts and samples below, then write concrete structural prompt rules "
        "for the redactor tasks and safe post rules where appropriate. "
        f"{_review_contract(engine, version['key'])} "
        "Write at least 2 core prompt_rules, at least 1 ocr prompt_rule for this engine and "
        "at least 1 redactor prompt_rule for this version. "
        f"Input JSON:\n{json.dumps(payload, ensure_ascii=False)}"
    )

_TRUNCATION_MARKER = re.compile(r"(?:\.\.\.|…)?\s*\[truncated\]", re.IGNORECASE)


def _json_tail_state(text: str) -> tuple[list[str], bool, bool]:
    """Return open JSON containers, whether a string is open, and escape state."""

    stack: list[str] = []
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            stack.append(char)
        elif char in "}]":
            if stack and (
                (char == "}" and stack[-1] == "{") or (char == "]" and stack[-1] == "[")
            ):
                stack.pop()
    return stack, in_string, escaped


def _closers_for(stack: list[str]) -> str:
    return "".join("}" if item == "{" else "]" for item in reversed(stack))


def _close_truncated_json(segment: str) -> list[str]:
    """Build candidate repairs that close a JSON object cut off before its end."""

    candidates: list[str] = []
    base = segment.rstrip()
    # Drop a provider truncation marker from the cut-off string/value.
    base = _TRUNCATION_MARKER.sub("", base).rstrip()
    stack, in_string, escaped = _json_tail_state(base)
    if not stack and not in_string:
        return candidates
    closed = base
    if in_string:
        if escaped and closed.endswith("\\"):
            closed = closed[:-1]
        closed += '"'
    else:
        while closed.endswith((",", ":")):
            closed = closed[:-1].rstrip()
    if not closed:
        return candidates
    stack, _, _ = _json_tail_state(closed)
    candidates.append(closed + _closers_for(stack))

    # If the cut landed mid key/member, drop the incomplete trailing member and retry.
    prefix = segment.rstrip()
    for _ in range(8):
        in_string = False
        escaped = False
        last_comma = -1
        for index, char in enumerate(prefix):
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == ",":
                last_comma = index
        if last_comma <= 0:
            break
        prefix = prefix[:last_comma].rstrip()
        candidate = prefix
        stack, in_string, escaped = _json_tail_state(candidate)
        if in_string:
            if escaped and candidate.endswith("\\"):
                candidate = candidate[:-1]
            candidate += '"'
        stack, _, _ = _json_tail_state(candidate)
        candidate += _closers_for(stack)
        if candidate not in candidates:
            candidates.append(candidate)
    return candidates


def _repair_truncated_json(text: str) -> dict | None:
    start = text.find("{")
    if start < 0:
        return None
    segment = text[start:]
    for candidate in _close_truncated_json(segment):
        try:
            data = json.loads(candidate, strict=False)
        except (json.JSONDecodeError, TypeError, ValueError):
            data = _parse_json_object(candidate)
        if isinstance(data, dict):
            return data
    return None


_REVIEW_TOP_LEVEL_KEYS = re.compile(
    r'(?=,\s*"(?:analysis|differences|core|ocr|redactor)"\s*:)'
)


def _repair_missing_section_braces(text: str) -> dict | None:
    """Repair a missing ``}`` before a top-level review section.

    Nanbeige sometimes closes ``ocr`` only at the end of the reply, leaving
    ``redactor`` nested inside ``ocr``.  Re-closing the open section before the
    next top-level key keeps both layers addressable.
    """

    start = text.find("{")
    if start < 0:
        return None
    segment = text[start:]
    for match in _REVIEW_TOP_LEVEL_KEYS.finditer(segment):
        position = match.start()
        stack, in_string, _ = _json_tail_state(segment[:position])
        if in_string or len(stack) <= 1:
            continue
        # Close enough open containers so the following key returns to root.
        for count in range(len(stack) - 1, 0, -1):
            patched = (
                segment[:position]
                + _closers_for(stack[-count:])
                + segment[position:]
            )
            candidates = [patched, *_close_truncated_json(patched)]
            for candidate in candidates:
                try:
                    data = json.loads(candidate, strict=False)
                except (json.JSONDecodeError, TypeError, ValueError):
                    data = _parse_json_object(candidate)
                if isinstance(data, dict):
                    return data
    return None


def _has_misnested_review_sections(parsed: dict) -> bool:
    top = {str(key).strip().casefold() for key in parsed}
    for container in ("core", "ocr", "redactor"):
        value = parsed.get(container)
        if not isinstance(value, dict):
            continue
        nested = {str(key).strip().casefold() for key in value}
        for section in _REVIEW_LAYER_NAMES:
            if section in nested and section not in top:
                return True
    return False


def _extract_json(text: str) -> dict | None:
    if not isinstance(text, str) or not text.strip():
        return None
    parsed = _parse_json_object(text)
    if parsed is not None:
        if _has_misnested_review_sections(parsed):
            repaired = _repair_missing_section_braces(text)
            if repaired is not None:
                return repaired
        return parsed
    repaired = _repair_missing_section_braces(text)
    if repaired is not None:
        return repaired
    repaired = _repair_truncated_json(text)
    if repaired is not None:
        return repaired
    return None


def call_subagent_text(
    prompt: str,
    model: str = DEEPSEEK_MODEL,
    *,
    timeout: float = 180.0,
    cwd: str | Path = "/tmp/opencode",
) -> str:
    """Run one non-interactive request through the opencode-go subagent CLI."""

    try:
        executable = shutil.which("opencode")
    except OSError as error:
        raise RuntimeError(f"opencode CLI lookup failed: {error}") from error
    if not executable:
        raise RuntimeError("opencode CLI not found")
    command = [executable, "run", "--model", model, "--format", "json", prompt]
    workdir = Path(cwd)
    try:
        workdir.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise RuntimeError(f"subagent workdir unavailable: {error}") from error
    try:
        timeout_value = max(0.01, float(timeout if timeout is not None else 180.0))
    except (TypeError, ValueError) as error:
        raise RuntimeError(f"invalid subagent timeout: {timeout!r}") from error
    try:
        result = subprocess.run(
            command,
            cwd=str(workdir),
            capture_output=True,
            text=True,
            timeout=timeout_value,
        )
    except subprocess.TimeoutExpired as error:
        details = error.stderr or error.stdout or ""
        if isinstance(details, bytes):
            details = details.decode("utf-8", errors="replace")
        suffix = f": {str(details)[-300:]}" if details else ""
        raise RuntimeError(f"subagent timed out after {timeout_value:g}s{suffix}") from error
    except RuntimeError:
        raise
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(f"subagent process failed: {type(error).__name__}: {error}") from error
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or f"exit {result.returncode}")[-500:])
    texts: list[str] = []
    raw_lines: list[str] = []
    for line in (result.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            raw_lines.append(line)
            continue
        if not isinstance(event, dict):
            raw_lines.append(line)
            continue
        if event.get("type") == "text":
            part = event.get("part") or {}
            if isinstance(part.get("text"), str):
                texts.append(part["text"])
        elif event.get("type") == "error":
            error = event.get("error") or event.get("part") or {}
            message = error.get("message") if isinstance(error, dict) else str(error)
            raise RuntimeError(f"subagent error: {str(message or error)[-500:]}")
    if texts:
        # Text events may split one JSON document into chunks; concatenate without
        # inserting newlines that could break a token or string in the middle.
        return "".join(texts)
    return "\n".join(raw_lines)


_REVIEW_RETRY_SUFFIX = (
    "\n\nYour previous reply was cut off or was not one complete JSON object. "
    "Return the full review again as a single compact, valid JSON object only, with no prose "
    "or markdown fences. Use at most 6 core prompt_rules, 4 ocr prompt_rules and 4 redactor "
    "prompt_rules, keep the snippet under 240 characters, and emit every closing quote, "
    "bracket and brace before ending."
)


def _reviewer_json_usable(parsed: dict | None) -> bool:
    if not isinstance(parsed, dict) or not parsed:
        return False
    return any(
        key in parsed for key in ("analysis", "differences", "core", "ocr", "redactor")
    )


def call_deepseek_review(
    prompt: str, model: str, timeout: float = 180.0, retries: int = 1
) -> dict | None:
    attempts = max(0, int(retries)) + 1
    last_text = ""
    for attempt in range(attempts):
        request_prompt = prompt if attempt == 0 else prompt + _REVIEW_RETRY_SUFFIX
        last_text = call_subagent_text(request_prompt, model, timeout=timeout)
        parsed = _extract_json(last_text)
        if _reviewer_json_usable(parsed):
            return parsed
    raise RuntimeError(
        f"reviewer did not return JSON after {attempts} attempt(s): "
        f"{last_text[-300:] if last_text else ''}"
    )


class SubagentFlowEditor(_FlowEditor):
    """FlowEditor-compatible adapter backed by a per-task opencode-go subagent.

    ``skanllm_core.flow.fix_document_flow`` calls the same methods it calls on
    the local LFM/Nanbeige ``FlowEditor`` (headings, order_page, list_levels,
    merge_pairs, image_breaks, metadata).  Each decision is a separate
    non-interactive subagent call returning the JSON object required by the
    task prompt.  This makes v3 a real per-page redactor rather than only a
    reviewer/correction proposer.
    """

    def __init__(
        self,
        model: str = DEEPSEEK_MODEL,
        label: str = "DeepSeek V4.1 Flash (opencode-go)",
        *,
        max_requests: int | None = None,
        timeout: float = 180.0,
        workdir: str | Path = "/tmp/opencode",
    ):
        super().__init__("http://127.0.0.1:9/v1", model=model, label=label, max_requests=max_requests)
        self.subagent_timeout = float(timeout)
        self.subagent_workdir = Path(workdir)

    def _request(self, payload: dict) -> dict:
        if self.max_requests is not None and self.total_requests >= self.max_requests:
            raise RuntimeError(f"{self.label}: przekroczono limit {self.max_requests} zapytań redaktora.")
        messages = payload.get("messages") or []
        prompt = "\n\n".join(str(message.get("content") or "") for message in messages)
        prompt = (
            "You are a non-interactive OCR redactor decision subagent. Do not call tools. "
            "Return exactly one JSON object for the task below, with no prose or markdown fences.\n\n"
            + prompt
        )
        self.request_count += 1
        self.total_requests += 1
        try:
            text = call_subagent_text(
                prompt,
                self.model,
                timeout=self.subagent_timeout,
                cwd=self.subagent_workdir,
            )
        except RuntimeError:
            raise
        except Exception as error:  # noqa: BLE001 - FlowEditor methods fall back on RuntimeError
            raise RuntimeError(
                f"{self.label}: subagent call failed: {type(error).__name__}: {error}"
            ) from error
        data = _extract_json(text)
        if data is None:
            raise RuntimeError(f"{self.label} nie zwrócił obiektu JSON: {text[-300:]}")
        return data


FLOW_WORKERS_CAP = 8
FLOW_CTX_SIZE_CAP = 131072


def flow_server_config(
    base_ctx_size: int | None,
    *,
    flow_workers: int = 1,
    engine_workers: int = 1,
) -> dict:
    """Derive safe local-server parallelism and context size for concurrent flow."""

    requested = max(1, int(flow_workers or 1)) * max(1, int(engine_workers or 1))
    parallel = min(requested, FLOW_WORKERS_CAP)
    base_ctx = max(1024, int(base_ctx_size or 8192))
    ctx_size = min(base_ctx * parallel, max(FLOW_CTX_SIZE_CAP, base_ctx))
    return {"parallel": parallel, "ctx_size": ctx_size}


def make_flow_validator(version: dict, args, url: str, spec):
    """Create the real per-page redactor for ``--mode flow``."""

    if not getattr(args, "redactor_model", True):
        return None
    if version.get("kind") == "local":
        if spec is None:
            return None
        return _FlowEditor(
            url,
            spec.reference,
            spec.label,
            spec=spec,
            max_requests=getattr(args, "max_requests", None),
        )
    if version.get("kind") == "subagent":
        return SubagentFlowEditor(
            model=version.get("model") or DEEPSEEK_MODEL,
            label=version.get("label") or "DeepSeek V4.1 Flash (opencode-go)",
            max_requests=getattr(args, "max_requests", None),
            timeout=getattr(args, "subagent_timeout", 180.0),
        )
    return None


def flow_validator_factory(version: dict, args, url: str, spec):
    """Build a callable that creates a fresh validator for each document."""

    def factory():
        return make_flow_validator(version, args, url, spec)

    return factory


def local_review_response_format(engine: str, version: str) -> dict:
    allowed_post_rules = sorted(POST_RULES)

    def rule_schema(*, redactor: bool = False) -> dict:
        properties = {
            "prompt_rules": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "string"},
                "description": (
                    "Concrete correction-rule sentences grounded in the measured errors and samples."
                ),
            },
            "post_rules": {
                "type": "array",
                "items": {"type": "string", "enum": allowed_post_rules},
                "description": "Exact allowed deterministic post-rule names, or an empty array.",
            },
        }
        required = ["prompt_rules", "post_rules"]
        if redactor:
            properties["snippet"] = {
                "type": "string",
                "description": "Concrete short reminder for this redactor, or empty string.",
            }
            required.append("snippet")
        return {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        }

    schema = {
        "type": "object",
        "properties": {
            "analysis": {
                "type": "string",
                "description": "Short diagnosis grounded in errors_by_kind and samples.",
            },
            "differences": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "compared_to": {"type": "string"},
                        "cer_delta": {"type": "number"},
                        "wer_delta": {"type": "number"},
                        "errors_delta": {"type": "integer"},
                    },
                    "required": ["compared_to", "cer_delta", "wer_delta", "errors_delta"],
                    "additionalProperties": False,
                },
            },
            "core": rule_schema(),
            "ocr": {
                "type": "object",
                "properties": {engine: rule_schema()},
                "required": [engine],
                "additionalProperties": False,
            },
            "redactor": {
                "type": "object",
                "properties": {version: rule_schema(redactor=True)},
                "required": [version],
                "additionalProperties": False,
            },
        },
        "required": ["core", "ocr", "redactor"],
        "additionalProperties": False,
    }
    return {
        "type": "json_schema",
        "json_schema": {"name": "redaction_review", "strict": True, "schema": schema},
    }


_REVIEW_LAYER_NAMES = ("core", "ocr", "redactor")
_REVIEW_METADATA_NAMES = ("analysis", "differences", "iteration_delta")
_REVIEW_LAYER_FIELD_NAMES = (
    "prompt_rules",
    "promptrules",
    "prompt",
    "post_rules",
    "postrules",
    "post",
    "snippet",
    "individual_snippet",
)


def _parse_nested_json_value(value):
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return value
        if stripped.startswith("[") and stripped.endswith("]"):
            try:
                parsed = json.loads(stripped)
            except ValueError:
                return value
            return parsed if isinstance(parsed, list) else value
        if "{" in stripped and (
            stripped.startswith("{") or "```" in stripped or stripped.startswith("<")
        ):
            parsed = _parse_json_object(stripped)
            if parsed is not None:
                return parsed
    return value


def _lookup_casefold(mapping: dict, names: tuple[str, ...]):
    if not isinstance(mapping, dict):
        return None, None
    lowered = {str(key).strip().casefold(): (key, value) for key, value in mapping.items()}
    for name in names:
        if name in lowered:
            return lowered[name]
    return None, None


def _rules_value(value) -> list:
    value = _parse_nested_json_value(value)
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return list(value)
    return []


def _layer_from_value(value) -> dict:
    value = _parse_nested_json_value(value)
    if isinstance(value, dict):
        layer: dict = {}
        _, prompt = _lookup_casefold(
            value, ("prompt_rules", "promptrules", "prompt", "rules")
        )
        if prompt is not None:
            layer["prompt_rules"] = _rules_value(prompt)
        _, post = _lookup_casefold(value, ("post_rules", "postrules", "post"))
        if post is not None:
            layer["post_rules"] = _rules_value(post)
        _, snippet = _lookup_casefold(value, ("snippet", "individual_snippet"))
        if snippet is not None:
            layer["snippet"] = str(snippet)
        return layer
    if isinstance(value, list):
        return {"prompt_rules": _rules_value(value)}
    if isinstance(value, str) and value.strip():
        return {"prompt_rules": [value.strip()]}
    return {}


def _is_layer_value(value) -> bool:
    value = _parse_nested_json_value(value)
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return bool(value) and all(isinstance(item, str) for item in value)
    if not isinstance(value, dict):
        return False
    for name in _REVIEW_LAYER_FIELD_NAMES + ("rules",):
        if _lookup_casefold(value, (name,))[0] is not None:
            return True
    return False


def _normalize_named_layer_map(value, primary_key: str) -> dict:
    value = _parse_nested_json_value(value)
    if _is_layer_value(value):
        return {primary_key: _layer_from_value(value)} if primary_key else {}
    if isinstance(value, list):
        if value and all(isinstance(item, str) for item in value) and primary_key:
            return {primary_key: {"prompt_rules": list(value)}}
        merged: dict = {}
        for item in value:
            candidate = _normalize_named_layer_map(item, primary_key)
            for key, layer in candidate.items():
                merged.setdefault(key, layer)
        return merged
    if not isinstance(value, dict):
        return {}
    layers: dict = {}
    for key, entry in value.items():
        parsed = _parse_nested_json_value(entry)
        if not _is_layer_value(parsed):
            continue
        layer = _layer_from_value(parsed)
        if layer:
            layers[str(key)] = layer
    if not layers:
        return {}
    if primary_key:
        key, _ = _lookup_casefold(layers, (primary_key.casefold(),))
        if key is not None:
            return {primary_key: layers[key]}
        if len(layers) == 1:
            only = next(iter(layers.values()))
            return {primary_key: only}
    return layers


def _extract_direct_review(mapping: dict, engine: str, version: str) -> dict:
    review: dict = {}
    _, analysis = _lookup_casefold(mapping, ("analysis", "summary", "diagnosis"))
    if analysis is not None:
        review["analysis"] = str(analysis)
    _, differences = _lookup_casefold(mapping, ("differences", "diffs"))
    differences = _parse_nested_json_value(differences)
    if isinstance(differences, list):
        review["differences"] = differences
    _, delta = _lookup_casefold(mapping, ("iteration_delta",))
    if delta is not None:
        review["iteration_delta"] = delta

    _, core_value = _lookup_casefold(mapping, ("core", "core_rules", "shared", "shared_rules"))
    if core_value is not None:
        core = _layer_from_value(core_value)
        if core:
            review["core"] = core

    _, ocr_value = _lookup_casefold(mapping, ("ocr", "ocr_specific", "ocr_rules"))
    if ocr_value is not None:
        ocr = _normalize_named_layer_map(ocr_value, engine)
        if ocr:
            review["ocr"] = ocr

    _, redactor_value = _lookup_casefold(
        mapping, ("redactor", "redactor_specific", "redactor_rules", "versions")
    )
    if redactor_value is not None:
        redactor = _normalize_named_layer_map(redactor_value, version)
        if redactor:
            review["redactor"] = redactor

    if not any(name in review for name in _REVIEW_LAYER_NAMES) and _is_layer_value(mapping):
        layer = _layer_from_value(mapping)
        if layer:
            if "snippet" in layer and version:
                review["redactor"] = {version: layer}
            else:
                review["core"] = layer

    if engine and "ocr" not in review:
        _, engine_value = _lookup_casefold(mapping, (engine.casefold(),))
        if engine_value is not None and _is_layer_value(engine_value):
            layer = _layer_from_value(engine_value)
            if layer:
                review["ocr"] = {engine: layer}

    if version and "redactor" not in review:
        _, version_value = _lookup_casefold(mapping, (version.casefold(),))
        if version_value is not None and _is_layer_value(version_value):
            layer = _layer_from_value(version_value)
            if layer:
                review["redactor"] = {version: layer}

    # Recover sections that landed inside another section after a malformed
    # brace repair (for example redactor nested inside ocr).
    if "redactor" not in review and ocr_value is not None:
        parsed_ocr = _parse_nested_json_value(ocr_value)
        if isinstance(parsed_ocr, dict):
            _, nested = _lookup_casefold(
                parsed_ocr, ("redactor", "redactor_specific", "redactor_rules")
            )
            if nested is not None:
                redactor = _normalize_named_layer_map(nested, version)
                if redactor:
                    review["redactor"] = redactor
    if "ocr" not in review and redactor_value is not None:
        parsed_redactor = _parse_nested_json_value(redactor_value)
        if isinstance(parsed_redactor, dict):
            _, nested = _lookup_casefold(
                parsed_redactor, ("ocr", "ocr_specific", "ocr_rules")
            )
            if nested is not None:
                ocr = _normalize_named_layer_map(nested, engine)
                if ocr:
                    review["ocr"] = ocr
    return review


def _review_score(review: dict) -> int:
    if not isinstance(review, dict):
        return 0
    score = 0
    if isinstance(review.get("core"), dict) and review["core"]:
        score += 4
    if isinstance(review.get("ocr"), dict) and review["ocr"]:
        score += 4
    if isinstance(review.get("redactor"), dict) and review["redactor"]:
        score += 4
    if str(review.get("analysis") or "").strip():
        score += 1
    if isinstance(review.get("differences"), list) and review["differences"]:
        score += 1
    return score


def _coerce_review_json(raw, engine: str = "", version: str = "") -> dict:
    """Repair partial, nested or enveloped local review JSON into canonical layers."""

    node = _parse_nested_json_value(raw)
    if isinstance(node, list):
        best: dict = {}
        for item in node:
            candidate = _coerce_review_json(item, engine, version)
            if _review_score(candidate) > _review_score(best):
                best = candidate
            elif candidate and best:
                for key, value in candidate.items():
                    if key not in best or not best[key]:
                        best[key] = value
        return best
    if not isinstance(node, dict):
        return {}

    direct = _extract_direct_review(node, engine, version)
    if any(name in direct for name in _REVIEW_LAYER_NAMES):
        return direct

    handled_keys = {
        "analysis", "summary", "diagnosis", "differences", "diffs", "iteration_delta",
        "core", "core_rules", "shared", "shared_rules", "ocr", "ocr_specific", "ocr_rules",
        "redactor", "redactor_specific", "redactor_rules", "versions",
        *_REVIEW_LAYER_FIELD_NAMES, "rules",
    }
    if engine:
        handled_keys.add(engine.casefold())
    if version:
        handled_keys.add(version.casefold())

    best_child: dict = {}
    for key, value in node.items():
        if str(key).strip().casefold() in handled_keys:
            continue
        parsed = _parse_nested_json_value(value)
        if not isinstance(parsed, (dict, list)):
            continue
        candidate = _coerce_review_json(parsed, engine, version)
        if _review_score(candidate) > _review_score(best_child):
            best_child = candidate
    if best_child and any(name in best_child for name in _REVIEW_LAYER_NAMES):
        merged = dict(best_child)
        for meta in _REVIEW_METADATA_NAMES:
            value = direct.get(meta)
            if value not in (None, "", []):
                merged[meta] = value
        return merged
    if _review_score(direct) > 0:
        return direct
    return best_child


def _review_has_any_content(review: dict) -> bool:
    if not isinstance(review, dict):
        return False
    if any(isinstance(review.get(name), dict) and review.get(name) for name in _REVIEW_LAYER_NAMES):
        return True
    if str(review.get("analysis") or "").strip():
        return True
    if isinstance(review.get("differences"), list) and review["differences"]:
        return True
    return False


def call_local_improver(prompt: str, url: str, spec, *, engine: str = "", version: str = "") -> dict | None:
    from skanllm_core.editors import FlowEditor

    editor = FlowEditor(url, spec.reference, spec.label, spec=spec)
    payload = {
        "model": editor.model,
        "messages": [{"role": "user", "content": prompt}],
        **editor._generation(1024),
        "chat_template_kwargs": {"enable_thinking": False},
    }
    if engine and version:
        payload["response_format"] = local_review_response_format(engine, version)
    # The package client only accepts strict JSON or its single-root-brace
    # repair.  Local models can omit a brace before a review section (Nanbeige
    # nests redactor inside ocr); canonicalize bench-repaired output before the
    # client parses it so valid layers are not mistaken for invalid JSON.
    complete_chat = getattr(editor, "_complete_chat", None)
    if callable(complete_chat):
        def complete_with_repair(current_payload):
            raw = complete_chat(current_payload)
            parsed = _extract_json(raw)
            if isinstance(parsed, dict):
                coerced = _coerce_review_json(parsed, engine, version)
                if any(
                    isinstance(coerced.get(name), dict) and coerced.get(name)
                    for name in _REVIEW_LAYER_NAMES
                ):
                    return json.dumps(parsed, ensure_ascii=False)
            return raw

        editor._complete_chat = complete_with_repair
    data = editor._request(payload)
    if isinstance(data, str):
        repaired = _extract_json(data)
        if repaired is None:
            raise RuntimeError("local improver returned invalid JSON")
        data = repaired
    review = _coerce_review_json(data, engine, version)
    if not _review_has_any_content(review):
        raise RuntimeError("local improver JSON has no review layer objects")
    return review



def normalize_review(raw: dict, engine: str, version: dict, iteration: int, reviewer_kind: str) -> dict:
    raw = _coerce_review_json(raw, engine, str(version.get("key") or ""))
    core = {}
    merge_corrections(core, raw.get("core") or {})
    ocr_raw = raw.get("ocr") if isinstance(raw.get("ocr"), dict) else {}
    ocr = {}
    merge_corrections(ocr, ocr_raw.get(engine) or {})
    red_raw = raw.get("redactor") if isinstance(raw.get("redactor"), dict) else {}
    red_entry = red_raw.get(version["key"]) or red_raw.get("shared") or {}
    if not isinstance(red_entry, dict):
        red_entry = {}
    redactor = {}
    merge_corrections(redactor, red_entry)
    snippet = str((red_entry or {}).get("snippet") or "").strip()
    if snippet and _TRUNCATION_MARKER.search(snippet):
        snippet = _TRUNCATION_MARKER.sub("", snippet).strip(" ,;:-")
    if is_placeholder_text(snippet):
        snippet = ""
    differences = raw.get("differences")
    if not isinstance(differences, list):
        differences = []
    analysis = str(raw.get("analysis") or "").strip()
    if is_placeholder_text(analysis):
        analysis = ""
    return {
        "schema": "skanllm-redaction-review-v1",
        "engine": engine,
        "version": version["key"],
        "iteration": iteration,
        "reviewer": {
            "kind": reviewer_kind,
            "model": (
                DEEPSEEK_MODEL
                if reviewer_kind == "deepseek-subagent"
                else version["model"]
                if reviewer_kind == "local-improver"
                else "rule-analyzer"
            ),
        },
        "analysis": analysis[:1600],
        "differences": differences[:20],
        "iteration_delta": raw.get("iteration_delta"),
        "core": core,
        "ocr": {engine: ocr},
        "redactor": {
            version["key"]: {
                **redactor,
                "snippet": snippet[:1200],
            }
        },
    }


def review_has_usable_rules(review: dict) -> bool:
    engine = review.get("engine", "")
    version = review.get("version", "")
    layers = (
        review.get("core") or {},
        (review.get("ocr") or {}).get(engine) or {},
        (review.get("redactor") or {}).get(version) or {},
    )
    return any(layer.get("prompt_rules") or layer.get("post_rules") for layer in layers)


def merge_seed_rules(review: dict, seed: dict, *, engine: str, version: str) -> dict:
    """Fill missing/blank rules from deterministic ground truth without dropping valid local ones."""

    merge_corrections(review["core"], seed.get("core") or {})
    merge_corrections(review["ocr"].setdefault(engine, {}), (seed.get("ocr") or {}).get(engine) or {})
    redactor = review["redactor"].setdefault(version, {})
    merge_corrections(redactor, (seed.get("redactor") or {}).get(version) or {})
    if not redactor.get("snippet"):
        seed_snippet = ((seed.get("redactor") or {}).get(version) or {}).get("snippet") or ""
        if seed_snippet:
            redactor["snippet"] = str(seed_snippet)[:1200]
    if not review.get("analysis"):
        review["analysis"] = str(seed.get("analysis") or "")[:1600]
    if not review.get("differences"):
        review["differences"] = list(seed.get("differences") or [])[:20]
    if not review.get("iteration_delta"):
        review["iteration_delta"] = seed.get("iteration_delta")
    review["review_recovery"] = "deterministic-rule-seed"
    return review


def _review_seed_layers(engine: str, version: dict, seed: dict) -> dict:
    return {
        "core": seed.get("core") or {},
        "ocr": {engine: (seed.get("ocr") or {}).get(engine) or {}},
        "redactor": {
            version["key"]: (seed.get("redactor") or {}).get(version["key"]) or {}
        },
    }


def local_review_retry_prompt(
    prompt: str,
    engine: str,
    version: dict,
    seed: dict,
    previous_raw: dict | None,
) -> str:
    seed_layers = _review_seed_layers(engine, version, seed)
    previous = ""
    if isinstance(previous_raw, dict):
        previous = json.dumps(previous_raw, ensure_ascii=False)[:1500]
    return (
        prompt
        + "\n\nYour previous JSON had only empty or placeholder rules"
        + (f":\n{previous}" if previous else ".")
        + " Rewrite the full JSON object now with concrete rules grounded in the measured errors. "
        + "Use or refine these concrete candidate rules derived from the same error counts:\n"
        + json.dumps(seed_layers, ensure_ascii=False)
        + "\nEach prompt_rules array must be non-empty and must not contain field names or placeholders."
    )


def local_review_json_retry_prompt(
    prompt: str, engine: str, version: dict, seed: dict
) -> str:
    """Retry prompt when the local model returned malformed or truncated JSON."""

    seed_layers = _review_seed_layers(engine, version, seed)
    return (
        prompt
        + _REVIEW_RETRY_SUFFIX
        + "\nKeep the object grounded and complete for core, "
        + f'ocr["{engine}"] and redactor["{version["key"]}"]. '
        + "Use or refine these concrete candidate rules derived from the same error counts:\n"
        + json.dumps(seed_layers, ensure_ascii=False)
    )


def obtain_local_review(
    *,
    prompt: str,
    url: str,
    spec,
    engine: str,
    version: dict,
    engine_reports: dict[str, list[dict]],
    iteration: int,
) -> dict:
    latest = engine_reports[version["key"]][-1]
    seed = deterministic_review(engine, version, engine_reports, iteration)
    previous_row = (
        engine_reports[version["key"]][0]
        if len(engine_reports[version["key"]]) > 1
        else None
    )
    raw: dict | None = None
    last_error: Exception | None = None
    for attempt in range(2):
        if attempt == 0:
            attempt_prompt = prompt
        elif raw is not None:
            attempt_prompt = local_review_retry_prompt(prompt, engine, version, seed, raw)
        else:
            attempt_prompt = local_review_json_retry_prompt(prompt, engine, version, seed)
        try:
            result = call_local_improver(
                attempt_prompt, url, spec, engine=engine, version=version["key"]
            )
            if not isinstance(result, dict):
                raise RuntimeError("local improver returned no JSON")
            raw = result
            raw.setdefault("iteration_delta", _metric_delta(previous_row, latest))
            review = normalize_review(raw, engine, version, iteration, "local-improver")
            if review_has_usable_rules(review):
                return review
            last_error = RuntimeError("local improver returned no usable correction rules")
        except Exception as error:  # noqa: BLE001 - retry/repair local model output
            last_error = error
    if isinstance(raw, dict):
        review = normalize_review(raw, engine, version, iteration, "local-improver")
        return merge_seed_rules(review, seed, engine=engine, version=version["key"])
    raise last_error or RuntimeError("local improver returned no usable correction rules")


def review_markdown(review: dict) -> str:
    lines = [
        f"# Review {review['engine']} / {review['version']} / iteracja {review['iteration']}",
        "",
        f"- reviewer: **{review['reviewer']['kind']}** (`{review['reviewer']['model']}`)",
        f"- analiza: {review['analysis']}",
        "- różnice:",
    ]
    if review.get("differences"):
        for item in review["differences"]:
            lines.append(f"  - {item}")
    else:
        lines.append("  - brak wcześniejszych wersji do porównania")
    if review.get("iteration_delta"):
        lines.append(f"- delta iteracji: {review['iteration_delta']}")
    lines += ["", "## Core", ""]
    for rule in review["core"].get("prompt_rules", []):
        lines.append(f"- prompt: {rule}")
    for rule in review["core"].get("post_rules", []):
        lines.append(f"- post: `{rule}`")
    lines += ["", "## OCR-engine-specific", ""]
    ocr = review["ocr"].get(review["engine"], {})
    for rule in ocr.get("prompt_rules", []):
        lines.append(f"- prompt: {rule}")
    for rule in ocr.get("post_rules", []):
        lines.append(f"- post: `{rule}`")
    lines += ["", "## Redactor-specific", ""]
    red = review["redactor"].get(review["version"], {})
    for rule in red.get("prompt_rules", []):
        lines.append(f"- prompt: {rule}")
    for rule in red.get("post_rules", []):
        lines.append(f"- post: `{rule}`")
    if red.get("snippet"):
        lines += ["", f"Snippet: `{red['snippet']}`"]
    acceptance = review.get("correction_acceptance")
    if isinstance(acceptance, dict):
        lines += ["", f"- akceptacja korekt: {'tak' if acceptance.get('accepted') else 'nie'}"]
        if acceptance.get("reason"):
            lines.append(f"- powód odrzucenia: {acceptance['reason']}")
        if acceptance.get("rejected_post_rules"):
            lines.append(f"- odrzucone reguły post: {', '.join(acceptance['rejected_post_rules'])}")
    return "\n".join(lines) + "\n"


def persist_review(
    out: Path,
    review: dict,
    *,
    prefix: str = "review",
    isolated: bool = False,
    apply_corrections: bool = True,
) -> None:
    engine = review["engine"]
    version = review["version"]
    updates = {
        "core": review.get("core") or {},
        "ocr": (review.get("ocr") or {}).get(engine) or {},
        "redactor": (review.get("redactor") or {}).get(version) or {},
    }
    if apply_corrections:
        if isolated:
            path = isolated_corrections_path(out, engine, version)
            store = load_correction_store(path, engine, version)
            for layer, incoming in updates.items():
                merge_corrections(store[layer], incoming)
            save_correction_store(path, store)
        else:
            paths = correction_paths(out, engine, version)
            for key, incoming in updates.items():
                path = paths[key]
                stored = load_corrections(path)
                merge_corrections(stored, incoming)
                write_json(path, stored)
    review_dir = out / "ocr" / engine / version / "review"
    review_dir.mkdir(parents=True, exist_ok=True)
    stamp = f"{prefix}-i{review['iteration']:02d}"
    write_json(review_dir / f"{stamp}.json", review)
    (review_dir / f"{stamp}.md").write_text(review_markdown(review), encoding="utf-8")


def _filter_review_post_rules(review: dict, accepted_rules: set[str], engine: str, version: str) -> dict:
    filtered = copy.deepcopy(review)
    layers = [filtered.get("core") or {}]
    ocr = filtered.get("ocr")
    if isinstance(ocr, dict) and isinstance(ocr.get(engine), dict):
        layers.append(ocr[engine])
    redactor = filtered.get("redactor")
    if isinstance(redactor, dict) and isinstance(redactor.get(version), dict):
        layers.append(redactor[version])
    for layer in layers:
        if isinstance(layer, dict) and "post_rules" in layer:
            layer["post_rules"] = [
                rule for rule in (layer.get("post_rules") or []) if rule in accepted_rules
            ]
    return filtered


def _filter_review_prompt_rules(review: dict, allowed_rules: set[str], engine: str, version: str) -> dict:
    filtered = copy.deepcopy(review)
    layers = [filtered.get("core") or {}]
    ocr = filtered.get("ocr")
    if isinstance(ocr, dict) and isinstance(ocr.get(engine), dict):
        layers.append(ocr[engine])
    redactor = filtered.get("redactor")
    if isinstance(redactor, dict) and isinstance(redactor.get(version), dict):
        layers.append(redactor[version])
    for layer in layers:
        if isinstance(layer, dict) and "prompt_rules" in layer:
            layer["prompt_rules"] = [
                rule for rule in (layer.get("prompt_rules") or []) if rule in allowed_rules
            ]
    return filtered


def _ensure_review_post_rules(review: dict, required: tuple[str, ...], engine: str, version: str) -> dict:
    review = copy.deepcopy(review)
    core = review.setdefault("core", {})
    if not isinstance(core, dict):
        core = {}
        review["core"] = core
    existing: set[str] = set()
    layers = [core]
    ocr = review.get("ocr")
    if isinstance(ocr, dict) and isinstance(ocr.get(engine), dict):
        layers.append(ocr[engine])
    redactor = review.get("redactor")
    if isinstance(redactor, dict) and isinstance(redactor.get(version), dict):
        layers.append(redactor[version])
    for layer in layers:
        if isinstance(layer, dict):
            existing.update(layer.get("post_rules") or [])
    added = [rule for rule in required if rule not in existing]
    if added:
        core["post_rules"] = list(core.get("post_rules") or []) + added
    return review


def finalize_review(
    *,
    out: Path,
    review: dict,
    engine: str,
    version: dict,
    isolated: bool,
    prefix: str,
    execution_mode: str = "improvement",
    baseline_report: dict | None = None,
    evaluator=None,
    prompt_evaluator=None,
    prompt_only: bool = False,
) -> dict:
    """Apply metric-guided acceptance/pruning before persisting a review."""

    current = active_corrections(out, engine, version["key"], isolated)
    if prompt_only:
        review = _filter_review_post_rules(review, set(), engine, version["key"])
    elif execution_mode == "improvement":
        review = _ensure_review_post_rules(
            review, IMPROVEMENT_SAFE_POST_RULES, engine, version["key"]
        )
    candidate = merge_review_corrections(current, review, engine, version["key"])
    baseline = correction_metrics(baseline_report)
    decision: dict = {"accepted": True, "baseline": baseline}
    apply_corrections = True
    if execution_mode == "improvement" and baseline:
        current_posts = list(current.get("post_rules") or [])
        candidate_posts = list(candidate.get("post_rules") or [])
        added_posts = [rule for rule in candidate_posts if rule not in current_posts]
        if added_posts and evaluator is not None:
            full_report = evaluator(candidate_posts)
            if full_report is None:
                decision["evaluation"] = "unavailable"
            else:
                full_metrics = correction_metrics(full_report)
                decision["candidate"] = full_metrics
                if metric_degraded(full_metrics, baseline):
                    accepted_new: list[str] = []
                    rejected_new: list[str] = []
                    accepted_metrics = baseline
                    for rule in added_posts:
                        trial_posts = current_posts + accepted_new + [rule]
                        trial_report = evaluator(trial_posts)
                        if trial_report is None:
                            continue
                        trial_metrics = correction_metrics(trial_report)
                        if metric_degraded(trial_metrics, accepted_metrics):
                            rejected_new.append(rule)
                            continue
                        accepted_new.append(rule)
                        accepted_metrics = trial_metrics
                    decision["proposed_post_rules"] = added_posts
                    decision["accepted_post_rules"] = accepted_new
                    decision["rejected_post_rules"] = rejected_new
                    if accepted_new:
                        review = _filter_review_post_rules(
                            review, set(accepted_new), engine, version["key"]
                        )
                        decision["partial_post_acceptance"] = True
                        decision["candidate"] = accepted_metrics
                    else:
                        decision["accepted"] = False
                        decision["reason"] = "metric_degradation"
                        apply_corrections = False
                else:
                    decision["accepted_post_rules"] = added_posts
        elif added_posts:
            decision["evaluation"] = "unavailable"

        candidate = merge_review_corrections(current, review, engine, version["key"])
        current_prompts = list(current.get("prompt_rules") or [])
        candidate_prompts = list(candidate.get("prompt_rules") or [])
        added_prompts = [rule for rule in candidate_prompts if rule not in current_prompts]
        if added_prompts and prompt_evaluator is not None:
            post_rules = list(candidate.get("post_rules") or [])
            baseline_probe = prompt_evaluator(current_prompts, post_rules)
            candidate_probe = prompt_evaluator(candidate_prompts, post_rules)
            if baseline_probe is None or candidate_probe is None:
                decision["prompt_evaluation"] = {"evaluation": "unavailable"}
            else:
                baseline_probe_metrics = correction_metrics(baseline_probe)
                candidate_probe_metrics = correction_metrics(candidate_probe)
                prompt_decision = {
                    "evaluation": "probe",
                    "docs": candidate_probe.get("docs"),
                    "baseline": baseline_probe_metrics,
                    "candidate": candidate_probe_metrics,
                    "baseline_model_requests": baseline_probe.get("model_requests"),
                    "candidate_model_requests": candidate_probe.get("model_requests"),
                    "proposed_prompt_rules": added_prompts,
                }
                if metric_degraded(candidate_probe_metrics, baseline_probe_metrics):
                    review = _filter_review_prompt_rules(
                        review, set(current_prompts), engine, version["key"]
                    )
                    prompt_decision.update(
                        {
                            "accepted": False,
                            "reason": "metric_degradation",
                            "rejected_prompt_rules": added_prompts,
                        }
                    )
                    decision["prompt_accepted"] = False
                else:
                    prompt_decision.update(
                        {
                            "accepted": True,
                            "accepted_prompt_rules": added_prompts,
                            "improved": metric_better(candidate_probe_metrics, baseline_probe_metrics),
                        }
                    )
                    decision["prompt_accepted"] = True
                decision["prompt_evaluation"] = prompt_decision
        elif added_prompts:
            decision["prompt_evaluation"] = {"evaluation": "unavailable"}
    review["correction_acceptance"] = decision
    persist_review(
        out, review, prefix=prefix, isolated=isolated, apply_corrections=apply_corrections
    )
    return review


def do_review(
    *,
    out: Path,
    engine: str,
    version: dict,
    iteration: int,
    engine_reports: dict[str, list[dict]],
    mode: str,
    reviewer_model: str,
    isolated: bool = False,
    execution_mode: str = "improvement",
    baseline_report: dict | None = None,
    evaluator=None,
    prompt_evaluator=None,
    prompt_only: bool = False,
) -> dict:
    latest = engine_reports[version["key"]][-1]
    if mode == "deterministic":
        review = deterministic_review(engine, version, engine_reports, iteration)
    else:
        prompt = build_review_prompt(engine, version, engine_reports, iteration, latest)
        try:
            raw = call_deepseek_review(prompt, reviewer_model)
            raw.setdefault("iteration_delta", _metric_delta(
                engine_reports[version["key"]][0] if len(engine_reports[version["key"]]) > 1 else None,
                latest,
            ))
            review = normalize_review(raw, engine, version, iteration, "deepseek-subagent")
        except Exception as error:  # noqa: BLE001 - fallback keeps benchmark running
            print(f"REVIEW fallback {engine}/{version['key']}: {error}", file=sys.stderr)
            review = deterministic_review(engine, version, engine_reports, iteration)
            review["review_error"] = str(error)[:300]
    return finalize_review(
        out=out,
        review=review,
        engine=engine,
        version=version,
        isolated=isolated,
        prefix="review",
        execution_mode=execution_mode,
        baseline_report=baseline_report or latest,
        evaluator=evaluator,
        prompt_evaluator=prompt_evaluator,
        prompt_only=prompt_only,
    )


def load_iteration_reports(out: Path, engine: str, version: str, iterations: int) -> list[dict]:
    rows = []
    for index in range(1, iterations + 1):
        path = out / "ocr" / engine / version / f"iteration-{index:02d}" / "report.json"
        if path.is_file():
            try:
                rows.append(json.loads(path.read_text(encoding="utf-8")))
            except ValueError:
                continue
    return rows


STABILITY_METRICS = ("tests_passed", "errors", "elapsed_s", "model_requests")


def iteration_stability_stats(rows: list[dict]) -> dict:
    """Per-metric mean/median/min/max/stddev across iterations (stdlib statistics)."""

    metrics: dict = {}
    for metric in STABILITY_METRICS:
        values: list[float] = []
        for row in rows:
            value = row.get(metric)
            if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            number = float(value)
            if number != number:  # NaN
                continue
            values.append(number)
        if not values:
            metrics[metric] = {
                "count": 0,
                "mean": None,
                "median": None,
                "min": None,
                "max": None,
                "stddev": None,
            }
            continue
        metrics[metric] = {
            "count": len(values),
            "mean": round(statistics.mean(values), 4),
            "median": round(statistics.median(values), 4),
            "min": round(min(values), 4),
            "max": round(max(values), 4),
            "stddev": round(statistics.stdev(values), 4) if len(values) > 1 else 0.0,
        }
    return metrics


def _stability_flat_fields(metrics: dict) -> dict:
    flat: dict = {}
    for metric in STABILITY_METRICS:
        stats = metrics.get(metric) or {}
        for field in ("mean", "median", "min", "max", "stddev"):
            flat[f"{field}_{metric}"] = stats.get(field)
    return flat


def _numeric_delta(current, baseline) -> float | None:
    if current is None or baseline is None:
        return None
    if isinstance(current, bool) or isinstance(baseline, bool):
        return None
    if not isinstance(current, (int, float)) or not isinstance(baseline, (int, float)):
        return None
    return round(float(current) - float(baseline), 4)


def write_summary(
    out: Path,
    engines: list[str],
    versions: list[dict],
    iterations: int,
    *,
    isolated: bool = False,
) -> dict:
    per_run_corrections: dict | None = None
    if isolated:
        core_corrections = empty_corrections()
        ocr_corrections = {engine: empty_corrections() for engine in engines}
        redactor_corrections = {version["key"]: empty_corrections() for version in versions}
        per_run_corrections = {engine: {} for engine in engines}
        for engine in engines:
            for version in versions:
                key = version["key"]
                store = load_correction_store(
                    isolated_corrections_path(out, engine, key), engine, key
                )
                save_correction_store(isolated_corrections_path(out, engine, key), store)
                per_run_corrections[engine][key] = store
                merge_corrections(core_corrections, store["core"])
                merge_corrections(ocr_corrections[engine], store["ocr"])
                merge_corrections(redactor_corrections[key], store["redactor"])
        # Published aggregate view (inputs are always the isolated stores above).
        write_json(out / "core" / "corrections.json", core_corrections)
        for engine in engines:
            write_json(out / "ocr" / engine / "corrections.json", ocr_corrections[engine])
        for version in versions:
            write_json(out / "redactor" / version["key"] / "corrections.json", redactor_corrections[version["key"]])
    else:
        core_corrections = load_corrections(out / "core" / "corrections.json")
        ocr_corrections = {
            engine: load_corrections(out / "ocr" / engine / "corrections.json") for engine in engines
        }
        redactor_corrections = {
            version["key"]: load_corrections(out / "redactor" / version["key"] / "corrections.json")
            for version in versions
        }
    ocr_section = {}
    redactor_section = {}
    prompt_evaluations: dict[str, dict[str, list[dict]]] = {engine: {} for engine in engines}
    matrix = []
    stability_section: dict[str, dict[str, dict]] = {engine: {} for engine in engines}
    all_raw_rows: list[dict] = []
    for version in versions:
        key = version["key"]
        redactor_section[key] = {
            "label": version["label"],
            "model": version["model"],
            "kind": version["kind"],
            "corrections": redactor_corrections[key],
            "engines": {},
        }
    for engine in engines:
        ocr_section[engine] = {
            "corrections": ocr_corrections[engine],
            "versions": {},
        }
        for version in versions:
            key = version["key"]
            rows = load_iteration_reports(out, engine, key, iterations)
            all_raw_rows.extend(rows)
            summaries = [
                {
                    "iteration": row.get("iteration"),
                    "mean_cer": row.get("mean_cer"),
                    "mean_wer": row.get("mean_wer"),
                    "errors": row.get("errors"),
                    "tests": row.get("tests"),
                    "tests_passed": row.get("tests_passed"),
                    "errors_by_kind": row.get("errors_by_kind") or {},
                    "post_rules": row.get("post_rules") or [],
                    "prompt_rules_count": len(row.get("prompt_rules") or []),
                    "model_requests": row.get("model_requests"),
                    "elapsed_s": row.get("elapsed_s"),
                    "mode": row.get("mode"),
                    "correction_scope": row.get("correction_scope") or ("isolated" if isolated else "shared"),
                    "prompt_rules_effective": bool(row.get("prompt_rules_effective", False)),
                }
                for row in rows
            ]
            ocr_section[engine]["versions"][key] = summaries
            redactor_section[key]["engines"][engine] = summaries
            review_dir = out / "ocr" / engine / key / "review"
            prompt_rows: list[dict] = []
            if review_dir.is_dir():
                for review_path in sorted(review_dir.glob("*.json")):
                    try:
                        review_data = json.loads(review_path.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        continue
                    acceptance = review_data.get("correction_acceptance") or {}
                    prompt_eval = acceptance.get("prompt_evaluation")
                    if isinstance(prompt_eval, dict):
                        prompt_rows.append(
                            {
                                "review": review_path.stem,
                                "iteration": review_data.get("iteration"),
                                **prompt_eval,
                            }
                        )
            prompt_evaluations[engine][key] = prompt_rows
            latest = rows[-1] if rows else {}
            if rows and (
                all(row.get("mode") == "improvement" for row in rows)
                or any(row.get("correction_rollback") for row in rows)
            ):
                latest = min(rows, key=correction_rank)
            stats = iteration_stability_stats(rows)
            flat = _stability_flat_fields(stats)
            cell_modes = sorted({str(row.get("mode")) for row in rows if row.get("mode")})
            cell_mode = (
                cell_modes[0]
                if len(cell_modes) == 1
                else ("mixed" if cell_modes else None)
            )
            cell_scopes = sorted(
                {
                    str(row.get("correction_scope") or ("isolated" if isolated else "shared"))
                    for row in rows
                }
            )
            cell_scope = (
                cell_scopes[0]
                if len(cell_scopes) == 1
                else ("mixed" if cell_scopes else ("isolated" if isolated else "shared"))
            )
            cell_prompt_effective = bool(rows) and all(
                bool(row.get("prompt_rules_effective", False)) for row in rows
            )
            stability_section[engine][key] = {
                "iterations": len(rows),
                "best_iteration": latest.get("iteration"),
                "metrics": stats,
                **flat,
            }
            matrix.append(
                {
                    "engine": engine,
                    "version": key,
                    "iterations": len(rows),
                    "best_iteration": latest.get("iteration"),
                    "pages": latest.get("docs"),
                    "mean_cer": latest.get("mean_cer"),
                    "mean_wer": latest.get("mean_wer"),
                    "errors": latest.get("errors"),
                    "tests": latest.get("tests"),
                    "tests_passed": latest.get("tests_passed"),
                    "mode": cell_mode,
                    "correction_scope": cell_scope,
                    "prompt_rules_effective": cell_prompt_effective,
                    "mean_tests_passed": stats["tests_passed"]["mean"],
                    "median_tests_passed": stats["tests_passed"]["median"],
                    "stddev_tests_passed": stats["tests_passed"]["stddev"],
                    "mean_errors": stats["errors"]["mean"],
                    "median_errors": stats["errors"]["median"],
                    "stddev_errors": stats["errors"]["stddev"],
                    "mean_elapsed_s": stats["elapsed_s"]["mean"],
                    "median_elapsed_s": stats["elapsed_s"]["median"],
                    "stddev_elapsed_s": stats["elapsed_s"]["stddev"],
                    "mean_model_requests": stats["model_requests"]["mean"],
                    "median_model_requests": stats["model_requests"]["median"],
                    "stddev_model_requests": stats["model_requests"]["stddev"],
                    "stability": stats,
                }
            )

    rankings: dict[str, list[dict]] = {}
    deltas: dict[str, dict[str, dict]] = {}
    for engine in engines:
        engine_rows = [row for row in matrix if row["engine"] == engine]
        ordered = sorted(engine_rows, key=lambda row: (correction_rank(row), str(row["version"])))
        rank_by_version = {row["version"]: index for index, row in enumerate(ordered, start=1)}
        best_row = ordered[0] if ordered else None
        baseline_row = engine_rows[0] if engine_rows else None
        rankings[engine] = [
            {
                "rank": rank_by_version[row["version"]],
                "version": row["version"],
                "best_iteration": row.get("best_iteration"),
                "mean_cer": row.get("mean_cer"),
                "mean_wer": row.get("mean_wer"),
                "errors": row.get("errors"),
                "tests_passed": row.get("tests_passed"),
                "tests": row.get("tests"),
                "mean_tests_passed": row.get("mean_tests_passed"),
                "median_tests_passed": row.get("median_tests_passed"),
                "mean_errors": row.get("mean_errors"),
                "median_errors": row.get("median_errors"),
            }
            for row in ordered
        ]
        deltas[engine] = {}
        for row in engine_rows:
            row["rank"] = rank_by_version[row["version"]]
            vs_baseline = _metric_delta(baseline_row, row) if baseline_row else None
            vs_best = _metric_delta(best_row, row) if best_row else None
            if vs_baseline is not None:
                vs_baseline = {
                    **vs_baseline,
                    "cer_delta": vs_baseline.get("cer"),
                    "wer_delta": vs_baseline.get("wer"),
                    "errors_delta": vs_baseline.get("errors"),
                    "tests_passed_delta": vs_baseline.get("tests_passed"),
                }
            if vs_best is not None:
                vs_best = {
                    **vs_best,
                    "cer_delta": vs_best.get("cer"),
                    "wer_delta": vs_best.get("wer"),
                    "errors_delta": vs_best.get("errors"),
                    "tests_passed_delta": vs_best.get("tests_passed"),
                }
            delta_entry = {
                "baseline_version": baseline_row.get("version") if baseline_row else None,
                "best_version": best_row.get("version") if best_row else None,
                "vs_baseline": vs_baseline,
                "vs_best": vs_best,
                "mean_tests_passed_vs_baseline": _numeric_delta(
                    row.get("mean_tests_passed"),
                    baseline_row.get("mean_tests_passed") if baseline_row else None,
                ),
                "median_tests_passed_vs_baseline": _numeric_delta(
                    row.get("median_tests_passed"),
                    baseline_row.get("median_tests_passed") if baseline_row else None,
                ),
                "mean_errors_vs_baseline": _numeric_delta(
                    row.get("mean_errors"),
                    baseline_row.get("mean_errors") if baseline_row else None,
                ),
                "mean_elapsed_s_vs_baseline": _numeric_delta(
                    row.get("mean_elapsed_s"),
                    baseline_row.get("mean_elapsed_s") if baseline_row else None,
                ),
                "mean_model_requests_vs_baseline": _numeric_delta(
                    row.get("mean_model_requests"),
                    baseline_row.get("mean_model_requests") if baseline_row else None,
                ),
            }
            row["deltas"] = delta_entry
            row["delta_vs_baseline"] = vs_baseline
            row["delta_vs_best"] = vs_best
            deltas[engine][row["version"]] = delta_entry

    modes = sorted({str(row.get("mode")) for row in all_raw_rows if row.get("mode")})
    summary_mode = (
        modes[0] if len(modes) == 1 else ("mixed" if modes else None)
    )
    any_effective = any(bool(row.get("prompt_rules_effective", False)) for row in all_raw_rows)
    all_effective = bool(all_raw_rows) and all(
        bool(row.get("prompt_rules_effective", False)) for row in all_raw_rows
    )
    prompt_state = "effective" if all_effective else ("mixed" if any_effective else "inert")
    if not all_raw_rows:
        metrics_basis = "no iterations recorded"
    elif all_effective:
        metrics_basis = "flow with prompt rules (validator + script + post-rules)"
    elif any_effective:
        metrics_basis = (
            "mixed: some iterations execute prompt rules; others are "
            "script+post-rules only (prompt rules inert)"
        )
    else:
        metrics_basis = "script+post-rules only (prompt rules inert)"
    best_iterations = {
        engine: {
            version["key"]: (stability_section.get(engine, {}).get(version["key"]) or {}).get("best_iteration")
            for version in versions
        }
        for engine in engines
    }
    summary = {
        "schema": "skanllm-redaction-benchmark-v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "iterations": iterations,
        "mode": summary_mode,
        "modes": modes,
        "correction_scope": "isolated" if isolated else "shared",
        "prompt_rules_effective": all_effective,
        "prompt_rules_effective_any": any_effective,
        "prompt_rules_state": prompt_state,
        "metrics_basis": metrics_basis,
        "versions": {
            version["key"]: {k: v for k, v in version.items() if k != "editor_key"} for version in versions
        },
        "core": {"corrections": core_corrections},
        "ocr_specific": ocr_section,
        "redactor_specific": redactor_section,
        "stability": stability_section,
        "best_iterations": best_iterations,
        "rankings": rankings,
        "deltas": deltas,
        "prompt_evaluations": prompt_evaluations,
        "matrix": matrix,
    }
    if per_run_corrections is not None:
        summary["per_run_corrections"] = per_run_corrections
    write_json(out / "summary.json", summary)
    lines = [
        "# Benchmark redakcji — Core / OCR-engine-specific / Redactor-specific",
        "",
        f"Iteracje na wersję i silnik OCR: {iterations} · silniki: {', '.join(engines) or '—'}",
        f"Zakres korekt: {'isolated (osobny magazyn per silnik × wersja)' if isolated else 'shared'}",
        f"Tryb wykonania: {summary_mode or '—'} · reguły promptu efektywne: "
        f"{'tak' if all_effective else 'nie'} ({prompt_state})",
        f"Baza metryk (metrics basis): {metrics_basis}",
    ]
    if any(prompt_evaluations.get(engine, {}).get(version["key"]) for engine in engines for version in versions):
        lines.append(
            "Prompt rules były dodatkowo oceniane na realnym probe redaktora "
            "(FlowEditor/SubagentFlowEditor); szczegóły w sekcji Prompt rules."
        )
    lines += [
        "",
        "## Core",
        "",
        f"Wspólny zestaw korekt redaktorów ({len(core_corrections.get('prompt_rules', []))} reguł promptu, "
        f"{len(core_corrections.get('post_rules', []))} reguł post):",
        "",
    ]
    if not any_effective:
        lines.append(
            "Metryki improvement obejmują wyłącznie skrypt + reguły post "
            "(script+post-rules only; prompt rules inert)."
        )
        lines.append("")
    for rule in core_corrections.get("prompt_rules", []):
        lines.append(f"- {rule}")
    for rule in core_corrections.get("post_rules", []):
        lines.append(f"- post: `{rule}`")
    lines += [
        "",
        "## OCR-engine-specific",
        "",
        "| silnik | wersja | iteracje | strony | CER | WER | błędy | testy | miejsce | tryb | reguły promptu | mean testy | median testy | stddev testy |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- | ---: | ---: | ---: |",
    ]
    for row in matrix:
        lines.append(
            f"| {row['engine']} | {row['version']} | {row['iterations']} | {row.get('pages') or '—'} | {row['mean_cer']} | "
            f"{row['mean_wer']} | {row['errors']} | {row['tests_passed']}/{row['tests']} | "
            f"{row.get('rank', '—')} | {row.get('mode') or '—'} | "
            f"{'tak' if row.get('prompt_rules_effective') else 'nie'} | "
            f"{row.get('mean_tests_passed')} | {row.get('median_tests_passed')} | {row.get('stddev_tests_passed')} |"
        )
    for engine, item in ocr_section.items():
        rules = item["corrections"]
        if rules.get("prompt_rules") or rules.get("post_rules"):
            lines += ["", f"### {engine}", ""]
            for rule in rules.get("prompt_rules", []):
                lines.append(f"- {rule}")
            for rule in rules.get("post_rules", []):
                lines.append(f"- post: `{rule}`")
    lines += [
        "",
        "## Stabilność iteracji (stability)",
        "",
        "| silnik | wersja | best_iteration | metryka | mean | median | min | max | stddev |",
        "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for engine in engines:
        for version in versions:
            key = version["key"]
            item = stability_section.get(engine, {}).get(key) or {}
            metrics = item.get("metrics") or {}
            for metric in STABILITY_METRICS:
                stats = metrics.get(metric) or {}
                lines.append(
                    f"| {engine} | {key} | {item.get('best_iteration')} | {metric} | "
                    f"{stats.get('mean')} | {stats.get('median')} | {stats.get('min')} | "
                    f"{stats.get('max')} | {stats.get('stddev')} |"
                )
    lines += ["", "## Rankingi i delty (rankings/deltas)", ""]
    for engine in engines:
        lines.append(f"### {engine}")
        lines.append("")
        for entry in rankings.get(engine, []):
            lines.append(
                f"{entry['rank']}. `{entry['version']}` — best_iteration={entry['best_iteration']}, "
                f"CER={entry['mean_cer']}, WER={entry['mean_wer']}, errors={entry['errors']}, "
                f"tests={entry['tests_passed']}/{entry['tests']}, "
                f"mean_tests_passed={entry['mean_tests_passed']}, "
                f"median_tests_passed={entry['median_tests_passed']}"
            )
        for version in versions:
            key = version["key"]
            delta = (deltas.get(engine) or {}).get(key) or {}
            vs_baseline = delta.get("vs_baseline") or {}
            vs_best = delta.get("vs_best") or {}
            lines.append(
                f"- `{key}` vs baseline `{delta.get('baseline_version')}`: "
                f"ΔCER={vs_baseline.get('cer')}, ΔWER={vs_baseline.get('wer')}, "
                f"Δerrors={vs_baseline.get('errors')}, Δtests_passed={vs_baseline.get('tests_passed')}; "
                f"vs best `{delta.get('best_version')}`: "
                f"ΔCER={vs_best.get('cer')}, ΔWER={vs_best.get('wer')}, "
                f"Δerrors={vs_best.get('errors')}, Δtests_passed={vs_best.get('tests_passed')}"
            )
        lines.append("")
    if any(prompt_evaluations.get(engine, {}).get(version["key"]) for engine in engines for version in versions):
        lines += [
            "## Prompt rules — realny probe redaktora",
            "",
            "| silnik | wersja | review | strony | baseline testy/błędy | kandydat testy/błędy | zaakceptowane | poprawa |",
            "| --- | --- | --- | ---: | ---: | ---: | --- | --- |",
        ]
        for engine in engines:
            for version in versions:
                key = version["key"]
                for item in prompt_evaluations.get(engine, {}).get(key) or []:
                    baseline = item.get("baseline") or {}
                    candidate = item.get("candidate") or {}
                    accepted = "tak" if item.get("accepted") else "nie"
                    improved = "tak" if item.get("improved") else "nie"
                    lines.append(
                        f"| {engine} | {key} | {item.get('review')} | {item.get('docs') or '—'} | "
                        f"{baseline.get('tests_passed', 0)}/{baseline.get('tests', 0)} · {baseline.get('errors', 0)} | "
                        f"{candidate.get('tests_passed', 0)}/{candidate.get('tests', 0)} · {candidate.get('errors', 0)} | "
                        f"{accepted} | {improved} |"
                    )
        lines.append("")
    lines += ["## Redactor-specific", ""]
    for version in versions:
        key = version["key"]
        item = redactor_section[key]
        corrections = item["corrections"]
        lines.append(f"### {key} — {version['label']}")
        lines.append("")
        if corrections.get("snippet"):
            lines.append(f"- snippet: `{corrections['snippet']}`")
        for rule in corrections.get("prompt_rules", []):
            lines.append(f"- prompt: {rule}")
        for rule in corrections.get("post_rules", []):
            lines.append(f"- post: `{rule}`")
        lines.append("")
    (out / "SUMMARY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary


def improve_next_iteration(
    *,
    args,
    out: Path,
    engine: str,
    version: dict,
    iteration: int,
    engine_reports: dict[str, list[dict]],
    url: str,
    spec,
    isolated: bool = False,
    baseline_report: dict | None = None,
    evaluator=None,
    prompt_evaluator=None,
    prompt_only: bool = False,
) -> dict | None:
    """Ask this version's model for the next correction set (between iterations)."""

    latest = engine_reports[version["key"]][-1]
    if args.review_mode == "deterministic":
        review = deterministic_review(engine, version, engine_reports, iteration)
    elif version["kind"] == "local":
        if not args.redactor_model or spec is None:
            review = deterministic_review(engine, version, engine_reports, iteration)
        else:
            prompt = build_local_review_prompt(engine, version, engine_reports, iteration, latest)
            try:
                review = obtain_local_review(
                    prompt=prompt,
                    url=url,
                    spec=spec,
                    engine=engine,
                    version=version,
                    engine_reports=engine_reports,
                    iteration=iteration,
                )
            except Exception as error:  # noqa: BLE001
                print(f"IMPROVE fallback {engine}/{version['key']} i{iteration}: {error}", file=sys.stderr)
                review = deterministic_review(engine, version, engine_reports, iteration)
                review["review_error"] = str(error)[:300]
    else:
        prompt = build_review_prompt(engine, version, engine_reports, iteration, latest)
        try:
            raw = call_deepseek_review(prompt, version["model"])
            if raw is None:
                raise RuntimeError("subagent returned no JSON")
            raw.setdefault(
                "iteration_delta",
                _metric_delta(
                    engine_reports[version["key"]][0]
                    if len(engine_reports[version["key"]]) > 1
                    else None,
                    latest,
                ),
            )
            review = normalize_review(raw, engine, version, iteration, "deepseek-subagent")
        except Exception as error:  # noqa: BLE001
            print(f"IMPROVE fallback {engine}/{version['key']} i{iteration}: {error}", file=sys.stderr)
            review = deterministic_review(engine, version, engine_reports, iteration)
            review["review_error"] = str(error)[:300]
    return finalize_review(
        out=out,
        review=review,
        engine=engine,
        version=version,
        isolated=isolated,
        prefix="improve",
        execution_mode=args.mode,
        baseline_report=baseline_report or latest,
        evaluator=evaluator,
        prompt_evaluator=prompt_evaluator,
        prompt_only=prompt_only,
    )


def redact_run(args, versions: list[dict], engines: list[str], doc_dirs: list[Path]) -> dict:
    from skanllm_core import server
    from skanllm_core.editors import editor_model

    isolated = getattr(args, "correction_scope", DEFAULT_CORRECTION_SCOPE) == "isolated"
    flow_workers = max(1, int(getattr(args, "flow_workers", 1) or 1))
    engine_workers = max(1, int(getattr(args, "engine_workers", 1) or 1))
    if engine_workers > 1 and not isolated:
        print(
            "UWAGA: --engine-workers > 1 wymaga --correction-scope isolated; używam trybu sekwencyjnego.",
            file=sys.stderr,
        )
        engine_workers = 1
    if engine_workers > 1 and args.mode == "flow" and getattr(args, "redactor_model", True):
        # prompt_overlay mutates process-global SYSTEM_RULES; keep engines
        # sequential when live flow validators consume prompt overlays.
        print(
            "UWAGA: --engine-workers > 1 w trybie flow z modelami redaktora jest serializowany "
            "dla bezpieczeństwa reguł promptu.",
            file=sys.stderr,
        )
        engine_workers = 1
    engine_workers = min(engine_workers, max(1, len(engines)))
    args.out.mkdir(parents=True, exist_ok=True)
    engine_reports_all: dict[str, dict[str, list[dict]]] = {
        engine: {version["key"]: [] for version in versions} for engine in engines
    }
    diff_cache: dict = {}
    base_cache: dict = {}
    cache_lock = threading.Lock()
    for engine in engines:
        for version in versions:
            engine_reports_all[engine][version["key"]] = load_iteration_reports(
                args.out, engine, version["key"], args.iterations
            )
    # Versions run sequentially in v1 -> v2 -> v3 order because the local server
    # hosts one model at a time; engines for a version can run in parallel when
    # isolated correction stores are in use.
    for version in versions:
        pending_for_version = any(
            not (args.out / "ocr" / engine / version["key"] / f"iteration-{iteration:02d}" / "report.json").is_file()
            for engine in engines
            for iteration in range(1, args.iterations + 1)
        )
        validator_started = False
        url = args.url
        spec = None
        if version["kind"] == "local" and pending_for_version and args.redactor_model:
            from skanllm_core.llm import model_alias

            spec = editor_model(version["editor_key"])
            if getattr(args, "manage_server", True):
                server_config = flow_server_config(
                    spec.ctx_size,
                    flow_workers=flow_workers if args.mode == "flow" else 1,
                    engine_workers=engine_workers,
                )
                server._start_local_server(
                    spec.reference,
                    url,
                    ctx_size=server_config["ctx_size"],
                    parallel=server_config["parallel"],
                )
                validator_started = True
            healthy, models = server._server_info(url)
            if not healthy or model_alias(spec.reference) not in models:
                if validator_started:
                    server._stop_local_server()
                raise RuntimeError(
                    f"redactor server for {spec.label} is not serving {model_alias(spec.reference)} at {url}: {models}"
                )
        validator_factory = None
        prompt_validator_factory = None
        prompt_eval_limit = max(0, int(getattr(args, "prompt_eval_docs", 0) or 0))
        if args.mode == "flow" and getattr(args, "redactor_model", True):
            validator_factory = flow_validator_factory(version, args, url, spec)
        if (
            args.mode == "improvement"
            and prompt_eval_limit > 0
            and getattr(args, "redactor_model", True)
            and (spec is not None or version.get("kind") == "subagent")
        ):
            prompt_validator_factory = flow_validator_factory(version, args, url, spec)
        try:
            def run_engine(engine: str) -> None:
                if args.resume:
                    engine_reports_all[engine][version["key"]] = load_iteration_reports(
                        args.out, engine, version["key"], args.iterations
                    )

                def candidate_evaluator(post_rules, _engine=engine):
                    return evaluate_post_rules_on_cache(
                        base_cache=base_cache,
                        diff_cache=diff_cache,
                        doc_dirs=doc_dirs,
                        engine=_engine,
                        post_rules=post_rules,
                        cache_lock=cache_lock,
                    )

                prompt_cache: dict = {}
                prompt_probe_docs: list[Path] = []
                if prompt_validator_factory is not None:
                    available_docs = [
                        doc_dir
                        for doc_dir in doc_dirs
                        if (
                            args.ocr_results
                            / engine
                            / doc_dir.parent.name
                            / doc_dir.name
                            / "ocr.md"
                        ).is_file()
                    ]
                    prompt_probe_docs = select_prompt_eval_docs(available_docs, prompt_eval_limit)

                def prompt_evaluator(prompt_rules, post_rules, _engine=engine):
                    if prompt_validator_factory is None or not prompt_probe_docs:
                        return None
                    key = (tuple(prompt_rules or []), tuple(post_rules or []))
                    if key in prompt_cache:
                        return prompt_cache[key]
                    corrections = {
                        "prompt_rules": list(prompt_rules or []),
                        "post_rules": list(post_rules or []),
                    }
                    with tempfile.TemporaryDirectory(prefix="redaction-prompt-eval-") as directory:
                        with prompt_overlay(prompt_overlay_text(corrections)):
                            report = run_iteration(
                                engine=_engine,
                                version=version,
                                iteration=0,
                                doc_dirs=prompt_probe_docs,
                                ocr_results=args.ocr_results,
                                iteration_dir=Path(directory) / "probe",
                                corrections=corrections,
                                validator_factory=prompt_validator_factory,
                                flow_workers=1,
                                keep_pages=False,
                                diff_cache={},
                                cache_lock=threading.Lock(),
                                mode="flow",
                                correction_scope="isolated",
                                verbose=False,
                            )
                    result = {
                        field: report.get(field)
                        for field in (
                            "docs",
                            "tests",
                            "tests_passed",
                            "errors",
                            "mean_cer",
                            "mean_wer",
                            "errors_by_kind",
                            "model_requests",
                            "validator_used",
                            "prompt_rules_effective",
                            "flow_totals",
                        )
                    }
                    prompt_cache[key] = result
                    return result

                best_report = None
                best_snapshot = None
                for iteration in range(1, args.iterations + 1):
                    iteration_dir = args.out / "ocr" / engine / version["key"] / f"iteration-{iteration:02d}"
                    report_path = iteration_dir / "report.json"
                    resumed = False
                    used_snapshot = None
                    if args.resume and report_path.is_file():
                        report = load_json(report_path)
                        resumed = True
                    else:
                        used_snapshot = correction_store_snapshot(
                            args.out, engine, version["key"], isolated=isolated
                        )
                        corrections = active_corrections(
                            args.out, engine, version["key"], isolated=isolated
                        )
                        with prompt_overlay(prompt_overlay_text(corrections)):
                            report = run_iteration(
                                engine=engine,
                                version=version,
                                iteration=iteration,
                                doc_dirs=doc_dirs,
                                ocr_results=args.ocr_results,
                                iteration_dir=iteration_dir,
                                corrections=corrections,
                                validator_factory=validator_factory,
                                flow_workers=flow_workers,
                                keep_pages=args.keep_pages and iteration == args.iterations,
                                diff_cache=diff_cache,
                                base_cache=base_cache if args.mode == "improvement" else None,
                                cache_lock=cache_lock,
                                mode=args.mode,
                                correction_scope=getattr(args, "correction_scope", DEFAULT_CORRECTION_SCOPE),
                            )
                    rows = [row for row in engine_reports_all[engine][version["key"]] if row.get("iteration") != iteration]
                    rows.append(report)
                    rows.sort(key=lambda item: int(item.get("iteration") or 0))
                    engine_reports_all[engine][version["key"]] = rows
                    if args.mode in {"improvement", "flow"}:
                        current_snapshot = used_snapshot or correction_store_snapshot(
                            args.out, engine, version["key"], isolated=isolated
                        )
                        if best_report is None or metric_better(report, best_report):
                            best_report = report
                            best_snapshot = copy.deepcopy(current_snapshot)
                        elif metric_degraded(report, best_report) and best_snapshot is not None:
                            restore_correction_store(
                                args.out, engine, version["key"], best_snapshot, isolated=isolated
                            )
                            report["correction_rollback"] = {
                                "restored_metrics": correction_metrics(best_report),
                                "degraded_metrics": correction_metrics(report),
                            }
                            if not resumed and iteration_dir.exists():
                                write_json(report_path, report)
                                write_iteration_report(iteration_dir, report)
                    flow_prompt_improvement = args.mode == "flow" and getattr(
                        args, "redactor_model", True
                    )
                    if (
                        not resumed
                        and args.review
                        and iteration < args.iterations
                        and (args.mode == "improvement" or flow_prompt_improvement)
                    ):
                        improve_next_iteration(
                            args=args,
                            out=args.out,
                            engine=engine,
                            version=version,
                            iteration=iteration,
                            engine_reports=engine_reports_all[engine],
                            url=url,
                            spec=spec,
                            isolated=isolated,
                            baseline_report=best_report or report,
                            evaluator=candidate_evaluator,
                            prompt_evaluator=prompt_evaluator,
                            prompt_only=bool(getattr(args, "prompt_only", False)),
                        )
                    at_cycle = iteration % REVIEWS_PER_CYCLE == 0
                    at_final = args.review_every and iteration == args.iterations
                    if args.review and (at_cycle or at_final):
                        review_path = (
                            args.out / "ocr" / engine / version["key"] / "review" / f"review-i{iteration:02d}.json"
                        )
                        if not review_path.is_file():
                            do_review(
                                out=args.out,
                                engine=engine,
                                version=version,
                                iteration=iteration,
                                engine_reports=engine_reports_all[engine],
                                mode=args.review_mode,
                                reviewer_model=args.reviewer_model,
                                isolated=isolated,
                                execution_mode=args.mode,
                                baseline_report=best_report,
                                evaluator=candidate_evaluator if args.mode == "improvement" else None,
                                prompt_evaluator=prompt_evaluator,
                                prompt_only=bool(getattr(args, "prompt_only", False)),
                            )

            if engine_workers > 1 and len(engines) > 1:
                with ThreadPoolExecutor(max_workers=engine_workers) as executor:
                    futures = [executor.submit(run_engine, engine) for engine in engines]
                    for future in futures:
                        future.result()
            else:
                for engine in engines:
                    run_engine(engine)
        finally:
            if validator_started:
                try:
                    server._stop_local_server()
                except Exception:
                    pass
    if getattr(args, "skip_summary", False):
        return {"matrix": [{"skipped_summary": True}]}
    return write_summary(args.out, engines, versions, args.iterations, isolated=isolated)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Redaction-improvement benchmark 3 versions × 5 iterations")
    parser.add_argument("--ocr-results", type=Path, default=DEFAULT_OCR_RESULTS)
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--engines", default="all", help="all albo lista silników OCR")
    parser.add_argument("--versions", default="v1,v2,v3", help="v1,v2,v3")
    parser.add_argument("--iterations", type=int, default=5)
    parser.add_argument(
        "--flow-workers",
        type=int,
        default=1,
        help="number of documents processed concurrently in flow/iteration runs (default 1)",
    )
    parser.add_argument(
        "--engine-workers",
        type=int,
        default=1,
        help="number of OCR engines processed concurrently per version (requires --correction-scope isolated)",
    )
    parser.add_argument(
        "--mode",
        choices=("improvement", "flow"),
        default="improvement",
        help="improvement = correction-driven replay; flow = real per-page FlowEditor/SubagentFlowEditor calls",
    )
    parser.add_argument(
        "--correction-scope",
        choices=CORRECTION_SCOPES,
        default=DEFAULT_CORRECTION_SCOPE,
        help="isolated = separate correction store per (engine, version); shared = legacy cumulative global store",
    )
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--datasets", default="")
    parser.add_argument("--docs", default="")
    parser.add_argument("--chunks", default="")
    parser.add_argument(
        "--prompt-eval-docs",
        type=int,
        default=5,
        help=(
            "improvement mode: deterministic probe pages per engine evaluated with the real "
            "redactor to accept/roll back prompt rules (0 disables real prompt evaluation)"
        ),
    )
    parser.add_argument(
        "--prompt-only",
        action="store_true",
        help="ignore new post_rules from reviews and optimize redactor prompt_rules only",
    )
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--keep-pages", action="store_true")
    parser.add_argument("--max-requests", type=int, default=None)
    parser.add_argument(
        "--redactor-model",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="run local FlowEditor models for v1/v2 (disable for script-only dry runs)",
    )
    parser.add_argument("--review", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument(
        "--review-mode",
        choices=("auto", "deterministic"),
        default="auto",
        help="auto = opencode-go DeepSeek subagent with deterministic fallback",
    )
    parser.add_argument("--reviewer-model", default=DEEPSEEK_MODEL)
    parser.add_argument("--subagent-timeout", type=float, default=180.0, help="timeout per v3 subagent FlowEditor call")
    parser.add_argument("--review-every", action="store_true", help="also review at the final iteration for short runs")
    parser.add_argument("--skip-summary", action="store_true", help="skip final summary (for parallel worker runs)")
    parser.add_argument(
        "--manage-server",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="start/stop local redactor server (disable when using shared externally managed servers)",
    )
    args = parser.parse_args(argv)

    versions = parse_versions(args.versions)
    engines = discover_engines(args.ocr_results)
    if args.engines.strip().lower() != "all":
        wanted = [item.strip() for item in args.engines.split(",") if item.strip()]
        engines = [engine for engine in wanted if engine in engines]
    if not engines:
        print(f"brak wyników OCR w {args.ocr_results}", file=sys.stderr)
        return 2
    datasets = [item.strip() for item in args.datasets.split(",") if item.strip()]
    docs = [item.strip() for item in args.docs.split(",") if item.strip()]
    chunks = [item.strip() for item in args.chunks.split(",") if item.strip()]
    doc_dirs = discover_docs(args.corpus, datasets, docs, chunks)
    if not doc_dirs:
        print(f"brak stron w korpusie {args.corpus}", file=sys.stderr)
        return 2
    if args.review_mode == "auto":
        # Resolve once so simultaneous runs do not race on the reviewer choice.
        args.review_mode = "auto"
    summary = redact_run(args, versions, engines, doc_dirs)
    if not getattr(args, "skip_summary", False):
        print(f"\npodsumowanie: {args.out / 'SUMMARY.md'}")
    return 0 if summary.get("matrix") else 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Compare redactor versions across OCR engines from redaction benchmark results.

Expected layout (produced by ``bench/redaction_bench.py``)::

    <redaction-dir>/ocr/<engine>/<version>/iteration-NN/report.json
    <redaction-dir>/ocr/<engine>/<version>/iteration-05/pages/<dataset>/<doc>/ocr.md

A legacy layout without the ``ocr/`` prefix is accepted as a fallback.  The tool
writes a JSON comparison and a Markdown report.  Missing engines, versions,
iterations or pages are skipped with an explicit warning instead of crashing.
"""

from __future__ import annotations

import argparse
import difflib
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Iterable

BENCH = Path(__file__).resolve().parent
DEFAULT_REDACTION_DIR = BENCH / "results" / "redaction"
DEFAULT_OUT = BENCH / "results" / "redaction_comparison"
DEFAULT_VERSIONS = ("v1", "v2", "v3")
SCHEMA = "skanllm-redaction-comparison-v1"
DOC_METRICS = ("cer", "wer", "order_score", "errors", "error_score", "tests", "tests_passed")


def _parse_csv(value: str | Iterable[str] | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return [str(item).strip() for item in value if str(item).strip()]


def _number(value: Any) -> int | float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else number


def _count(value: Any, default: int = 0) -> int:
    number = _number(value)
    return int(number) if number is not None else default


def _round(value: float | None, digits: int = 6) -> float | None:
    return None if value is None else round(float(value), digits)


def _int_map(value: Any) -> dict[str, int]:
    if not isinstance(value, dict):
        return {}
    return {str(key): _count(item) for key, item in value.items()}


def _numeric_map(value: Any) -> dict[str, int | float | None]:
    if not isinstance(value, dict):
        return {}
    return {str(key): _number(item) for key, item in value.items()}


def _iteration_number(path: Path) -> int:
    try:
        return int(path.name.rsplit("-", 1)[-1])
    except ValueError:
        return 0


def parse_versions(value: str | Iterable[str] | None) -> list[str]:
    requested = _parse_csv(value)
    if not requested or [item.lower() for item in requested] == ["all"]:
        return list(DEFAULT_VERSIONS)
    return list(dict.fromkeys(requested))


def discover_engines(redaction_dir: Path) -> list[str]:
    root = Path(redaction_dir)
    found: set[str] = set()
    ocr_root = root / "ocr"
    if ocr_root.is_dir():
        for engine_dir in ocr_root.iterdir():
            if engine_dir.is_dir() and any(engine_dir.glob("*/iteration-*/report.json")):
                found.add(engine_dir.name)
    if root.is_dir():
        for engine_dir in root.iterdir():
            if not engine_dir.is_dir() or engine_dir.name in {"ocr", "core", "redactor"}:
                continue
            if any(engine_dir.glob("*/iteration-*/report.json")):
                found.add(engine_dir.name)
    return sorted(found)


def _version_base_dirs(redaction_dir: Path, engine: str, version: str) -> list[Path]:
    return [
        redaction_dir / "ocr" / engine / version,
        redaction_dir / engine / version,
    ]


def load_version_reports(
    redaction_dir: Path,
    engine: str,
    version: str,
    skipped: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Load all iteration reports for one engine/version, skipping bad files."""
    root = Path(redaction_dir)
    base = next((path for path in _version_base_dirs(root, engine, version) if path.is_dir()), None)
    if base is None:
        if skipped is not None:
            skipped.append(
                {
                    "engine": engine,
                    "version": version,
                    "path": str(root / "ocr" / engine / version),
                    "reason": "missing version directory",
                }
            )
        return []
    rows: list[dict[str, Any]] = []
    iteration_dirs = sorted(
        (path for path in base.glob("iteration-*") if path.is_dir()),
        key=_iteration_number,
    )
    for iteration_dir in iteration_dirs:
        report_path = iteration_dir / "report.json"
        if not report_path.is_file():
            if skipped is not None:
                skipped.append(
                    {
                        "engine": engine,
                        "version": version,
                        "iteration": _iteration_number(iteration_dir),
                        "path": str(report_path),
                        "reason": "missing report.json",
                    }
                )
            continue
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            if skipped is not None:
                skipped.append(
                    {
                        "engine": engine,
                        "version": version,
                        "iteration": _iteration_number(iteration_dir),
                        "path": str(report_path),
                        "reason": f"unreadable report.json: {type(error).__name__}: {error}",
                    }
                )
            continue
        if not isinstance(report, dict):
            if skipped is not None:
                skipped.append(
                    {
                        "engine": engine,
                        "version": version,
                        "iteration": _iteration_number(iteration_dir),
                        "path": str(report_path),
                        "reason": "report.json is not an object",
                    }
                )
            continue
        report = dict(report)
        report.setdefault("iteration", _iteration_number(iteration_dir))
        rows.append(report)
    if not rows and skipped is not None and not iteration_dirs:
        skipped.append(
            {
                "engine": engine,
                "version": version,
                "path": str(base),
                "reason": "no iteration-* report directories",
            }
        )
    rows.sort(key=lambda item: _count(item.get("iteration")))
    return rows


def summarize_iteration(report: dict[str, Any]) -> dict[str, Any]:
    tests = _count(report.get("tests"))
    tests_passed = _count(report.get("tests_passed"))
    documents = report.get("documents")
    docs = _count(report.get("docs"), len(documents) if isinstance(documents, list) else 0)
    return {
        "iteration": _count(report.get("iteration")),
        "mode": report.get("mode"),
        "correction_scope": report.get("correction_scope"),
        "docs": docs,
        "tests": tests,
        "tests_passed": tests_passed,
        "pass_rate": _round(tests_passed / tests) if tests else None,
        "errors": _count(report.get("errors")),
        "errors_by_kind": _int_map(report.get("errors_by_kind")),
        "tests_by_type": _int_map(report.get("tests_by_type")),
        "mean_cer": _number(report.get("mean_cer")),
        "median_cer": _number(report.get("median_cer")),
        "mean_wer": _number(report.get("mean_wer")),
        "median_wer": _number(report.get("median_wer")),
        "elapsed_s": _number(report.get("elapsed_s")),
        "model_requests": _count(report.get("model_requests")),
        "flow_totals": _numeric_map(report.get("flow_totals")),
    }


def _stat_block(values: list[Any]) -> dict[str, Any]:
    numbers = [float(value) for value in values if _number(value) is not None]
    if not numbers:
        return {"n": 0, "mean": None, "median": None, "min": None, "max": None, "stdev": None}
    return {
        "n": len(numbers),
        "mean": _round(statistics.mean(numbers)),
        "median": _round(statistics.median(numbers)),
        "min": _round(min(numbers)),
        "max": _round(max(numbers)),
        "stdev": _round(statistics.pstdev(numbers)) if len(numbers) > 1 else 0.0,
    }


def stability_for_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    fields = ("tests_passed", "tests", "errors", "pass_rate", "elapsed_s", "model_requests")
    stability = {field: _stat_block([row.get(field) for row in rows]) for field in fields}
    stability["iterations"] = len(rows)
    return stability


def cost_for_rows(rows: list[dict[str, Any]], latest: dict[str, Any]) -> dict[str, Any]:
    elapsed = [row["elapsed_s"] for row in rows if _number(row.get("elapsed_s")) is not None]
    requests = [_count(row.get("model_requests")) for row in rows]
    docs = _count(latest.get("docs"))
    elapsed_total = _round(sum(elapsed)) if elapsed else None
    requests_total = sum(requests)
    return {
        "iterations": len(rows),
        "elapsed_s_total": elapsed_total,
        "elapsed_s_mean": _round(statistics.mean(elapsed)) if elapsed else None,
        "elapsed_s_median": _round(statistics.median(elapsed)) if elapsed else None,
        "model_requests_total": requests_total,
        "model_requests_mean": _round(statistics.mean(requests)) if requests else None,
        "docs_latest": docs,
        "elapsed_s_per_doc_latest": (
            _round(latest["elapsed_s"] / docs)
            if docs and _number(latest.get("elapsed_s")) is not None
            else None
        ),
        "model_requests_per_doc_latest": _round(_count(latest.get("model_requests")) / docs) if docs else None,
    }


def _dict_delta(baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, int | float]:
    keys = sorted(set(baseline) | set(candidate))
    result: dict[str, int | float] = {}
    for key in keys:
        base = _number(baseline.get(key)) or 0
        cand = _number(candidate.get(key)) or 0
        delta = cand - base
        if isinstance(delta, float) and delta.is_integer():
            delta = int(delta)
        result[key] = delta
    return result


def delta_vs_baseline(
    baseline_latest: dict[str, Any],
    candidate_latest: dict[str, Any],
) -> dict[str, Any]:
    fields: dict[str, dict[str, Any]] = {}
    for field in (
        "tests_passed",
        "tests",
        "pass_rate",
        "errors",
        "elapsed_s",
        "model_requests",
        "docs",
        "mean_cer",
        "mean_wer",
    ):
        base = baseline_latest.get(field)
        cand = candidate_latest.get(field)
        base_num = _number(base)
        cand_num = _number(cand)
        fields[field] = {
            "baseline": base,
            "candidate": cand,
            "delta": _round(cand_num - base_num) if base_num is not None and cand_num is not None else None,
        }
    return {
        "fields": fields,
        "errors_by_kind": _dict_delta(
            baseline_latest.get("errors_by_kind") or {},
            candidate_latest.get("errors_by_kind") or {},
        ),
        "tests_by_type": _dict_delta(
            baseline_latest.get("tests_by_type") or {},
            candidate_latest.get("tests_by_type") or {},
        ),
        "flow_totals": _dict_delta(
            baseline_latest.get("flow_totals") or {},
            candidate_latest.get("flow_totals") or {},
        ),
    }


def _document_key(document: dict[str, Any]) -> tuple[str, str]:
    return (str(document.get("dataset") or ""), str(document.get("doc") or ""))


def compare_documents(
    baseline_documents: list[dict[str, Any]] | None,
    candidate_documents: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    if baseline_documents is None or candidate_documents is None:
        return {"skipped": "documents list missing from one or both reports"}
    base_map = {_document_key(doc): doc for doc in baseline_documents if isinstance(doc, dict)}
    cand_map = {_document_key(doc): doc for doc in candidate_documents if isinstance(doc, dict)}
    common = sorted(set(base_map) & set(cand_map))
    only_base = [f"{dataset}/{doc}" for dataset, doc in sorted(set(base_map) - set(cand_map))]
    only_cand = [f"{dataset}/{doc}" for dataset, doc in sorted(set(cand_map) - set(base_map))]
    changed: list[dict[str, Any]] = []
    improved = worsened = 0
    for key in common:
        base = base_map[key]
        cand = cand_map[key]
        changes: dict[str, dict[str, Any]] = {}
        signal = 0.0
        for metric in DOC_METRICS:
            base_value = base.get(metric)
            cand_value = cand.get(metric)
            if base_value is None and cand_value is None:
                continue
            base_num = _number(base_value)
            cand_num = _number(cand_value)
            if base_num == cand_num:
                continue
            delta = _round(cand_num - base_num) if base_num is not None and cand_num is not None else None
            changes[metric] = {"baseline": base_value, "candidate": cand_value, "delta": delta}
            if delta is not None:
                if metric in {"errors", "error_score", "cer", "wer"}:
                    signal += -delta
                elif metric in {"tests_passed", "order_score"}:
                    signal += delta
        if changes:
            if signal > 0:
                improved += 1
            elif signal < 0:
                worsened += 1
            changed.append(
                {
                    "dataset": key[0],
                    "doc": key[1],
                    "changes": changes,
                    "status": "improved" if signal > 0 else "worsened" if signal < 0 else "mixed",
                }
            )
    return {
        "baseline_docs": len(base_map),
        "candidate_docs": len(cand_map),
        "common_docs": len(common),
        "changed_docs": len(changed),
        "improved_docs": improved,
        "worsened_docs": worsened,
        "only_in_baseline": only_base,
        "only_in_candidate": only_cand,
        "changed": changed,
    }


def _find_pages_dir(redaction_dir: Path, engine: str, version: str) -> tuple[Path | None, str | None]:
    for base in _version_base_dirs(Path(redaction_dir), engine, version):
        if not base.is_dir():
            continue
        iteration_dirs = sorted(
            (path for path in base.glob("iteration-*") if path.is_dir()),
            key=_iteration_number,
            reverse=True,
        )
        for iteration_dir in iteration_dirs:
            pages = iteration_dir / "pages"
            if pages.is_dir():
                return pages, iteration_dir.name
    return None, None


def _collect_page_texts(pages_dir: Path) -> dict[str, str]:
    texts: dict[str, str] = {}
    for path in sorted(pages_dir.rglob("ocr.md")):
        if not path.is_file():
            continue
        key = path.relative_to(pages_dir).parent.as_posix()
        try:
            texts[key] = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
    return texts


def _text_change_stats(base_text: str, cand_text: str) -> tuple[int, int, int, int]:
    base_lines = base_text.splitlines()
    cand_lines = cand_text.splitlines()
    line_matcher = difflib.SequenceMatcher(None, base_lines, cand_lines, autojunk=False)
    added_lines = removed_lines = 0
    for tag, i1, i2, j1, j2 in line_matcher.get_opcodes():
        if tag in {"insert", "replace"}:
            added_lines += j2 - j1
        if tag in {"delete", "replace"}:
            removed_lines += i2 - i1
    chars_added = chars_removed = 0
    if len(base_text) + len(cand_text) <= 200_000:
        char_matcher = difflib.SequenceMatcher(None, base_text, cand_text, autojunk=True)
        for tag, i1, i2, j1, j2 in char_matcher.get_opcodes():
            if tag in {"insert", "replace"}:
                chars_added += j2 - j1
            if tag in {"delete", "replace"}:
                chars_removed += i2 - i1
    else:
        delta = len(cand_text) - len(base_text)
        chars_added = max(delta, 0)
        chars_removed = max(-delta, 0)
    return added_lines, removed_lines, chars_added, chars_removed


def compare_pages_dirs(base_pages: Path, cand_pages: Path) -> dict[str, Any]:
    base_texts = _collect_page_texts(base_pages)
    cand_texts = _collect_page_texts(cand_pages)
    common = sorted(set(base_texts) & set(cand_texts))
    differing: list[str] = []
    added_lines = removed_lines = chars_added = chars_removed = 0
    for key in common:
        if base_texts[key] == cand_texts[key]:
            continue
        differing.append(key)
        line_delta = _text_change_stats(base_texts[key], cand_texts[key])
        added_lines += line_delta[0]
        removed_lines += line_delta[1]
        chars_added += line_delta[2]
        chars_removed += line_delta[3]
    return {
        "baseline_docs": len(base_texts),
        "candidate_docs": len(cand_texts),
        "docs_compared": len(common),
        "differing_docs": len(differing),
        "identical_docs": len(common) - len(differing),
        "only_in_baseline": sorted(set(base_texts) - set(cand_texts)),
        "only_in_candidate": sorted(set(cand_texts) - set(base_texts)),
        "lines_added": added_lines,
        "lines_removed": removed_lines,
        "chars_added": chars_added,
        "chars_removed": chars_removed,
        "differing_doc_ids": differing,
    }


def compare_version_pages(
    redaction_dir: Path,
    engine: str,
    baseline_version: str,
    candidate_version: str,
) -> dict[str, Any]:
    if baseline_version == candidate_version:
        return {"skipped": "baseline version"}
    base_pages, base_iteration = _find_pages_dir(redaction_dir, engine, baseline_version)
    cand_pages, cand_iteration = _find_pages_dir(redaction_dir, engine, candidate_version)
    if base_pages is None:
        return {"skipped": f"pages not found for baseline {baseline_version}"}
    if cand_pages is None:
        return {"skipped": f"pages not found for candidate {candidate_version}"}
    result = compare_pages_dirs(base_pages, cand_pages)
    result.update(
        {
            "baseline_version": baseline_version,
            "candidate_version": candidate_version,
            "baseline_pages_iteration": base_iteration,
            "candidate_pages_iteration": cand_iteration,
        }
    )
    return result


def _rank_key(item: dict[str, Any]) -> tuple[Any, ...]:
    row = item["row"]
    pass_rate = row.get("pass_rate")
    return (
        0 if pass_rate is not None else 1,
        -(pass_rate if pass_rate is not None else 0.0),
        -_count(row.get("tests_passed")),
        _count(row.get("errors")),
        _number(row.get("elapsed_s")) if _number(row.get("elapsed_s")) is not None else float("inf"),
        item["version"],
    )


def compare_redactors(
    redaction_dir: Path | str,
    *,
    engines: str | Iterable[str] | None = None,
    versions: str | Iterable[str] | None = None,
    baseline: str = "v1",
) -> dict[str, Any]:
    root = Path(redaction_dir)
    selected_versions = parse_versions(versions)
    skipped: list[dict[str, Any]] = []
    warnings: list[str] = []

    requested_engines = _parse_csv(engines)
    if not requested_engines or [item.lower() for item in requested_engines] == ["all"]:
        selected_engines = discover_engines(root)
        if not selected_engines:
            warnings.append(f"no engine iteration reports found under {root}")
    else:
        selected_engines = list(dict.fromkeys(requested_engines))

    result: dict[str, Any] = {
        "schema": SCHEMA,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "redaction_dir": str(root),
        "engines": selected_engines,
        "versions": selected_versions,
        "baseline": baseline,
        "skipped": skipped,
        "warnings": warnings,
        "engines_comparison": {},
    }

    for engine in selected_engines:
        engine_warnings: list[str] = []
        version_data: dict[str, dict[str, Any]] = {}
        latest_by_version: dict[str, dict[str, Any]] = {}
        latest_docs_by_version: dict[str, list[dict[str, Any]] | None] = {}

        for version in selected_versions:
            raw_reports = load_version_reports(root, engine, version, skipped)
            if not raw_reports:
                engine_warnings.append(f"{engine}/{version}: skipped (no iteration reports)")
                version_data[version] = {
                    "found": False,
                    "report_count": 0,
                    "rank": None,
                    "iterations": [],
                    "latest": None,
                    "stability": stability_for_rows([]),
                    "cost": cost_for_rows([], {}),
                    "delta_vs_baseline": None,
                    "flow_deltas_vs_baseline": None,
                    "document_differences": {"skipped": "no reports"},
                    "text_diff": {"skipped": "no reports"},
                }
                continue
            rows = [summarize_iteration(report) for report in raw_reports]
            latest_raw = raw_reports[-1]
            latest = dict(rows[-1])
            latest_by_version[version] = latest
            latest_docs = latest_raw.get("documents")
            latest_docs_by_version[version] = latest_docs if isinstance(latest_docs, list) else None
            version_data[version] = {
                "found": True,
                "report_count": len(raw_reports),
                "rank": None,
                "iterations": rows,
                "latest": latest,
                "stability": stability_for_rows(rows),
                "cost": cost_for_rows(rows, latest),
            }

        ranking_inputs = [
            {"version": version, "row": data["latest"]}
            for version, data in version_data.items()
            if data.get("found") and data.get("latest") is not None
        ]
        ranking_inputs.sort(key=_rank_key)
        rankings: list[dict[str, Any]] = []
        for rank, item in enumerate(ranking_inputs, start=1):
            version = item["version"]
            row = item["row"]
            version_data[version]["rank"] = rank
            cost = version_data[version]["cost"]
            rankings.append(
                {
                    "rank": rank,
                    "version": version,
                    "latest_iteration": row["iteration"],
                    "tests_passed": row["tests_passed"],
                    "tests": row["tests"],
                    "pass_rate": row["pass_rate"],
                    "errors": row["errors"],
                    "elapsed_s": row["elapsed_s"],
                    "model_requests": row["model_requests"],
                    "docs": row["docs"],
                    "elapsed_s_mean": cost["elapsed_s_mean"],
                    "model_requests_total": cost["model_requests_total"],
                }
            )

        baseline_latest = latest_by_version.get(baseline)
        if baseline_latest is None:
            engine_warnings.append(f"{engine}: baseline version {baseline} is missing; deltas skipped")
        for version, data in version_data.items():
            if not data.get("found"):
                continue
            latest = data["latest"]
            if baseline_latest is None:
                data["delta_vs_baseline"] = None
                data["flow_deltas_vs_baseline"] = None
                data["document_differences"] = {"skipped": "baseline missing"}
                data["text_diff"] = {"skipped": "baseline missing"}
                continue
            delta = delta_vs_baseline(baseline_latest, latest)
            data["delta_vs_baseline"] = delta
            data["flow_deltas_vs_baseline"] = delta["flow_totals"]
            if version == baseline:
                data["document_differences"] = compare_documents(
                    latest_docs_by_version.get(baseline),
                    latest_docs_by_version.get(baseline),
                )
                data["text_diff"] = {"skipped": "baseline version"}
            else:
                data["document_differences"] = compare_documents(
                    latest_docs_by_version.get(baseline),
                    latest_docs_by_version.get(version),
                )
                data["text_diff"] = compare_version_pages(root, engine, baseline, version)

        result["engines_comparison"][engine] = {
            "rankings": rankings,
            "versions": version_data,
            "warnings": engine_warnings,
        }

    return result


def _fmt(value: Any, digits: int = 4) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value).replace("|", "\\|")


def _fmt_signed(value: Any, digits: int = 4) -> str:
    number = _number(value)
    if number is None:
        return "—"
    if isinstance(number, float):
        return f"{number:+.{digits}f}"
    return f"{number:+d}"


def render_markdown(result: dict[str, Any]) -> str:
    lines = [
        "# Redactor comparison",
        "",
        f"- source: `{result.get('redaction_dir')}`",
        f"- baseline: `{result.get('baseline')}`",
        f"- versions: {', '.join(result.get('versions') or []) or '—'}",
        f"- engines: {', '.join(result.get('engines') or []) or '—'}",
        "",
    ]
    if result.get("warnings"):
        lines.extend(["## Warnings", ""])
        lines.extend(f"- {warning}" for warning in result["warnings"])
        lines.append("")

    for engine, block in (result.get("engines_comparison") or {}).items():
        lines.extend([f"## {engine}", ""])
        if block.get("warnings"):
            lines.extend(f"> {warning}" for warning in block["warnings"])
            lines.append("")
        lines.extend(
            [
                "### Ranking",
                "",
                "| rank | version | iteration | tests | pass rate | errors | elapsed s | requests | docs |",
                "| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for row in block.get("rankings") or []:
            lines.append(
                "| {rank} | {version} | {iteration} | {passed}/{total} | {rate} | {errors} | {elapsed} | {requests} | {docs} |".format(
                    rank=row["rank"],
                    version=row["version"],
                    iteration=row["latest_iteration"],
                    passed=row["tests_passed"],
                    total=row["tests"],
                    rate=_fmt(row["pass_rate"]),
                    errors=row["errors"],
                    elapsed=_fmt(row["elapsed_s"], 2),
                    requests=row["model_requests"],
                    docs=row["docs"],
                )
            )
        if not block.get("rankings"):
            lines.append("| — | — | — | — | — | — | — | — | — |")
        lines.append("")

        lines.extend(
            [
                "### Stability and cost",
                "",
                "| version | iters | tests mean/median | errors mean/median | pass rate mean/median | elapsed total/mean | requests total/mean |",
                "| --- | ---: | --- | --- | --- | --- | --- |",
            ]
        )
        for version, data in (block.get("versions") or {}).items():
            if not data.get("found"):
                lines.append(f"| {version} | skipped | — | — | — | — | — |")
                continue
            stab = data["stability"]
            cost = data["cost"]
            lines.append(
                "| {version} | {iters} | {tm}/{tmed} | {em}/{emed} | {pm}/{pmed} | {et}/{emean} | {rt}/{rmean} |".format(
                    version=version,
                    iters=stab.get("iterations", 0),
                    tm=_fmt((stab.get("tests_passed") or {}).get("mean"), 2),
                    tmed=_fmt((stab.get("tests_passed") or {}).get("median"), 2),
                    em=_fmt((stab.get("errors") or {}).get("mean"), 2),
                    emed=_fmt((stab.get("errors") or {}).get("median"), 2),
                    pm=_fmt((stab.get("pass_rate") or {}).get("mean")),
                    pmed=_fmt((stab.get("pass_rate") or {}).get("median")),
                    et=_fmt(cost.get("elapsed_s_total"), 2),
                    emean=_fmt(cost.get("elapsed_s_mean"), 2),
                    rt=cost.get("model_requests_total"),
                    rmean=_fmt(cost.get("model_requests_mean"), 2),
                )
            )
        lines.append("")

        lines.extend(
            [
                "### Delta vs baseline",
                "",
                "| version | Δtests passed | Δtests | Δpass rate | Δerrors | Δelapsed s | Δrequests | Δflow totals |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
            ]
        )
        for version, data in (block.get("versions") or {}).items():
            delta = data.get("delta_vs_baseline")
            if not delta:
                lines.append(f"| {version} | — | — | — | — | — | — | — |")
                continue
            fields = delta["fields"]
            flow_parts = [
                f"{key}:{_fmt_signed(value, 0)}"
                for key, value in (delta.get("flow_totals") or {}).items()
                if value
            ]
            lines.append(
                "| {version} | {tp} | {tt} | {pr} | {er} | {el} | {rq} | {flow} |".format(
                    version=version,
                    tp=_fmt_signed(fields["tests_passed"]["delta"], 0),
                    tt=_fmt_signed(fields["tests"]["delta"], 0),
                    pr=_fmt_signed(fields["pass_rate"]["delta"]),
                    er=_fmt_signed(fields["errors"]["delta"], 0),
                    el=_fmt_signed(fields["elapsed_s"]["delta"], 2),
                    rq=_fmt_signed(fields["model_requests"]["delta"], 0),
                    flow=", ".join(flow_parts) or "—",
                )
            )
        lines.append("")

        lines.extend(["### Decision differences", ""])
        for version, data in (block.get("versions") or {}).items():
            if not data.get("found"):
                continue
            docdiff = data.get("document_differences") or {}
            textdiff = data.get("text_diff") or {}
            if "skipped" in docdiff:
                doc_text = f"documents: skipped ({docdiff['skipped']})"
            else:
                doc_text = (
                    f"documents changed: {docdiff.get('changed_docs', 0)}/{docdiff.get('common_docs', 0)} "
                    f"(improved {docdiff.get('improved_docs', 0)}, worsened {docdiff.get('worsened_docs', 0)})"
                )
            if "skipped" in textdiff:
                text_text = f"pages: skipped ({textdiff['skipped']})"
            else:
                text_text = (
                    f"pages differing: {textdiff.get('differing_docs', 0)}/{textdiff.get('docs_compared', 0)}, "
                    f"lines +{textdiff.get('lines_added', 0)}/-{textdiff.get('lines_removed', 0)}, "
                    f"chars +{textdiff.get('chars_added', 0)}/-{textdiff.get('chars_removed', 0)}"
                )
            flow_delta = data.get("flow_deltas_vs_baseline")
            if flow_delta:
                flow_text = ", ".join(f"{key} {_fmt_signed(value, 0)}" for key, value in flow_delta.items())
            else:
                flow_text = "—"
            lines.append(f"- **{version}**: {doc_text}; {text_text}; flow totals Δ: {flow_text}")
        lines.append("")

    if result.get("skipped"):
        lines.extend(["## Skipped inputs", ""])
        for item in result["skipped"]:
            location = item.get("path") or ""
            iteration = f" iteration {item['iteration']}" if item.get("iteration") is not None else ""
            lines.append(
                f"- {item.get('engine')}/{item.get('version')}{iteration}: {item.get('reason')} (`{location}`)"
            )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def resolve_output_paths(out: Path | str) -> tuple[Path, Path]:
    path = Path(out)
    suffix = path.suffix.lower()
    if suffix == ".json":
        return path, path.with_suffix(".md")
    if suffix == ".md":
        return path.with_suffix(".json"), path
    if suffix:
        return path, path.with_suffix(".md")
    return path / "comparison.json", path / "COMPARISON.md"


def write_outputs(result: dict[str, Any], out: Path | str) -> tuple[Path, Path]:
    json_path, md_path = resolve_output_paths(out)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(result), encoding="utf-8")
    return json_path, md_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare redactor versions across OCR engines")
    parser.add_argument("--redaction-dir", type=Path, default=DEFAULT_REDACTION_DIR)
    parser.add_argument("--engines", default="all", help="all or comma-separated OCR engine names")
    parser.add_argument("--versions", default=",".join(DEFAULT_VERSIONS), help="comma-separated versions")
    parser.add_argument("--baseline", default="v1", help="baseline version for deltas")
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        help="output directory, or a .json/.md file stem (writes both .json and .md)",
    )
    args = parser.parse_args(argv)

    if not args.redaction_dir.is_dir():
        print(f"error: redaction results directory not found: {args.redaction_dir}", file=sys.stderr)
        return 2
    result = compare_redactors(
        args.redaction_dir,
        engines=args.engines,
        versions=args.versions,
        baseline=args.baseline,
    )
    json_path, md_path = write_outputs(result, args.out)
    for warning in result.get("warnings") or []:
        print(f"warning: {warning}", file=sys.stderr)
    for engine, block in (result.get("engines_comparison") or {}).items():
        for warning in block.get("warnings") or []:
            print(f"warning: {warning}", file=sys.stderr)
    print(f"wrote {json_path}")
    print(f"wrote {md_path}")
    if result.get("skipped"):
        print(f"skipped {len(result['skipped'])} missing/invalid input(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

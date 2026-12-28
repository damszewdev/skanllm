#!/usr/bin/env python3
"""Benchmark every supported OCR engine/model on the same multi-benchmark corpus.

    .venv/bin/python bench/fetch.py --total-pages 100
    .venv/bin/python bench/run_models.py --url http://127.0.0.1:18080/v1 --resume

Each engine runs in one batch process over all corpus pages. Results go to
``bench/results/models/<engine>/<dataset>/<doc>/``; ``diff.py`` writes
``report.json``/``report.md`` per model, and the runner writes a cross-model
``SUMMARY.md`` + ``summary.json``. Engines whose model/runtime is not installed
are reported as skipped instead of aborting the comparison. Chrome Lens is cloud
only and is skipped unless ``SKANLLM_PROOF_CLOUD=1`` and ``--cloud`` are set.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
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

from _common import CORPUS, RESULTS, write_json  # noqa: E402

DEFAULT_URL = os.environ.get("BENCH_OCR_URL", "http://127.0.0.1:18080/v1")


def selected_engines(value: str):
    from skanllm_core import engines

    if value.strip().lower() == "all":
        return list(engines.all())
    keys = [key.strip() for key in value.split(",") if key.strip()]
    return [engines.get(key) for key in keys]


def unavailable_reason(adapter, allow_cloud: bool) -> str | None:
    from skanllm_core import server

    if adapter.cloud:
        if not allow_cloud or os.environ.get("SKANLLM_PROOF_CLOUD") != "1":
            return "cloud engine: pass --cloud and set SKANLLM_PROOF_CLOUD=1"
        if not adapter.status({}).get("installed"):
            return f"{adapter.label}: runtime/package is not installed"
        return None
    if not adapter.status(server.list_models()).get("installed"):
        return f"{adapter.label}: model/runtime is not installed"
    return None


def ensure_server(adapter, url: str, ctx_size: int | None, *, start: bool):
    from skanllm_core import server
    from skanllm_core.llm import model_alias, normalize_url

    url = normalize_url(url)
    healthy, models = server._server_info(url, timeout=3)
    alias = model_alias(adapter.reference)
    if healthy:
        if alias in models:
            return url, False
        raise RuntimeError(f"port at {url} is serving another model: {models}")
    if not start:
        raise RuntimeError(f"OCR server is not running at {url}")
    size = ctx_size or (18000 if "lightonocr" in adapter.reference.casefold() else 32768)
    server._start_local_server(adapter.reference, url, ctx_size=size, parallel=1)
    return url, True


def summarize_row(key: str, label: str, status: str, note: str, results_dir: Path) -> dict:
    row = {
        "key": key,
        "label": label,
        "status": status,
        "note": note,
        "pages": 0,
        "cer": None,
        "cer_median": None,
        "wer": None,
        "wer_median": None,
        "tests": 0,
        "tests_passed": 0,
        "errors": 0,
        "elapsed_s": 0.0,
        "seconds_per_page": None,
    }
    report_path = results_dir / "report.json"
    if not report_path.is_file():
        runs = sorted(results_dir.glob("*/*/run.json")) if results_dir.is_dir() else []
        records = []
        for path in runs:
            try:
                records.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        row["pages"] = len(records)
        row["errors"] = sum(1 for record in records if record.get("error"))
        row["elapsed_s"] = round(sum(float(record.get("elapsed_s") or 0) for record in records), 2)
        if row["pages"]:
            row["seconds_per_page"] = round(row["elapsed_s"] / row["pages"], 3)
        return row
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return row
    rows = report.get("reports") or []
    row.update(
        {
            "pages": len(rows),
            "cer": report.get("mean_cer"),
            "cer_median": report.get("median_cer"),
            "wer": report.get("mean_wer"),
            "wer_median": report.get("median_wer"),
            "tests": sum((item.get("tests") or {}).get("total", 0) for item in rows if isinstance(item, dict)),
            "tests_passed": sum((item.get("tests") or {}).get("passed", 0) for item in rows if isinstance(item, dict)),
            "errors": sum(1 for item in rows if "error" in item)
            + sum(len(item.get("errors") or []) for item in rows if "error" not in item),
            "elapsed_s": round(sum(float(item.get("elapsed_s") or 0) for item in rows if isinstance(item, dict)), 2),
        }
    )
    if row["pages"]:
        row["seconds_per_page"] = round(row["elapsed_s"] / row["pages"], 3)
    return row


def format_number(value, digits: int = 4) -> str:
    if value is None:
        return "—"
    return f"{float(value):.{digits}f}"


def summary_markdown(rows: list[dict]) -> str:
    pages = max((int(row.get("pages") or 0) for row in rows), default=0)
    lines = [
        f"# Benchmark modeli OCR — {pages or 'brak'} stron z kilku benchmarków",
        "",
        "| model | status | strony | CER | mediana CER | WER | testy | błędy | czas [s] | s/strona | uwagi |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for row in rows:
        tests = f"{row['tests_passed']}/{row['tests']}" if row["tests"] else "—"
        lines.append(
            f"| {row['label']} (`{row['key']}`) | {row['status']} | {row['pages']} | "
            f"{format_number(row['cer'])} | {format_number(row['cer_median'])} | {format_number(row['wer'])} | "
            f"{tests} | {row['errors']} | {format_number(row['elapsed_s'], 1)} | "
            f"{format_number(row['seconds_per_page'], 3)} | {row['note']} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark wszystkich modeli OCR na korpusie")
    parser.add_argument("--models", default="all", help="all albo lista kluczy silników, np. surya,paddle,pleias")
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--out", type=Path, default=RESULTS / "models")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--parallel", type=int, default=1)
    parser.add_argument("--dpi", type=int, default=192)
    parser.add_argument("--ctx-size", type=int, default=None)
    parser.add_argument("--datasets", default="")
    parser.add_argument("--docs", default="")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--cloud", action="store_true", help="allow cloud OCR engines (also SKANLLM_PROOF_CLOUD=1)")
    parser.add_argument("--start-server", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--skip-diff", action="store_true")
    parser.add_argument("--summary-only", action="store_true", help="only rebuild SUMMARY.md from existing engine reports")
    args = parser.parse_args()

    corpus_pages = [
        path.parent
        for path in args.corpus.glob("*/*/meta.json")
        if not path.parent.parent.name.startswith("_")
    ]
    if not corpus_pages:
        print("brak dokumentów w korpusie — uruchom najpierw bench/fetch.py --total-pages 100", file=sys.stderr)
        return 2
    print(f"korpus: {len(corpus_pages)} stron w {args.corpus}")

    from skanllm_core import server

    rows = []
    for adapter in selected_engines(args.models):
        results_dir = args.out / adapter.key
        if args.summary_only:
            reason = unavailable_reason(adapter, args.cloud)
            if reason and not any(results_dir.glob("*/*/run.json")) and not (results_dir / "report.json").is_file():
                rows.append(summarize_row(adapter.key, adapter.label, "skipped", reason, results_dir))
            else:
                rows.append(summarize_row(adapter.key, adapter.label, "done", "", results_dir))
            continue
        reason = unavailable_reason(adapter, args.cloud)
        if reason:
            print(f"SKIP {adapter.key}: {reason}")
            rows.append(summarize_row(adapter.key, adapter.label, "skipped", reason, results_dir))
            continue
        url = args.url
        started_server = False
        try:
            if adapter.needs_server:
                url, started_server = ensure_server(
                    adapter, url, args.ctx_size, start=args.start_server
                )
            command = [
                sys.executable,
                str(BENCH / "_engine_batch.py"),
                "--engine",
                adapter.key,
                "--out",
                str(results_dir),
                "--corpus",
                str(args.corpus),
                "--url",
                url,
                "--parallel",
                str(args.parallel),
                "--dpi",
                str(args.dpi),
            ]
            if args.datasets:
                command.extend(["--datasets", args.datasets])
            if args.docs:
                command.extend(["--docs", args.docs])
            if args.resume:
                command.append("--resume")
            print(f"RUN {adapter.key}: {adapter.label}", flush=True)
            result = subprocess.run(command, text=True, capture_output=True)
            if result.stdout.strip():
                print(result.stdout.strip().splitlines()[-1], flush=True)
            if result.returncode != 0:
                print(result.stderr[-1200:], file=sys.stderr)
        except Exception as error:  # noqa: BLE001 - one engine must not stop the matrix
            print(f"ERROR {adapter.key}: {error}", file=sys.stderr)
            rows.append(summarize_row(adapter.key, adapter.label, "error", str(error)[:300], results_dir))
            continue
        finally:
            if started_server:
                try:
                    server._stop_local_server()
                except Exception:
                    pass

        status = "done"
        note = ""
        if not args.skip_diff:
            diff_cmd = [
                sys.executable,
                str(BENCH / "diff.py"),
                "--results-dir",
                str(results_dir),
                "--model",
                adapter.label,
            ]
            if args.datasets:
                diff_cmd.extend(["--datasets", args.datasets])
            if args.docs:
                diff_cmd.extend(["--docs", args.docs])
            diff = subprocess.run(diff_cmd, text=True, capture_output=True)
            if diff.returncode != 0:
                status = "error"
                note = (diff.stderr or diff.stdout).strip()[-300:]
                print(note, file=sys.stderr)
        rows.append(summarize_row(adapter.key, adapter.label, status, note, results_dir))

    args.out.mkdir(parents=True, exist_ok=True)
    write_json(args.out / "summary.json", {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "rows": rows})
    markdown = summary_markdown(rows)
    (args.out / "SUMMARY.md").write_text(markdown, encoding="utf-8")
    print(f"\npodsumowanie: {args.out / 'SUMMARY.md'}")
    return 0 if any(row["status"] == "done" for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())

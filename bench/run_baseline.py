#!/usr/bin/env python3
"""Baseline OCR: publiczne CLI aplikacji, z fallbackiem na bezpośrednią Suryę.

    .venv/bin/python bench/fetch.py
    .venv/bin/python bench/run_baseline.py                 # auto: CLI, potem direct
    .venv/bin/python bench/run_baseline.py --engine direct
    .venv/bin/python bench/run_baseline.py --docs finance-00050-p1-4859fc --timeout 900

Wynik: bench/results/<dataset>/<doc>/ocr.md (+ blocks.json dla trybu direct)
oraz run.json z silnikiem, czasem i URL-em serwera.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _common import CORPUS, RESULTS, ROOT, write_json  # noqa: E402

SURYA_MODEL = "hf://datalab-to/surya-ocr-2.5-gguf:Q8_0"
SURYA_ALIAS = "datalab-to/surya-ocr-2.5-gguf"
CONTAINER = "skanllm-surya-bench"
DEFAULT_URL = os.environ.get("BENCH_OCR_URL", "http://127.0.0.1:18080/v1")
PACKAGE_SRC = [ROOT / "packages/skanllm-app/src", ROOT / "packages/skanllm-core/src"]


def normalize_url(url: str) -> str:
    url = url.rstrip("/")
    return url if url.endswith("/v1") else f"{url}/v1"


def get_json(url: str, timeout: float = 5.0) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "skanllm-bench/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def server_models(base: str) -> list[str] | None:
    base = normalize_url(base)
    try:
        get_json(base.removesuffix("/v1") + "/health")
        payload = get_json(base + "/models")
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return None
    return [item.get("id") for item in data if isinstance(item, dict)]


def port_open(host: str, port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex((host, port)) == 0


def start_server(base: str, ctx_size: int, parallel: int, wait: float) -> tuple[bool, str]:
    from urllib.parse import urlsplit

    ramalama = shutil.which("ramalama")
    if not ramalama:
        return False, "brak polecenia ramalama w PATH"
    parsed = urlsplit(normalize_url(base))
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8080
    if port_open(host, port):
        return False, f"port {port} jest zajęty przez inny proces (nie przez Suryę)"

    runtime_args = f"--jinja --parallel {parallel} --special --image-min-tokens 1024"
    command = [
        ramalama,
        "serve",
        "--name",
        CONTAINER,
        "--host",
        host,
        "--port",
        str(port),
        "--ctx-size",
        str(ctx_size),
        "--temp",
        "0",
        "--backend",
        "auto",
        "--ngl",
        "auto",
        "--pull",
        "missing",
        "--webui",
        "off",
        f"--runtime-args={runtime_args}",
        "--detach",
        SURYA_MODEL,
    ]
    RESULTS.mkdir(parents=True, exist_ok=True)
    log = RESULTS / "server.log"
    result = subprocess.run(command, capture_output=True, text=True, timeout=wait)
    log.write_text(result.stdout + result.stderr, encoding="utf-8")
    if result.returncode != 0:
        return False, f"ramalama serve nie wystartował: {(result.stderr or result.stdout).strip()[:400]}"

    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        models = server_models(base)
        if models is not None and SURYA_ALIAS in models:
            return True, f"serwer {SURYA_ALIAS} wystartował pod {normalize_url(base)}"
        time.sleep(2)
    return False, f"serwer nie odpowiedział w {wait:.0f} s (log: {log})"


def discover_cli() -> tuple[list[str], dict[str, str], str] | None:
    """Znajdź działające publiczne CLI. Zwraca (argv, env, opis) albo None."""
    python = str(ROOT / ".venv/bin/python")
    env_path = os.pathsep.join(str(path) for path in PACKAGE_SRC if path.exists())
    env = dict(os.environ)
    if env_path:
        env["PYTHONPATH"] = env_path + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")

    candidates: list[tuple[list[str], str]] = [
        ([str(ROOT / ".venv/bin/skanllm")], "skanllm (entry point)"),
        ([python, "-m", "skanllm"], "python -m skanllm"),
        ([python, "-m", "skanllm_app"], "python -m skanllm_app"),
        ([python, "-m", "skanllm.cli"], "python -m skanllm.cli"),
    ]
    for argv, label in candidates:
        if not Path(argv[0]).exists():
            continue
        try:
            result = subprocess.run(argv + ["--help"], capture_output=True, text=True, timeout=120, env=env)
        except (subprocess.TimeoutExpired, OSError):
            continue
        output = result.stdout + result.stderr
        if result.returncode == 0 and re.search(r"\bocr\b", output):
            return argv + ["ocr"], env, label
    return None


def strip_title(markdown: str, stem: str) -> str:
    lines = markdown.splitlines()
    if lines and re.fullmatch(rf"#\s+{re.escape(stem)}(\.\w+)?\s*", lines[0]):
        lines = lines[1:]
        while lines and not lines[0].strip():
            lines = lines[1:]
    return "\n".join(lines).strip() + "\n"


def collect_markdown(raw: Path, stem: str) -> Path | None:
    candidates = [path for path in raw.rglob("*.md") if path.name not in {"index.md", "scany.md"}]
    if not candidates:
        return None
    exact = [path for path in candidates if path.stem == stem]
    return (exact or sorted(candidates))[0]


def run_cli(argv: list[str], env: dict[str, str], doc_dir: Path, out_dir: Path, url: str, timeout: float) -> dict:
    raw = out_dir / "_cli"
    if raw.exists():
        shutil.rmtree(raw)
    command = argv + [
        str(doc_dir / "page.png"),
        "-o",
        str(raw),
        "--url",
        url,
        "--format",
        "markdown",
        "--overwrite",
        "--parallel",
        "2",
    ]
    started = time.time()
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, env=env)
    elapsed = round(time.time() - started, 2)
    if result.returncode != 0:
        raise RuntimeError(f"CLI zwróciło {result.returncode}: {(result.stderr or result.stdout).strip()[-600:]}")
    produced = collect_markdown(raw, "page")
    if produced is None:
        raise RuntimeError("CLI nie zapisało pliku Markdown")
    markdown = strip_title(produced.read_text(encoding="utf-8"), produced.stem)
    (out_dir / "ocr.md").write_text(markdown, encoding="utf-8")
    (out_dir / "cli.log").write_text(result.stdout + result.stderr, encoding="utf-8")
    for leftover in raw.glob("*.dclg"):  # kanoniczny XML z obrazami: 0,5–3,5 MB/stronę, w bench niepotrzebny
        leftover.unlink()
    return {
        "engine": "cli",
        "engine_label": " ".join(command[:3]),
        "command": command,
        "elapsed_s": elapsed,
        "raw_dir": str(raw.relative_to(raw.parents[2])),
        "blocks": (out_dir / "blocks.json").exists(),
    }


def capture_blocks(doc_dir: Path, out_dir: Path, url: str, timeout: float) -> dict:
    """Osobny przebieg direct tylko po to, by mieć etykiety i bbox bloków.

    CLI nie eksportuje bloków, a bez nich nie da się sprawdzić testów
    `layout_kind` ani położenia żywej paginy. Tekst w ocr.md zostaje z CLI.
    """
    temp = out_dir / "_blocks"
    if temp.exists():
        shutil.rmtree(temp)
    try:
        info = run_direct(doc_dir, temp, url, timeout)
        blocks = temp / "blocks.json"
        if blocks.exists():
            shutil.copyfile(blocks, out_dir / "blocks.json")
            info["blocks"] = True
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    return {
        "blocks_engine": info["engine"],
        "blocks_elapsed_s": info["elapsed_s"],
    }


def run_direct(doc_dir: Path, out_dir: Path, url: str, timeout: float) -> dict:
    command = [
        str(ROOT / ".venv/bin/python"),
        str(ROOT / "bench/_surya_direct.py"),
        str(doc_dir / "page.png"),
        "--out",
        str(out_dir),
        "--url",
        url,
        "--parallel",
        "2",
    ]
    started = time.time()
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    elapsed = round(time.time() - started, 2)
    if result.returncode != 0 or not (out_dir / "ocr.md").exists():
        raise RuntimeError(f"direct OCR nie powiodło się: {(result.stderr or result.stdout).strip()[-600:]}")
    meta = {}
    for line in reversed(result.stdout.strip().splitlines()):
        try:
            meta = json.loads(line)
            break
        except json.JSONDecodeError:
            continue
    return {
        "engine": "direct",
        "engine_label": "surya RecognitionPredictor → ramalama",
        "command": command,
        "elapsed_s": elapsed,
        "blocks": (out_dir / "blocks.json").exists(),
        "model_elapsed_s": meta.get("elapsed_s"),
    }


def run_pipeline(doc_dir: Path, out_dir: Path, url: str, timeout: float, parallel: int, results_root: Path) -> dict:
    """OCR + `fix_document_flow` przez pipeline aplikacji (web/desktop), nie przez CLI."""
    env = dict(os.environ)
    paths = [str(path) for path in PACKAGE_SRC if path.exists()]
    if paths:
        env["PYTHONPATH"] = os.pathsep.join(paths) + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
        )
    command = [
        str(ROOT / ".venv/bin/python"),
        str(ROOT / "bench/_pipeline_fix.py"),
        str(doc_dir / "page.png"),
        "--out",
        str(out_dir),
        "--url",
        url,
        "--parallel",
        str(parallel),
    ]
    started = time.time()
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, env=env)
    elapsed = round(time.time() - started, 2)
    if result.returncode != 0 or not (out_dir / "ocr.md").exists():
        raise RuntimeError(
            f"pipeline z fix flow nie powiódł się: {(result.stderr or result.stdout).strip()[-800:]}"
        )
    meta = {}
    for line in reversed(result.stdout.strip().splitlines()):
        try:
            meta = json.loads(line)
            break
        except json.JSONDecodeError:
            continue
    (out_dir / "pipeline.log").write_text(result.stdout + result.stderr, encoding="utf-8")
    flow = meta.get("flow") or {}
    return {
        "engine": "pipeline+fix",
        "engine_label": "skanllm_core.pipeline._ocr_uploads(fix_flow=True)",
        "command": command,
        "elapsed_s": elapsed,
        "blocks": (out_dir / "blocks.json").exists(),
        "model_elapsed_s": meta.get("elapsed_s"),
        "flow": flow,
    }


def iter_docs(datasets: list[str], docs: list[str]) -> list[Path]:
    found = []
    for meta in sorted(CORPUS.glob("*/*/meta.json")):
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
    parser = argparse.ArgumentParser(description="Uruchom baseline OCR na korpusie")
    parser.add_argument("--datasets", default="", help="lista datasetów, domyślnie wszystkie")
    parser.add_argument("--docs", default="", help="lista nazw dokumentów, domyślnie wszystkie")
    parser.add_argument("--engine", choices=["auto", "cli", "direct"], default="auto")
    parser.add_argument(
        "--fix",
        action="store_true",
        help="przejdź przez pipeline aplikacji z fix_document_flow (web/desktop), nie przez CLI",
    )
    parser.add_argument(
        "--tag",
        default="",
        help="podkatalog wyników, np. after-fix → bench/results/after-fix/",
    )
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--timeout", type=float, default=900.0, help="timeout OCR jednej strony [s]")
    parser.add_argument("--start-server", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument(
        "--layout-blocks",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="po CLI zrób przebieg direct po same etykiety/bbox bloków (layout_kind, żywa pagina)",
    )
    parser.add_argument("--ctx-size", type=int, default=32768)
    parser.add_argument("--parallel", type=int, default=2)
    args = parser.parse_args()

    datasets = [name.strip() for name in args.datasets.split(",") if name.strip()]
    docs = [name.strip() for name in args.docs.split(",") if name.strip()]
    results_root = RESULTS / args.tag if args.tag else RESULTS
    targets = iter_docs(datasets, docs)
    if not targets:
        print("brak dokumentów w bench/corpus — uruchom najpierw bench/fetch.py", file=sys.stderr)
        return 2

    url = normalize_url(args.url)
    models = server_models(url)
    if models is None:
        if not args.start_server:
            print(f"serwer OCR nie odpowiada pod {url} (użyj --start-server)", file=sys.stderr)
            return 2
        ok, message = start_server(url, args.ctx_size, args.parallel, wait=300)
        print(("✓ " if ok else "✗ ") + message)
        if not ok:
            return 2
    elif SURYA_ALIAS not in models:
        print(f"serwer pod {url} nie udostępnia {SURYA_ALIAS}; dostępne: {models}", file=sys.stderr)
        return 2

    cli = None
    if not args.fix:
        cli = discover_cli() if args.engine in {"auto", "cli"} else None
    if args.fix:
        print("tryb: pipeline aplikacji z fix_document_flow (scripts, bez redaktora AI)")
    elif cli:
        print(f"CLI: {cli[2]}")
    elif args.engine == "cli":
        print("nie znaleziono działającego CLI (sprawdź `python -m skanllm --help`)", file=sys.stderr)
        return 2
    else:
        print("CLI niedostępne — fallback: bezpośrednie wywołanie Suryi przez ramalama")

    failures = 0
    for doc_dir in targets:
        dataset = doc_dir.parent.name
        out_dir = results_root / dataset / doc_dir.name
        out_dir.mkdir(parents=True, exist_ok=True)
        print(f"OCR: {dataset}/{doc_dir.name}", flush=True)
        try:
            if args.fix:
                info = run_pipeline(doc_dir, out_dir, url, args.timeout, args.parallel, results_root)
            elif cli:
                info = run_cli(cli[0], cli[1], doc_dir, out_dir, url, args.timeout)
                if args.layout_blocks:
                    try:
                        info.update(capture_blocks(doc_dir, out_dir, url, args.timeout))
                    except (subprocess.TimeoutExpired, RuntimeError) as exc:
                        info["blocks_error"] = str(exc)[:300]
            else:
                info = run_direct(doc_dir, out_dir, url, args.timeout)
        except subprocess.TimeoutExpired:
            failures += 1
            print(f"  ✗ timeout po {args.timeout:.0f} s", file=sys.stderr)
            write_json(out_dir / "run.json", {"dataset": dataset, "doc": doc_dir.name, "error": "timeout"})
            continue
        except RuntimeError as exc:
            failures += 1
            print(f"  ✗ {exc}", file=sys.stderr)
            write_json(out_dir / "run.json", {"dataset": dataset, "doc": doc_dir.name, "error": str(exc)})
            continue

        markdown = (out_dir / "ocr.md").read_text(encoding="utf-8")
        record = {
            "dataset": dataset,
            "doc": doc_dir.name,
            "page": str((doc_dir / "page.png").relative_to(CORPUS)),
            "url": url,
            "model": SURYA_ALIAS,
            "chars": len(markdown),
            "lines": len([line for line in markdown.splitlines() if line.strip()]),
            **info,
        }
        write_json(out_dir / "run.json", record)
        print(f"  ✓ {record['engine']}: {record['chars']} znaków, {record['elapsed_s']} s")

    print(f"\nwyniki: {results_root}  (niepowodzenia: {failures})")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Local OCR server helpers shared by the desktop app, engines and the pipeline."""

from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .errors import (
    SERVER_LOCAL_ONLY,
    SERVER_PORT_INVALID,
    SERVER_START_FAILED,
    SERVER_STOP_FAILED,
    PipelineError,
)
from .llm import auth_headers, model_alias, normalize_url as _normalize_url
from .ocr import SURYA_MODEL

MODEL = SURYA_MODEL
MODEL_ID = model_alias(MODEL)
CONTAINER_NAME = "skanllm-surya"
DEFAULT_URL = "http://127.0.0.1:8080/v1"


def _port_in_use(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def _ramalama() -> str:
    executable = shutil.which("ramalama")
    if not executable:
        raise RuntimeError("Nie znaleziono polecenia ramalama.")
    return executable


def _runtime() -> str:
    executable = shutil.which("podman") or shutil.which("docker")
    if not executable:
        raise RuntimeError("Nie znaleziono Podman ani Docker.")
    return executable


_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _clean_line(line: str) -> str:
    return _ANSI.sub("", line).replace("\r", " ").strip()


def list_models() -> dict[str, dict]:
    """Models installed through ramalama: name -> size, modified."""

    try:
        result = subprocess.run([_ramalama(), "ls"], capture_output=True, text=True, timeout=60)
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return {}
    if result.returncode != 0:
        return {}
    models: dict[str, dict] = {}
    pattern = re.compile(r"^(?:\S+\s+)?(\S+://\S+)\s+(.*?)\s+([\d.]+\s*[KMGTP]?i?B)\s*$")
    for line in result.stdout.splitlines()[1:]:
        match = pattern.match(line.strip())
        if match is None:
            continue
        name, modified, size = match.groups()
        models[name] = {"name": name, "size": size, "modified": modified.strip()}
    return models


def pull_model(name: str, on_output=None) -> None:
    """Download a model through ramalama, streaming its progress lines."""

    process = subprocess.Popen(
        [_ramalama(), "pull", name],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    try:
        if process.stdout is not None:
            for line in process.stdout:
                text = _clean_line(line)
                if text and on_output is not None:
                    on_output(text)
    finally:
        code = process.wait()
    if code != 0:
        raise RuntimeError(f"Pobieranie {name} nie powiodło się (kod {code}).")


def remove_model(name: str) -> None:
    """Delete a downloaded model."""

    result = subprocess.run(
        [_ramalama(), "rm", name],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        details = _clean_line(result.stderr or result.stdout)
        raise RuntimeError(details or f"Nie udało się usunąć {name}.")


def _get_json(url: str, timeout: float = 5) -> dict:
    request = Request(url, headers=auth_headers())
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)


def _server_info(url: str, timeout: float = 5) -> tuple[bool, list[str]]:
    base = _normalize_url(url)
    parsed = urlsplit(base)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False, []
    health_url = base.removesuffix("/v1")
    try:
        _get_json(f"{health_url}/health", timeout)
        payload = _get_json(f"{base}/models", timeout)
    except (URLError, TimeoutError, json.JSONDecodeError, ValueError, TypeError):
        return False, []
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        return False, []
    models = [
        item["id"]
        for item in payload["data"]
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    ]
    return True, models


def _natural_key(path: Path) -> list:
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", str(path))]


def _server_port(url: str) -> int:
    parsed = urlsplit(_normalize_url(url))
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise PipelineError(code=SERVER_LOCAL_ONLY)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if not 1 <= port <= 65535:
        raise PipelineError(code=SERVER_PORT_INVALID)
    return port


def _start_local_server(
    model: str,
    url: str,
    *,
    ctx_size: int | None = None,
    parallel: int = 4,
    timeout: int = 360,
    draft_model: Path | None = None,
    spec_type: str | None = None,
) -> None:
    _ramalama()
    _runtime()
    command = [
        sys.executable,
        "-m",
        "skanllm_cli",
        "serve",
        "--detach",
        "--port",
        str(_server_port(url)),
        "--model",
        model,
        "--parallel",
        str(parallel),
    ]
    if ctx_size is not None:
        command.extend(["--ctx-size", str(ctx_size)])
    if draft_model is not None:
        command.extend(["--model-draft", f"file://{draft_model}"])
    if spec_type:
        command.extend(["--spec-type", spec_type])
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0:
        details = (result.stderr or result.stdout).strip()
        raise PipelineError(details, code=SERVER_START_FAILED)


def _wait_server_down(url: str, timeout: float = 60.0) -> None:
    """Give the old model time to leave RAM before another one starts."""

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        healthy, _ = _server_info(url)
        if not healthy:
            return
        time.sleep(0.5)


def _stop_local_server() -> None:
    result = subprocess.run(
        [_ramalama(), "stop", CONTAINER_NAME, "--ignore"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != 0:
        details = (result.stderr or result.stdout).strip()
        raise PipelineError(details, code=SERVER_STOP_FAILED)

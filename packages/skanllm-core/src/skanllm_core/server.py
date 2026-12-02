"""Local OCR server helpers shared by the desktop app and the pipeline."""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .ocr import SURYA_MODEL, model_alias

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


def _normalize_url(url: str) -> str:
    url = url.rstrip("/")
    return url if url.endswith("/v1") else f"{url}/v1"


def _get_json(url: str) -> dict:
    headers = {}
    api_key = os.environ.get("SURYA_INFERENCE_API_KEY")
    if api_key and api_key != "EMPTY":
        headers["Authorization"] = f"Bearer {api_key}"
    request = Request(url, headers=headers)
    with urlopen(request, timeout=5) as response:
        return json.load(response)


def _server_info(url: str) -> tuple[bool, list[str]]:
    base = _normalize_url(url)
    parsed = urlsplit(base)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False, []
    health_url = base.removesuffix("/v1")
    try:
        _get_json(f"{health_url}/health")
        payload = _get_json(f"{base}/models")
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


def _configure_surya(url: str, parallel: int) -> None:
    normalized = _normalize_url(url)
    os.environ["SURYA_INFERENCE_BACKEND"] = "llamacpp"
    os.environ["SURYA_INFERENCE_URL"] = normalized
    os.environ["SURYA_MODEL_CHECKPOINT"] = MODEL_ID
    os.environ["SURYA_INFERENCE_PARALLEL"] = str(parallel)
    os.environ["DISABLE_TQDM"] = "true"
    os.environ.setdefault("SURYA_INFERENCE_LOGPROBS", "false")
    try:
        from surya.settings import settings

        settings.SURYA_INFERENCE_BACKEND = "llamacpp"
        settings.SURYA_INFERENCE_URL = normalized
        settings.SURYA_MODEL_CHECKPOINT = MODEL_ID
        settings.SURYA_INFERENCE_PARALLEL = parallel
        settings.DISABLE_TQDM = True
    except ImportError:
        pass


def _natural_key(path: Path) -> list:
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", str(path))]

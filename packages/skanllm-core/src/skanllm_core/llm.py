"""OpenAI-compatible HTTP client shared by OCR engines and the AI editor."""

from __future__ import annotations

import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def model_alias(model: str) -> str:
    reference = model.removeprefix("hf://")
    return reference.split(":", 1)[0]


def normalize_url(url: str) -> str:
    url = url.rstrip("/")
    return url if url.endswith("/v1") else f"{url}/v1"


def auth_headers() -> dict[str, str]:
    api_key = os.environ.get("SURYA_INFERENCE_API_KEY")
    if api_key and api_key != "EMPTY":
        return {"Authorization": f"Bearer {api_key}"}
    return {}


def chat_endpoint(url: str) -> str:
    return f"{normalize_url(url)}/chat/completions"


def chat_content(
    endpoint: str,
    payload: dict,
    *,
    label: str,
    timeout: int = 300,
    missing: str = "JSON",
) -> str:
    """Post one chat request and return the assistant text, or raise a labelled error."""

    headers = {"Content-Type": "application/json"} | auth_headers()
    request = Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            data = json.load(response)
        return str(data["choices"][0]["message"]["content"] or "").strip()
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"{label} odpowiedział {error.code}: {details}") from error
    except (URLError, TimeoutError, KeyError, IndexError, TypeError, json.JSONDecodeError) as error:
        raise RuntimeError(f"{label} nie zwrócił {missing}: {error}") from error

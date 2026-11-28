from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from PIL import Image

SURYA_MODEL = "hf://datalab-to/surya-ocr-2.5-gguf:Q8_0"
LIGHTON_MODEL = "hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M"
OCR_ENGINES = {"surya", "lighton", "chrome-lens"}

ProgressCallback = Callable[[int, int, float, float, float], None]


@dataclass
class OCRResult:
    blocks: list[list] | None = None
    markdown_pages: list[str] | None = None


def model_alias(model: str) -> str:
    reference = model.removeprefix("hf://")
    return reference.split(":", 1)[0]


def normalize_url(url: str) -> str:
    url = url.rstrip("/")
    return url if url.endswith("/v1") else f"{url}/v1"


def _report(
    callback: ProgressCallback | None,
    processed: int,
    total: int,
    started: float,
) -> None:
    if not callback:
        return
    elapsed = max(time.monotonic() - started, 0.001)
    speed = processed / elapsed
    eta = max(total - processed, 0) / speed if speed else 0
    callback(processed, total, elapsed, speed, eta)


def recognize_surya(
    images: list[Image.Image],
    recognizer,
    chunk_size: int,
    progress: ProgressCallback | None,
) -> OCRResult:
    pages = []
    started = time.monotonic()
    for offset in range(0, len(images), chunk_size):
        chunk = images[offset : offset + chunk_size]
        results = list(recognizer(chunk, full_page=True))
        pages.extend(result.blocks for result in results)
        _report(progress, min(offset + len(chunk), len(images)), len(images), started)
    return OCRResult(blocks=pages)


def _lighton_image(image: Image.Image) -> str:
    image = image.convert("RGB")
    scale = min(1.0, 2048 / max(image.size))
    if scale < 1.0:
        image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def recognize_lighton(
    images: list[Image.Image],
    model: str,
    ocr_url: str,
    progress: ProgressCallback | None,
) -> OCRResult:
    endpoint = f"{normalize_url(ocr_url)}/chat/completions"
    headers = {"Content-Type": "application/json"}
    api_key = os.environ.get("SURYA_INFERENCE_API_KEY")
    if api_key and api_key != "EMPTY":
        headers["Authorization"] = f"Bearer {api_key}"
    pages = []
    started = time.monotonic()
    for index, image in enumerate(images, start=1):
        payload = {
            "model": model_alias(model),
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{_lighton_image(image)}"},
                        }
                    ],
                }
            ],
            "max_tokens": 4096,
            "temperature": 0.2,
            "top_p": 1.0,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        request = Request(endpoint, data=json.dumps(payload).encode("utf-8"), headers=headers)
        try:
            with urlopen(request, timeout=300) as response:
                data = json.load(response)
            content = data["choices"][0]["message"]["content"]
        except HTTPError as error:
            details = error.read().decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"LightOnOCR odpowiedział {error.code}: {details}") from error
        except (URLError, TimeoutError, KeyError, IndexError, TypeError, json.JSONDecodeError) as error:
            raise RuntimeError(f"LightOnOCR nie zwrócił tekstu: {error}") from error
        pages.append(str(content or "").strip())
        _report(progress, index, len(images), started)
    return OCRResult(markdown_pages=pages)


def recognize_chrome_lens(
    images: list[Image.Image],
    progress: ProgressCallback | None,
) -> OCRResult:
    try:
        from chrome_lens_py import LensAPI
    except ImportError as error:
        raise RuntimeError("Brak pakietu chrome-lens-py. Zainstaluj zależności aplikacji.") from error

    async def recognize() -> list[str]:
        pages = []
        started = time.monotonic()
        async with LensAPI(max_concurrent=1, max_retries=2) as api:
            for index, image in enumerate(images, start=1):
                result = await api.process_image(image, output_format="full_text")
                pages.append(str(result.get("ocr_text", "")).strip())
                _report(progress, index, len(images), started)
        return pages

    return OCRResult(markdown_pages=asyncio.run(recognize()))

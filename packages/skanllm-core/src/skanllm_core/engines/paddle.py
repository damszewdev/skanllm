"""Local PaddleOCR pipeline: PP-DocLayoutV4 + PP-OCRv6 det + PP-OCRv6 rec.

Everything runs on CPU through ONNX Runtime.  The model files are Apache-2.0
and are downloaded on demand, like the other optional models in skanLLM.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

from ..djvu import load_pages, page_count
from ..export import ExportDocument
from ..image_ops import quantize_two_bit
from ..markdown import document_to_markdown, normalize_bullet_markers
from ..missed import update_repair
from ..ocr import LayoutBlock, _crop_bbox, _markdown_html
from ..onnx_runtime import Session, available as runtime_available, version as runtime_version
from .base import EngineAdapter, FileContext, Runtime, pdf_toc

MODEL_ROOT = Path.home() / ".cache" / "skanllm" / "paddleocr"
MANIFEST = MODEL_ROOT / "manifest.json"

LAYOUT_REPO = "PaddlePaddle/PP-DocLayoutV4_onnx"
LAYOUT_REVISION = "70eac53301e3c064b848e7c9ec89b30a6f8d65ff"
DET_REPO = "PaddlePaddle/PP-OCRv6_medium_det_onnx"
DET_REVISION = "61323801669c338b7891481ec7bac61ce31b576a"
REC_REPO = "PaddlePaddle/PP-OCRv6_medium_rec_onnx"
REC_REVISION = "50c7eacafc52fa7bcf4194e8cd08e46f8558504b"

FILES = {
    "layout.onnx": {
        "repo": LAYOUT_REPO,
        "revision": LAYOUT_REVISION,
        "remote": "inference.onnx",
        "sha256": "88729081d05408c7435a0c8766dc62f03d655767cca220bae00742e7a0cdf49a",
    },
    "det.onnx": {
        "repo": DET_REPO,
        "revision": DET_REVISION,
        "remote": "inference.onnx",
        "sha256": "eb13b44b25bb36f89528b68720af8a61d9cf381176107f465db1757b65d086e1",
    },
    "rec.onnx": {
        "repo": REC_REPO,
        "revision": REC_REVISION,
        "remote": "inference.onnx",
        "sha256": "9c09abf0957f7968c7586464b7397b84ad2387a0497a351af40e9acc71b673ba",
    },
    "rec.yml": {
        "repo": REC_REPO,
        "revision": REC_REVISION,
        "remote": "inference.yml",
        "sha256": "991b700facf5b50a7de193468207d5f4255b538dde0d312ae3b7c7a9b6873129",
    },
}

LABELS = [
    "abstract",
    "algorithm",
    "aside_text",
    "chart",
    "content",
    "display_formula",
    "doc_title",
    "figure_title",
    "footer",
    "footer_image",
    "footnote",
    "formula_number",
    "header",
    "header_image",
    "image",
    "inline_formula",
    "number",
    "paragraph_title",
    "reference",
    "reference_content",
    "seal",
    "table",
    "text",
    "vertical_text",
    "vision_footnote",
]
IMAGE_CLASSES = {"image", "chart", "header_image", "footer_image"}
DROPPED_CLASSES = {"header", "footer", "number"}
TEXT_CLASSES = {
    "abstract",
    "algorithm",
    "aside_text",
    "content",
    "display_formula",
    "doc_title",
    "figure_title",
    "footnote",
    "formula_number",
    "inline_formula",
    "paragraph_title",
    "reference",
    "reference_content",
    "table",
    "text",
    "vertical_text",
    "vision_footnote",
}


def models_installed() -> bool:
    return MANIFEST.is_file() and all((MODEL_ROOT / name).is_file() for name in FILES)


def status() -> dict:
    installed = models_installed()
    runtime = runtime_available()
    return {
        "runtime": runtime,
        "runtime_version": runtime_version(),
        "models": installed,
        "installed": installed and runtime,
        "size": "~270 MB" if not installed else "270 MB",
    }


def _download(url: str, target: Path, expected: str, label: str, progress=None) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".part")
    digest = hashlib.sha256()
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "skanLLM"})
        with urllib.request.urlopen(request, timeout=120) as response, temporary.open("wb") as stream:
            total = int(response.headers.get("Content-Length", 0) or 0)
            received = 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                stream.write(chunk)
                digest.update(chunk)
                received += len(chunk)
                if progress and total:
                    progress(f"Pobieram {label}… {received * 100 // total}%")
        if digest.hexdigest() != expected:
            raise RuntimeError(f"Suma kontrolna pliku {label} jest nieprawidłowa.")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def install_models(progress=None) -> None:
    if not runtime_available():
        raise RuntimeError(
            "Brak biblioteki ONNX Runtime. AppImage zawiera ją w środku; "
            "w instalacji systemowej zainstaluj onnxruntime albo wskaż "
            "SKANLLM_ONNXRUNTIME_LIB na libonnxruntime.so."
        )
    MODEL_ROOT.mkdir(parents=True, exist_ok=True)
    for name, info in FILES.items():
        target = MODEL_ROOT / name
        if target.is_file():
            continue
        url = f"https://huggingface.co/{info['repo']}/resolve/{info['revision']}/{info['remote']}"
        _download(url, target, info["sha256"], name, progress)
    MANIFEST.write_text(
        json.dumps({"models": list(FILES), "license": "Apache-2.0"}, indent=2),
        encoding="utf-8",
    )
    if progress:
        progress("PaddleOCR gotowy.")


def remove_models() -> None:
    shutil.rmtree(MODEL_ROOT, ignore_errors=True)


def _load_dictionary() -> list[str]:
    import yaml

    data = yaml.safe_load((MODEL_ROOT / "rec.yml").read_text(encoding="utf-8"))
    chars = data.get("PostProcess", {}).get("character_dict", [])
    if not isinstance(chars, list) or not chars:
        raise RuntimeError("Brak słownika PP-OCRv6 w pliku rec.yml.")
    return ["blank", *[str(item) for item in chars], " "]


# ---------------------------------------------------------------------------
# Layout post-processing (quadrilaterals and D²RO reading order)
# ---------------------------------------------------------------------------


def _remove_cycles(count: int, edges: dict) -> list[tuple[int, int]]:
    edges = dict(edges)
    while True:
        graph: dict[int, list[int]] = {index: [] for index in range(count)}
        for left, right in edges:
            graph[left].append(right)
        seen = [False] * count
        stack = [False] * count
        cycle = None

        def dfs(node: int, path: list[int]):
            seen[node] = stack[node] = True
            path.append(node)
            for other in graph[node]:
                if not seen[other]:
                    found = dfs(other, path)
                    if found:
                        return found
                elif stack[other]:
                    return path[path.index(other) :]
            path.pop()
            stack[node] = False
            return None

        for node in range(count):
            if not seen[node]:
                cycle = dfs(node, [])
                if cycle:
                    break
        if not cycle:
            return list(edges)
        weakest = min(
            ((left, right) for left, right in zip(cycle, cycle[1:] + cycle[:1]) if (left, right) in edges),
            key=edges.get,
        )
        del edges[weakest]


def _reading_order(relative: np.ndarray, successor: np.ndarray) -> np.ndarray:
    count = relative.shape[0]
    if count <= 1:
        return np.zeros(count, np.int64)
    candidates = successor > 0
    np.fill_diagonal(candidates, False)
    dag = _remove_cycles(
        count,
        {(int(left), int(right)): float(successor[left, right]) for left, right in zip(*np.nonzero(candidates))},
    )
    parent = list(range(count))

    def find(node: int) -> int:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for left, right in dag:
        parent[find(left)] = find(right)
    components: dict[int, list[int]] = {}
    for node in range(count):
        components.setdefault(find(node), []).append(node)
    damped = np.exp(-np.abs(relative))
    scores = np.where(relative >= 0, 1 / (1 + damped), damped / (1 + damped))
    np.fill_diagonal(scores, 0)
    votes = scores.sum(0)
    sequences = []
    for component in components.values():
        if len(component) > 1:
            members = set(component)
            indegree = {node: 0 for node in component}
            graph: dict[int, list[int]] = {node: [] for node in component}
            for left, right in dag:
                if left in members and right in members:
                    graph[left].append(right)
                    indegree[right] += 1
            ready = sorted(node for node in component if indegree[node] == 0)
            sequence = []
            while ready:
                best = max(ready, key=lambda node: (sum(scores[node][other] for other in ready if other != node), -node))
                ready.remove(best)
                sequence.append(best)
                for other in graph[best]:
                    indegree[other] -= 1
                    if indegree[other] == 0:
                        ready.append(other)
        else:
            sequence = list(component)
        sequences.append((float(np.mean(votes[component])), sequence))
    ranks = np.zeros(count, np.int64)
    for rank, node in enumerate(node for _, sequence in sorted(sequences, key=lambda item: item[0]) for node in sequence):
        ranks[node] = rank
    return ranks


def _nms(classes: np.ndarray, scores: np.ndarray, boxes: np.ndarray) -> np.ndarray:
    order = list(np.argsort(-scores))
    keep = []
    while order:
        current = order.pop(0)
        keep.append(current)
        if not order:
            break
        remaining = boxes[order]
        left = np.maximum(boxes[current, 0], remaining[:, 0])
        top = np.maximum(boxes[current, 1], remaining[:, 1])
        right = np.minimum(boxes[current, 2], remaining[:, 2])
        bottom = np.minimum(boxes[current, 3], remaining[:, 3])
        intersection = np.clip(right - left, 0, None) * np.clip(bottom - top, 0, None)
        area = lambda value: (value[..., 2] - value[..., 0]) * (value[..., 3] - value[..., 1])
        union = area(boxes[current]) + area(remaining) - intersection + 1e-9
        iou = intersection / union
        limits = np.where(classes[np.array(order)] == classes[current], 0.6, 0.98)
        order = [index for index, value, cap in zip(order, iou, limits) if value <= cap]
    return np.array(keep, np.int64)


def _layout_detections(outputs: list[np.ndarray], image_width: int, image_height: int, threshold: float = 0.5) -> list[dict]:
    rows, counts, queries, relative, successor = outputs[:5]
    rows = rows[0] if rows.ndim == 3 else rows
    counts = counts.reshape(-1) if counts.ndim else counts.reshape(1)
    queries = queries[0] if queries.ndim == 2 else queries
    relative = relative[0] if relative.ndim == 3 else relative
    successor = successor[0] if successor.ndim == 3 else successor
    count = int(counts[0])
    rows = rows[:count]
    selected = np.flatnonzero((rows[:, 1] > threshold) & (rows[:, 0] > -1))
    if len(selected) == 0:
        return []
    selected_rows = rows[selected]
    selected_queries = queries[:count][selected]
    unique = np.unique(selected_queries)
    classes = selected_rows[:, 0].astype(np.int64)
    scores = selected_rows[:, 1]
    quad = selected_rows[:, 2:10].reshape(-1, 4, 2) + np.array(
        [0.5 * image_width / 800, 0.5 * image_height / 800], np.float32
    )
    boxes = np.concatenate([quad.min(1), quad.max(1)], 1)
    order = _reading_order(relative[np.ix_(unique, unique)], successor[np.ix_(unique, unique)])[
        np.searchsorted(unique, selected_queries)
    ]
    keep = _nms(classes, scores, boxes)
    classes, scores, boxes, quad, order = classes[keep], scores[keep], boxes[keep], quad[keep], order[keep]
    if len(boxes) > 1 and 14 in set(classes.tolist()):
        limit = 0.82 if image_width > image_height else 0.93
        big = (classes == 14) & (
            (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1]) > limit * image_width * image_height
        )
        if not big.all():
            classes, scores, boxes, quad, order = classes[~big], scores[~big], boxes[~big], quad[~big], order[~big]
    result = []
    for index in np.argsort(order, kind="stable"):
        left, top, right, bottom = boxes[index]
        result.append(
            {
                "class_id": int(classes[index]),
                "label": LABELS[int(classes[index])],
                "score": float(scores[index]),
                "bbox": [
                    max(0, int(round(left))),
                    max(0, int(round(top))),
                    min(image_width, int(round(right))),
                    min(image_height, int(round(bottom))),
                ],
                "quad": [[round(float(x), 1), round(float(y), 1)] for x, y in quad[index]],
            }
        )
    return result


# ---------------------------------------------------------------------------
# Detection and recognition
# ---------------------------------------------------------------------------


def _det_preprocess(image: np.ndarray, limit_side: int, limit_type: str) -> tuple[np.ndarray, float, float]:
    import cv2

    height, width = image.shape[:2]
    if limit_type == "max":
        ratio = float(limit_side) / max(height, width) if max(height, width) > limit_side else 1.0
    else:
        ratio = float(limit_side) / min(height, width) if min(height, width) < limit_side else 1.0
    resized_height, resized_width = int(height * ratio), int(width * ratio)
    if max(resized_height, resized_width) > 4000:
        ratio = 4000 / max(resized_height, resized_width)
        resized_height, resized_width = int(resized_height * ratio), int(resized_width * ratio)
    resized_height = max(int(round(resized_height / 32) * 32), 32)
    resized_width = max(int(round(resized_width / 32) * 32), 32)
    resized = cv2.resize(image, (resized_width, resized_height)) if (resized_height, resized_width) != (height, width) else image
    normalized = (
        resized.astype(np.float32) / 255.0 - np.array([0.485, 0.456, 0.406], np.float32)
    ) / np.array([0.229, 0.224, 0.225], np.float32)
    return np.ascontiguousarray(normalized.transpose(2, 0, 1))[None], resized_height / height, resized_width / width


def _order_quad(points: np.ndarray) -> np.ndarray:
    total = points.sum(1)
    difference = np.diff(points, axis=1).ravel()
    return np.array(
        [
            points[np.argmin(total)],
            points[np.argmin(difference)],
            points[np.argmax(total)],
            points[np.argmax(difference)],
        ],
        np.float32,
    )


def _detect_lines(engine: "PaddleOCR", image: np.ndarray, *, limit_side: int = 736, limit_type: str = "min") -> list[np.ndarray]:
    import cv2

    tensor, ratio_h, ratio_w = _det_preprocess(image, limit_side, limit_type)
    probability = engine.det.run({"x": tensor})[0][0, 0]
    segmentation = (probability > 0.2).astype(np.uint8)
    segmentation = cv2.dilate(segmentation, np.ones((2, 2), np.uint8))
    contours, _ = cv2.findContours(segmentation, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    boxes = []
    for contour in contours:
        if len(contour) < 4 or cv2.contourArea(contour) < 4:
            continue
        rect = cv2.minAreaRect(contour)
        (center_x, center_y), (width, height), _ = rect
        if min(width, height) < 3:
            continue
        points = cv2.boxPoints(rect)
        mask = np.zeros(probability.shape, np.uint8)
        cv2.fillPoly(mask, [points.astype(np.int32)], 1)
        if not mask.any() or float(probability[mask > 0].mean()) < 0.45:
            continue
        area = width * height
        perimeter = 2 * (width + height)
        distance = area * 1.4 / perimeter if perimeter else 0
        scale_x = (width + 2 * distance) / width if width else 1.0
        scale_y = (height + 2 * distance) / height if height else 1.0
        points = (points - np.array([center_x, center_y], np.float32)) * np.array(
            [scale_x, scale_y], np.float32
        ) + np.array([center_x, center_y], np.float32)
        points[:, 0] /= ratio_w
        points[:, 1] /= ratio_h
        boxes.append(_order_quad(points))
    boxes.sort(key=lambda box: (float(box[:, 1].mean()), float(box[:, 0].min())))
    return boxes


def _crop_quad(image: np.ndarray, points: np.ndarray) -> np.ndarray | None:
    import cv2

    width = int(max(np.linalg.norm(points[0] - points[1]), np.linalg.norm(points[3] - points[2])))
    height = int(max(np.linalg.norm(points[0] - points[3]), np.linalg.norm(points[1] - points[2])))
    if width < 2 or height < 2:
        return None
    target = np.array([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]], np.float32)
    matrix = cv2.getPerspectiveTransform(points.astype(np.float32), target)
    return cv2.warpPerspective(image, matrix, (width, height), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def _rec_prepare(image: np.ndarray) -> np.ndarray:
    import cv2

    height, width = image.shape[:2]
    target_width = min(3200, max(320, int(np.ceil(48 * width / max(height, 1)))))
    resized = cv2.resize(image, (target_width, 48), interpolation=cv2.INTER_LINEAR)
    array = resized.astype(np.float32).transpose(2, 0, 1) / 255.0
    return (array - 0.5) / 0.5


def _projection_crops(image: np.ndarray) -> list[np.ndarray]:
    """Split a text block into line crops using horizontal projection.

    It is much faster and more reliable than a detector on low-contrast or
    coloured text, and layout regions already isolate the columns.
    """

    import cv2

    height, width = image.shape[:2]
    if height < 4 or width < 4:
        return []
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    counts = (binary > 0).sum(1)
    threshold = max(2, width // 80)
    active = counts > threshold
    bands: list[tuple[int, int]] = []
    start = None
    for index, value in enumerate(active):
        if value and start is None:
            start = index
        elif not value and start is not None:
            if index - start >= 2:
                bands.append((start, index))
            start = None
    if start is not None and len(active) - start >= 2:
        bands.append((start, len(active)))
    merged: list[tuple[int, int]] = []
    for top, bottom in bands:
        if merged and top - merged[-1][1] <= 3:
            merged[-1] = (merged[-1][0], bottom)
        else:
            merged.append((top, bottom))
    return [image[max(0, top - 2) : min(height, bottom + 2)] for top, bottom in merged]


def _block_text(block: LayoutBlock) -> str:
    return re.sub(r"<[^>]+>", " ", block.html or "").strip()


def _dedupe_short_blocks(blocks: list[LayoutBlock]) -> list[LayoutBlock]:
    """Drop a short duplicate that the layout model nested inside a longer block."""

    result: list[LayoutBlock] = []
    for block in blocks:
        text = _block_text(block)
        if block.crop is not None or block.label in {"Picture", "Table"}:
            result.append(block)
            continue
        if len(text) <= 12:
            inner = block.bbox
            duplicate = False
            for other in blocks:
                if other is block or len(_block_text(other)) <= max(12, len(text) * 2):
                    continue
                outer = other.bbox
                if (
                    inner[0] >= outer[0] - 2
                    and inner[1] >= outer[1] - 2
                    and inner[2] <= outer[2] + 2
                    and inner[3] <= outer[3] + 2
                ):
                    duplicate = True
                    break
            if duplicate:
                continue
        result.append(block)
    for order, block in enumerate(result):
        block.reading_order = order
    return result


def _join_lines(lines: list[str]) -> str:
    text = ""
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if text.endswith("-") and len(text) > 1 and text[-2].isalpha():
            text = text[:-1] + line
        else:
            text = f"{text} {line}".strip()
    return text


class PaddleOCR:
    """Layout-aware local OCR.  Load once and feed pages one by one."""

    def __init__(self, *, threads: int = 0, keep_furniture: bool = False):
        if not models_installed():
            raise RuntimeError("Modele PaddleOCR nie są pobrane. Użyj Ustawienia → Modele.")
        self.threads = threads or min(8, os.cpu_count() or 4)
        self.keep_furniture = keep_furniture
        started = time.monotonic()
        self.layout = Session(MODEL_ROOT / "layout.onnx", threads=self.threads)
        self.det = Session(MODEL_ROOT / "det.onnx", threads=self.threads)
        self.rec = Session(MODEL_ROOT / "rec.onnx", threads=self.threads)
        self.characters = _load_dictionary()
        self.load_seconds = time.monotonic() - started

    def close(self) -> None:
        for session in (getattr(self, "layout", None), getattr(self, "det", None), getattr(self, "rec", None)):
            if session is not None:
                session.close()

    def _recognize(self, crops: list[np.ndarray]) -> list[str]:
        if not crops:
            return []
        texts = []
        for crop in crops:
            output = self.rec.run({"x": _rec_prepare(crop)[None]})[0][0]
            sequence = output.argmax(-1)
            selection = np.ones(len(sequence), dtype=bool)
            selection[1:] = sequence[1:] != sequence[:-1]
            selection &= sequence != 0
            texts.append("".join(self.characters[item] for item in sequence[selection]).strip())
        return texts

    def _text_in_region(self, image: np.ndarray) -> str:
        crops = _projection_crops(image)
        if not crops:
            boxes = _detect_lines(self, image, limit_side=480, limit_type="min")
            crops = [crop for box in boxes if (crop := _crop_quad(image, box)) is not None]
        return _join_lines(self._recognize(crops))

    def _block_html(self, label: str, text: str) -> str:
        from html import escape

        text = text.strip()
        if not text or (len(text) < 2 and not text.isalnum()):
            return ""
        if label == "paragraph_title" or label == "doc_title":
            return f"<h2>{escape(text)}</h2>"
        if label == "figure_title":
            return f"<p><em>{escape(text)}</em></p>"
        return f"<p>{escape(text)}</p>"

    def process_page(self, page: Image.Image) -> list[LayoutBlock]:
        import cv2

        rgb = np.asarray(page.convert("RGB"))
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        height, width = bgr.shape[:2]
        preview = cv2.resize(rgb, (800, 800), interpolation=cv2.INTER_CUBIC)
        tensor = np.ascontiguousarray(preview.transpose(2, 0, 1))[None].astype(np.float32) / 255.0
        outputs = self.layout.run(
            {
                "image": tensor,
                "im_shape": np.full((1, 2), 800, np.float32),
                "scale_factor": np.array([[800 / height, 800 / width]], np.float32),
            }
        )
        regions = _layout_detections(outputs, width, height)
        prepared: dict[int, list[np.ndarray]] = {}
        for index, region in enumerate(regions):
            label = region["label"]
            left, top, right, bottom = region["bbox"]
            if label not in TEXT_CLASSES or right - left < 2 or bottom - top < 2:
                continue
            if label in DROPPED_CLASSES and not self.keep_furniture:
                continue
            padding = 4
            crop = bgr[
                max(0, top - padding) : min(height, bottom + padding),
                max(0, left - padding) : min(width, right + padding),
            ]
            if crop.size == 0:
                continue
            crops = _projection_crops(crop)
            if not crops:
                boxes = _detect_lines(self, crop, limit_side=480, limit_type="min")
                crops = [item for box in boxes if (item := _crop_quad(crop, box)) is not None]
            if crops:
                prepared[index] = crops
        flat_crops = [crop for index in sorted(prepared) for crop in prepared[index]]
        flat_text = self._recognize(flat_crops)
        region_text: dict[int, str] = {}
        cursor = 0
        for index in sorted(prepared):
            count = len(prepared[index])
            region_text[index] = _join_lines(flat_text[cursor : cursor + count])
            cursor += count
        blocks: list[LayoutBlock] = []
        order = 0
        for index, region in enumerate(regions):
            label = region["label"]
            left, top, right, bottom = region["bbox"]
            if right - left < 2 or bottom - top < 2:
                continue
            if label in DROPPED_CLASSES and not self.keep_furniture:
                continue
            bbox = [float(left), float(top), float(right), float(bottom)]
            polygon = [[float(x), float(y)] for x, y in region["quad"]]
            width_percent = (right - left) / width * 100
            if label in IMAGE_CLASSES or label == "seal":
                crop = _crop_bbox(page, bbox, padding=2)
                if crop is None:
                    continue
                blocks.append(
                    LayoutBlock(
                        "Picture",
                        bbox,
                        polygon,
                        "",
                        order,
                        skipped=True,
                        crop=crop,
                        width_percent=width_percent,
                        page_width=width,
                        page_height=height,
                    )
                )
                order += 1
                continue
            if label not in TEXT_CLASSES:
                continue
            html = self._block_html(label, normalize_bullet_markers(region_text.get(index, "")))
            if not html:
                continue
            blocks.append(
                LayoutBlock(
                    "SectionHeader" if label in {"paragraph_title", "doc_title"} else ("Table" if label == "table" else ("Equation" if "formula" in label else "Text")),
                    bbox,
                    polygon,
                    html,
                    order,
                    width_percent=width_percent,
                    page_width=width,
                    page_height=height,
                )
            )
            order += 1
        if not blocks:
            text = self._text_in_region(bgr)
            if text:
                blocks.append(
                    LayoutBlock(
                        "Text",
                        [0.0, 0.0, float(width), float(height)],
                        [[0.0, 0.0], [float(width), 0.0], [float(width), float(height)], [0.0, float(height)]],
                        _markdown_html(normalize_bullet_markers(text)),
                        0,
                        width_percent=100.0,
                        page_width=width,
                        page_height=height,
                    )
                )
        return _dedupe_short_blocks(blocks)


class PaddleRuntime(Runtime):
    def __init__(self, processor):
        self.processor = processor


class PaddleEngine(EngineAdapter):
    key = "paddle"
    label = "PaddleOCR PP-DocLayoutV4 + PP-OCRv6"
    catalog_label = "PaddleOCR PP-DocLayoutV4 + PP-OCRv6"
    settings_label = "PaddleOCR PP-DocLayoutV4 + PP-OCRv6 (CPU)"
    default_model = "paddleocr-local"
    reference = "paddle:local"
    aliases = ("paddle", "paddleocr", "paddle:local")
    needs_server = False
    mode = "local"
    supports_grounding = False
    uses_parallel = True
    uses_dpi = True
    repairs_missed = True
    catalog = True
    manageable = True

    def open(self, config, *, progress=None) -> PaddleRuntime:
        return PaddleRuntime(PaddleOCR())

    def label_for(self, model: str) -> str:
        return self.label

    def status(self, installed_models: dict | None = None) -> dict:
        return status()

    def install(self, progress=None) -> None:
        install_models(progress)

    def remove(self) -> None:
        remove_models()

    def repair_missed_pages(self, ctx: FileContext, document: ExportDocument, pages: list[int]) -> int:
        images = load_pages(ctx.path, ctx.render_dpi, page_range=pages)
        if not images:
            return 0
        selected = pages[: len(images)]
        blocks = []
        started = time.monotonic()
        for position, image in enumerate(images, start=1):
            ctx.check_cancel()
            model_image = quantize_two_bit(image) if getattr(ctx.config, "two_bit_input", False) else image
            blocks.append(ctx.runtime.processor.process_page(model_image))
            elapsed = max(time.monotonic() - started, 0.001)
            ctx.report(position, len(images), elapsed, position / elapsed, (len(images) - position) * elapsed / position)
        return update_repair(document, selected, blocks=blocks)

    def doctor_line(self, installed_models: dict | None = None) -> str:
        state = status()
        version = state.get("runtime_version") or "brak"
        return f"{self.label}: {'gotowy' if state['installed'] else 'brak modeli'} (ONNX Runtime {version})"

    def recognize_file(self, ctx: FileContext) -> tuple[str, ExportDocument]:
        config = ctx.config
        path = ctx.path
        name = ctx.name
        dpi = ctx.render_dpi
        parallel = max(1, config.parallel)
        if path.suffix.lower() in {".pdf", ".djvu", ".djv"}:
            total_pages = page_count(path)
            if not total_pages:
                raise RuntimeError("Dokument nie zawiera stron.")
            ctx.file_pages(total_pages)
            session = ctx.session
            index = ctx.index
            done_pages = session.pages_done(index) if session is not None else 0
            page_blocks = session.load_blocks(index)[:done_pages] if session is not None and done_pages else []
            chunk_size = max(1, min(parallel, 2))
            started = time.monotonic()
            cover = None
            for offset in range(done_pages, total_pages, chunk_size):
                ctx.check_cancel()
                images = load_pages(
                    path,
                    dpi,
                    page_range=list(range(offset, min(offset + chunk_size, total_pages))),
                )
                if not images:
                    continue
                if cover is None:
                    cover = images[0].copy()
                new_blocks = []
                for image in images:
                    ctx.check_cancel()
                    model_image = quantize_two_bit(image) if getattr(config, "two_bit_input", False) else image
                    block = ctx.runtime.processor.process_page(model_image)
                    page_blocks.append(block)
                    new_blocks.append(block)
                    processed = len(page_blocks)
                    elapsed = max(time.monotonic() - started, 0.001)
                    completed_now = max(processed - done_pages, 0)
                    speed = completed_now / elapsed if completed_now else 0
                    eta = max(total_pages - processed, 0) / speed if speed else 0
                    ctx.report(processed, total_pages, elapsed, speed, eta)
                if session is not None and new_blocks:
                    session.append_blocks(index, name, new_blocks)
                ctx.check_pause()
            markdown = document_to_markdown(name, page_blocks)
            export_doc = ExportDocument(
                name,
                [(None, page) for page in page_blocks],
                layout=False,
                cover=cover,
                pdf_toc=pdf_toc(path),
            )
            return markdown, export_doc

        images = load_pages(path, dpi)
        if not images:
            raise RuntimeError("Dokument nie zawiera stron.")
        ctx.file_pages(len(images))
        page_blocks = []
        started = time.monotonic()
        for page_number, image in enumerate(images, start=1):
            ctx.check_cancel()
            model_image = quantize_two_bit(image) if getattr(config, "two_bit_input", False) else image
            page_blocks.append(ctx.runtime.processor.process_page(model_image))
            elapsed = max(time.monotonic() - started, 0.001)
            speed = page_number / elapsed
            eta = max(len(images) - page_number, 0) / speed if speed else 0
            ctx.report(page_number, len(images), elapsed, speed, eta)
        markdown = document_to_markdown(name, page_blocks)
        export_doc = ExportDocument(
            name,
            [(None, page) for page in page_blocks],
            layout=False,
            cover=images[0] if images else None,
            pdf_toc=pdf_toc(path),
            source=path,
            source_dpi=dpi,
        )
        return markdown, export_doc

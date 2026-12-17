"""AI editor client: batched JSON decisions against the local chat endpoint."""

from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

from skanllm_redactor import (
    build_heading_prompt,
    build_image_break_prompt,
    build_list_prompt,
    build_merge_prompt,
    build_metadata_prompt,
    build_reorder_prompt,
)

from ..export import IMAGE_LABELS
from ..llm import chat_content, model_alias, normalize_url
from .models import EditorModel

QWEN_MODEL = "hf://unsloth/Qwen3.5-9B-GGUF:Q4_K_M"
THINKING_TOKEN_BUDGET = 4096


def bbox(block) -> list[float]:
    value = getattr(block, "bbox", None)
    if value is not None:
        return [float(item) for item in value]
    polygon = block.polygon
    xs = [float(point[0]) for point in polygon]
    ys = [float(point[1]) for point in polygon]
    return [min(xs), min(ys), max(xs), max(ys)]


def block_text(block) -> str:
    label = str(getattr(block, "label", "")).lower()
    if label in IMAGE_LABELS:
        return str(getattr(block, "description", "") or "").strip()
    html = str(getattr(block, "html", "") or "").strip()
    if html:
        return BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    return str(getattr(block, "text", "") or "").strip()


class FlowEditor:
    def __init__(
        self,
        url: str,
        model: str = QWEN_MODEL,
        label: str | None = None,
        spec: EditorModel | None = None,
        max_requests: int | None = None,
        thinking: bool = False,
    ):
        self.endpoint = f"{normalize_url(url)}/chat/completions"
        self.model = model_alias(model)
        self.label = label or self.model
        self.spec = spec
        self.max_requests = max_requests
        self.thinking = bool(thinking)
        self.last_error: str | None = None
        self.request_count = 0
        self.total_requests = 0

    def _generation(self, max_tokens: int) -> dict:
        options = {"max_tokens": max_tokens}
        if self.spec is None:
            return options | {"temperature": 0.2, "top_p": 0.8}
        options["temperature"] = self.spec.temperature
        if self.spec.top_p is not None:
            options["top_p"] = self.spec.top_p
        if self.spec.top_k is not None:
            options["top_k"] = self.spec.top_k
        if self.spec.repetition_penalty is not None:
            options["repetition_penalty"] = self.spec.repetition_penalty
        return options

    def _request(self, payload: dict) -> dict:
        if self.max_requests is not None and self.total_requests >= self.max_requests:
            raise RuntimeError(f"{self.label}: przekroczono limit {self.max_requests} zapytań redaktora.")
        self.request_count += 1
        self.total_requests += 1
        if self.thinking:
            payload = dict(payload)
            desired = int(payload.get("max_tokens", 512)) + THINKING_TOKEN_BUDGET
            if self.spec is not None:
                prompt_chars = sum(
                    len(str(message.get("content", ""))) for message in payload.get("messages", [])
                )
                available = self.spec.ctx_size - prompt_chars // 3 - 64
                desired = min(desired, max(256, available))
            payload["max_tokens"] = desired
        content = chat_content(self.endpoint, payload, label=self.label, missing="JSON")
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE).strip()
        start = content.find("{")
        if start < 0:
            raise RuntimeError(f"{self.label} nie zwrócił obiektu JSON.")
        try:
            data, _ = json.JSONDecoder().raw_decode(content, start)
        except json.JSONDecodeError:
            end = content.rfind("}")
            if end < start:
                raise RuntimeError(f"{self.label} nie zwrócił obiektu JSON.")
            try:
                data = json.loads(content[start : end + 1])
            except json.JSONDecodeError as error:
                raise RuntimeError(f"{self.label} zwrócił nieprawidłowy JSON: {error}") from error
        if not isinstance(data, dict):
            raise RuntimeError(f"{self.label} nie zwrócił obiektu JSON.")
        return data

    def order_page(self, page: int, blocks: list, size: tuple[int, int]) -> list[int] | None:
        self.last_error = None
        items = [
            {"id": index, "bbox": [round(value, 1) for value in bbox(block)], "text": block_text(block)[:600]}
            for index, block in enumerate(blocks)
        ]
        prompt = build_reorder_prompt(items, page=page, size=size, language="")
        try:
            data = self._request(
                {
                    "model": self.model,
                    "messages": [{"role": "user", "content": prompt}],
                    **self._generation(1024),
                    "chat_template_kwargs": {"enable_thinking": self.thinking},
                }
            )
        except RuntimeError as error:
            self.last_error = str(error)
            return None
        order = data.get("order")
        if not isinstance(order, list):
            return None
        cleaned = []
        for item in order:
            if isinstance(item, bool):
                return None
            if isinstance(item, int):
                cleaned.append(item)
            elif isinstance(item, str) and item.isdigit():
                cleaned.append(int(item))
            else:
                return None
        return cleaned

    def metadata(self, text: str) -> dict[str, str] | None:
        """Ask the editor for bibliographic fields printed in the text."""

        self.last_error = None
        prompt = build_metadata_prompt(text)
        try:
            data = self._request(
                {
                    "model": self.model,
                    "messages": [{"role": "user", "content": prompt}],
                    **self._generation(256),
                    "chat_template_kwargs": {"enable_thinking": self.thinking},
                }
            )
        except RuntimeError as error:
            self.last_error = str(error)
            return None
        fields = ("title", "author", "publisher", "year", "identifier", "language")
        return {key: data[key] for key in fields if isinstance(data.get(key), str)}

    def headings(self, blocks: list[dict]) -> dict[int, int] | None:
        """Ask the editor which blocks are headings and at which level."""

        self.last_error = None
        result: dict[int, int] = {}
        previous_level = 0
        for offset in range(0, len(blocks), 24):
            batch = blocks[offset : offset + 24]
            prompt = build_heading_prompt(batch, previous_level=previous_level, language="")
            try:
                data = self._request(
                    {
                        "model": self.model,
                        "messages": [{"role": "user", "content": prompt}],
                        **self._generation(512),
                        "chat_template_kwargs": {"enable_thinking": self.thinking},
                    }
                )
            except RuntimeError as error:
                self.last_error = str(error)
                return None
            items = data.get("headings")
            if not isinstance(items, list):
                return None
            batch_ids = {item["id"] for item in batch}
            for item in items:
                if not isinstance(item, dict):
                    continue
                identifier = item.get("id")
                level = item.get("level")
                if isinstance(identifier, str) and identifier.isdigit():
                    identifier = int(identifier)
                if isinstance(identifier, int) and not isinstance(identifier, bool) and identifier in batch_ids and isinstance(level, int):
                    result[identifier] = level
                    previous_level = level
        return result

    def image_breaks(self, candidates: list[dict]) -> dict[int, str]:
        self.last_error = None
        result: dict[int, str] = {}
        for offset in range(0, len(candidates), 8):
            batch = candidates[offset : offset + 8]
            batch_ids = {item["id"] for item in batch}
            items = [
                {
                    "id": item["id"],
                    "before": item["before"][-320:],
                    "after": item["after"][:420],
                }
                for item in batch
            ]
            prompt = build_image_break_prompt(items, language="")
            try:
                data = self._request(
                    {
                        "model": self.model,
                        "messages": [{"role": "user", "content": prompt}],
                        **self._generation(512),
                        "chat_template_kwargs": {"enable_thinking": self.thinking},
                    }
                )
            except RuntimeError as error:
                self.last_error = str(error)
                break
            actions = data.get("actions")
            if not isinstance(actions, list):
                continue
            for action in actions:
                if not isinstance(action, dict):
                    continue
                candidate_id = action.get("id")
                value = action.get("action")
                if isinstance(candidate_id, str) and candidate_id.isdigit():
                    candidate_id = int(candidate_id)
                if isinstance(candidate_id, int) and not isinstance(candidate_id, bool) and candidate_id in batch_ids and value in {"merge", "split", "keep"}:
                    result[candidate_id] = value
        return result

    @staticmethod
    def _valid_levels(levels, count: int) -> list[int] | None:
        if not isinstance(levels, list) or len(levels) != count:
            return None
        cleaned = []
        previous = 0
        for value in levels:
            if isinstance(value, bool) or not isinstance(value, int):
                return None
            if value < 1 or value > previous + 1:
                return None
            cleaned.append(value)
            previous = value
        return cleaned

    def list_levels(self, groups: list[dict]) -> dict[int, list[int]]:
        self.last_error = None
        result: dict[int, list[int]] = {}
        for offset in range(0, len(groups), 8):
            batch = groups[offset : offset + 8]
            batch_ids = {group["id"] for group in batch}
            items = [
                {
                    "id": group["id"],
                    "items": [str(text)[:180] for text in group["items"][:30]],
                }
                for group in batch
            ]
            prompt = build_list_prompt(items, language="")
            token_budget = min(1024, 32 + 8 * sum(len(item["items"]) for item in items))
            try:
                data = self._request(
                    {
                        "model": self.model,
                        "messages": [{"role": "user", "content": prompt}],
                        **self._generation(token_budget),
                        "chat_template_kwargs": {"enable_thinking": self.thinking},
                    }
                )
            except RuntimeError as error:
                self.last_error = str(error)
                return result
            entries = data.get("groups")
            if not isinstance(entries, list):
                self.last_error = f"{self.label} zwrócił nieprawidłowe poziomy listy."
                return result
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                group_id = entry.get("id")
                if isinstance(group_id, bool) or not isinstance(group_id, int) or group_id not in batch_ids:
                    continue
                group = next(item for item in batch if item["id"] == group_id)
                levels = self._valid_levels(entry.get("levels"), len(group["items"]))
                if levels is None:
                    self.last_error = f"{self.label} zwrócił nieprawidłowe poziomy listy."
                    continue
                result[group_id] = levels
        return result

    def merge_pairs(self, candidates: list[tuple[int, int, int, int]], pages: list[tuple[object, list]]) -> set[int]:
        self.last_error = None
        selected: set[int] = set()
        for offset in range(0, len(candidates), 12):
            batch = candidates[offset : offset + 12]
            pairs = []
            for index, (left_page, left_index, right_page, right_index) in enumerate(batch):
                left = block_text(pages[left_page][1][left_index])[-500:]
                right = block_text(pages[right_page][1][right_index])[:500]
                pairs.append({"id": index, "left": left, "right": right})
            prompt = build_merge_prompt(pairs, language="")
            try:
                data = self._request(
                    {
                        "model": self.model,
                        "messages": [{"role": "user", "content": prompt}],
                        **self._generation(512),
                        "chat_template_kwargs": {"enable_thinking": self.thinking},
                    }
                )
            except RuntimeError as error:
                self.last_error = str(error)
                return set()
            rejected = data.get("reject")
            if isinstance(rejected, list):
                rejected_ids = {item for item in rejected if isinstance(item, int) and 0 <= item < len(batch)}
                selected.update(offset + index for index in range(len(batch)) if index not in rejected_ids)
                continue
            merged = data.get("merge", [])
            if not isinstance(merged, list):
                return set()
            selected.update(offset + item for item in merged if isinstance(item, int) and 0 <= item < len(batch))
        return selected

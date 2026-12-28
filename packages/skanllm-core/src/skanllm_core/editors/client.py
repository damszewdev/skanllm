"""AI editor client: batched JSON decisions against the local chat endpoint."""

from __future__ import annotations

import os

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
from .json_repair import parse_json_object
from .models import EditorModel

QWEN_MODEL = "hf://unsloth/Qwen3.5-9B-GGUF:Q4_K_M"
THINKING_TOKEN_BUDGET = 4096
DEFAULT_JSON_RETRIES = 1

REDACTOR_JSON_SCHEMAS = {
    "reorder": {
        "type": "object",
        "properties": {"order": {"type": "array", "items": {"type": "integer"}}},
        "required": ["order"],
        "additionalProperties": False,
    },
    "metadata": {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "author": {"type": "string"},
            "publisher": {"type": "string"},
            "year": {"type": "string"},
            "identifier": {"type": "string"},
            "language": {"type": "string"},
        },
        "required": ["title", "author", "publisher", "year", "identifier", "language"],
        "additionalProperties": False,
    },
    "heading": {
        "type": "object",
        "properties": {
            "headings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"id": {"type": "integer"}, "level": {"type": "integer"}},
                    "required": ["id", "level"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["headings"],
        "additionalProperties": False,
    },
    "image_break": {
        "type": "object",
        "properties": {
            "actions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer"},
                        "action": {"type": "string", "enum": ["merge", "split", "keep"]},
                    },
                    "required": ["id", "action"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["actions"],
        "additionalProperties": False,
    },
    "list": {
        "type": "object",
        "properties": {
            "groups": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer"},
                        "levels": {"type": "array", "items": {"type": "integer"}},
                    },
                    "required": ["id", "levels"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["groups"],
        "additionalProperties": False,
    },
    "merge": {
        "type": "object",
        "properties": {"reject": {"type": "array", "items": {"type": "integer"}}},
        "required": ["reject"],
        "additionalProperties": False,
    },
}


def _schema_format(task: str) -> dict:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": f"redactor_{task}",
            "strict": True,
            "schema": REDACTOR_JSON_SCHEMAS[task],
        },
    }


class JsonValidationError(RuntimeError):
    """The reply parsed as JSON, but failed task validation after retries."""

    def __init__(self, message: str, data: dict):
        super().__init__(message)
        self.data = data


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
        json_retries: int | None = None,
        json_mode: bool = True,
    ):
        self.endpoint = f"{normalize_url(url)}/chat/completions"
        self.model = model_alias(model)
        self.label = label or self.model
        self.spec = spec
        self.max_requests = max_requests
        self.thinking = bool(thinking)
        if json_retries is None:
            try:
                json_retries = int(os.environ.get("SKANLLM_EDITOR_JSON_RETRIES", DEFAULT_JSON_RETRIES))
            except ValueError:
                json_retries = DEFAULT_JSON_RETRIES
        self.json_retries = max(0, min(3, int(json_retries)))
        self.json_mode = bool(json_mode)
        self._rejected_formats: set[str] = set()
        self._task_validator = None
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

    def _consume_request_budget(self) -> None:
        if self.max_requests is not None and self.total_requests >= self.max_requests:
            raise RuntimeError(f"{self.label}: przekroczono limit {self.max_requests} zapytań redaktora.")
        self.request_count += 1
        self.total_requests += 1

    def _prepare_payload(self, payload: dict) -> dict:
        prepared = dict(payload)
        if self.thinking:
            desired = int(prepared.get("max_tokens", 512)) + THINKING_TOKEN_BUDGET
            if self.spec is not None:
                prompt_chars = sum(
                    len(str(message.get("content", ""))) for message in prepared.get("messages", [])
                )
                available = self.spec.ctx_size - prompt_chars // 3 - 64
                desired = min(desired, max(256, available))
            prepared["max_tokens"] = desired
        return prepared

    @staticmethod
    def _is_format_rejection(error: RuntimeError) -> bool:
        details = str(error).lower()
        non_format = (
            "context",
            "too long",
            "exceed",
            "n_ctx",
            "max_tokens",
            "out of memory",
            "model not found",
            "does not exist",
            "invalid model",
        )
        if any(token in details for token in non_format):
            return False
        if any(
            token in details
            for token in (
                "response_format",
                "json_schema",
                "json schema",
                "json_object",
                "grammar",
                "sampler",
                "unsupported",
                "not supported",
                "schema",
            )
        ):
            return True
        return any(token in details for token in ("400", "422"))

    def _format_candidates(self, payload: dict) -> list[dict | None]:
        if not self.json_mode:
            return [None]
        requested = payload.get("response_format")
        if requested is None:
            requested = {"type": "json_object"}
        candidates: list[dict] = []
        if isinstance(requested, dict):
            kind = requested.get("type")
            if kind == "json_schema":
                if "json_schema" not in self._rejected_formats:
                    candidates.append(requested)
                if "json_object" not in self._rejected_formats:
                    candidates.append({"type": "json_object"})
            elif kind == "json_object":
                if "json_object" not in self._rejected_formats:
                    candidates.append(requested)
            else:
                candidates.append(requested)
        elif requested is not None:
            candidates.append(requested)
        return [*candidates, None]

    def _complete_chat(self, payload: dict) -> str:
        last_error: RuntimeError | None = None
        for response_format in self._format_candidates(payload):
            outgoing = dict(payload)
            if response_format is None:
                outgoing.pop("response_format", None)
            else:
                outgoing["response_format"] = response_format
            try:
                return chat_content(self.endpoint, outgoing, label=self.label, missing="JSON")
            except RuntimeError as error:
                if response_format is None or not self._is_format_rejection(error):
                    raise
                kind = response_format.get("type") if isinstance(response_format, dict) else "unknown"
                if kind:
                    self._rejected_formats.add(str(kind))
                last_error = error
        if last_error is not None:
            raise last_error
        raise RuntimeError(f"{self.label} nie zwrócił obiektu JSON.")

    def _repair_payload(self, payload: dict, invalid_content: str, reason: str = "") -> dict:
        repaired = dict(payload)
        messages = list(repaired.get("messages") or [])
        if invalid_content.strip():
            messages.append({"role": "assistant", "content": invalid_content[:4000]})
        if reason:
            instruction = (
                f"Your previous reply did not match the required JSON schema: {reason}. "
                "Return ONLY one valid JSON object matching the schema above. Use double quotes, "
                "escape quotes and newlines inside strings, close every opening brace, bracket "
                "and quote, do not use trailing commas, comments or markdown fences, and add no prose."
            )
        else:
            instruction = (
                "Your previous reply was not valid JSON. Return ONLY one valid JSON object "
                "matching the schema above. Use double quotes, escape quotes and newlines inside "
                "strings, close every opening brace, bracket and quote, do not use trailing commas, "
                "comments or markdown fences, and add no prose."
            )
        messages.append({"role": "user", "content": instruction})
        repaired["messages"] = messages
        max_tokens = int(repaired.get("max_tokens", 512) or 512)
        cap = 4096 + (THINKING_TOKEN_BUDGET if self.thinking else 0)
        desired = min(max_tokens * 2, cap)
        if self.spec is not None:
            prompt_chars = sum(len(str(message.get("content", ""))) for message in messages)
            available = self.spec.ctx_size - prompt_chars // 3 - 64
            desired = min(desired, max(256, available))
        repaired["max_tokens"] = max(max_tokens, desired)
        return repaired

    def _request(self, payload: dict) -> dict:
        prepared = self._prepare_payload(payload)
        validate = self._task_validator
        attempts = 1 + self.json_retries
        invalid_content = ""
        reason = ""
        last_data: dict | None = None
        for attempt in range(attempts):
            self._consume_request_budget()
            current = prepared if attempt == 0 else self._repair_payload(prepared, invalid_content, reason)
            try:
                content = self._complete_chat(current)
            except (RuntimeError, ValueError) as error:
                if attempt > 0 and reason and (
                    isinstance(error, ValueError) or "nie zwrócił" in str(error)
                ):
                    raise RuntimeError(f"{self.label} zwrócił nieprawidłowy JSON: {reason}") from error
                raise
            data = parse_json_object(content)
            if isinstance(data, dict):
                error_text = validate(data) if validate is not None else None
                if not error_text:
                    return data
                invalid_content = content
                reason = error_text
                last_data = data
                continue
            invalid_content = content
            reason = ""
            last_data = None
        if last_data is not None and reason:
            raise JsonValidationError(f"{self.label} zwrócił nieprawidłowy JSON: {reason}", last_data)
        if invalid_content.strip() and "{" not in invalid_content:
            raise RuntimeError(f"{self.label} nie zwrócił obiektu JSON.")
        raise RuntimeError(f"{self.label} zwrócił nieprawidłowy JSON.")

    def _request_validated(self, payload: dict, validate) -> dict:
        previous = self._task_validator
        self._task_validator = validate
        try:
            data = self._request(payload)
        finally:
            self._task_validator = previous
        error_text = validate(data)
        if error_text:
            raise RuntimeError(f"{self.label} zwrócił nieprawidłowy JSON: {error_text}")
        return data

    @staticmethod
    def _as_int(value) -> int | None:
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            stripped = value.strip()
            digits = stripped.lstrip("+-")
            if digits and digits.isdecimal():
                try:
                    return int(stripped)
                except ValueError:
                    return None
        return None

    @classmethod
    def _clean_order(cls, value, count: int | None = None) -> list[int] | None:
        if not isinstance(value, list):
            return None
        cleaned: list[int] = []
        for item in value:
            number = cls._as_int(item)
            if number is None:
                return None
            cleaned.append(number)
        if count is not None and sorted(cleaned) != list(range(count)):
            return None
        return cleaned

    @staticmethod
    def _clean_metadata(data: dict) -> dict[str, str]:
        fields = ("title", "author", "publisher", "year", "identifier", "language")
        cleaned: dict[str, str] = {}
        for key in fields:
            if key not in data:
                continue
            value = data[key]
            if isinstance(value, str):
                cleaned[key] = value
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                if isinstance(value, float) and value.is_integer():
                    cleaned[key] = str(int(value))
                else:
                    cleaned[key] = str(value)
        return cleaned

    def order_page(self, page: int, blocks: list, size: tuple[int, int]) -> list[int] | None:
        self.last_error = None
        items = [
            {"id": index, "bbox": [round(value, 1) for value in bbox(block)], "text": block_text(block)[:600]}
            for index, block in enumerate(blocks)
        ]
        prompt = build_reorder_prompt(items, page=page, size=size, language="")

        def validate(data: dict) -> str | None:
            if self._clean_order(data.get("order"), len(blocks)) is None:
                return f"order must list every block id from 0 to {len(blocks) - 1} exactly once"
            return None

        try:
            data = self._request_validated(
                {
                    "model": self.model,
                    "messages": [{"role": "user", "content": prompt}],
                    **self._generation(1024),
                    "chat_template_kwargs": {"enable_thinking": self.thinking},
                    "response_format": _schema_format("reorder"),
                },
                validate,
            )
        except RuntimeError as error:
            self.last_error = str(error)
            return None
        return self._clean_order(data.get("order"), len(blocks))

    def metadata(self, text: str) -> dict[str, str] | None:
        """Ask the editor for bibliographic fields printed in the text."""

        self.last_error = None
        prompt = build_metadata_prompt(text)

        def validate(data: dict) -> str | None:
            if not self._clean_metadata(data):
                return "metadata must contain at least one of title/author/publisher/year/identifier/language"
            return None

        try:
            data = self._request_validated(
                {
                    "model": self.model,
                    "messages": [{"role": "user", "content": prompt}],
                    **self._generation(256),
                    "chat_template_kwargs": {"enable_thinking": self.thinking},
                    "response_format": _schema_format("metadata"),
                },
                validate,
            )
        except RuntimeError as error:
            self.last_error = str(error)
            return None
        return self._clean_metadata(data)

    def headings(self, blocks: list[dict]) -> dict[int, int] | None:
        """Ask the editor which blocks are headings and at which level."""

        self.last_error = None
        result: dict[int, int] = {}
        previous_level = 0
        for offset in range(0, len(blocks), 24):
            batch = blocks[offset : offset + 24]
            prompt = build_heading_prompt(batch, previous_level=previous_level, language="")

            def validate(data: dict) -> str | None:
                if not isinstance(data.get("headings"), list):
                    return "headings must be a list of {id, level} objects"
                return None

            try:
                data = self._request_validated(
                    {
                        "model": self.model,
                        "messages": [{"role": "user", "content": prompt}],
                        **self._generation(512),
                        "chat_template_kwargs": {"enable_thinking": self.thinking},
                        "response_format": _schema_format("heading"),
                    },
                    validate,
                )
            except RuntimeError as error:
                self.last_error = str(error)
                return None
            items = data.get("headings")
            if not isinstance(items, list):
                self.last_error = f"{self.label} zwrócił nieprawidłowy JSON: headings must be a list"
                return None
            batch_ids = {item["id"] for item in batch}
            for item in items:
                if not isinstance(item, dict):
                    continue
                identifier = self._as_int(item.get("id"))
                level = self._as_int(item.get("level"))
                if identifier in batch_ids and level is not None and 1 <= level <= 6:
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

            def validate(data: dict) -> str | None:
                if not isinstance(data.get("actions"), list):
                    return "actions must be a list of {id, action} objects"
                return None

            try:
                data = self._request_validated(
                    {
                        "model": self.model,
                        "messages": [{"role": "user", "content": prompt}],
                        **self._generation(512),
                        "chat_template_kwargs": {"enable_thinking": self.thinking},
                        "response_format": _schema_format("image_break"),
                    },
                    validate,
                )
            except RuntimeError as error:
                self.last_error = str(error)
                break
            actions = data.get("actions")
            if not isinstance(actions, list):
                self.last_error = f"{self.label} zwrócił nieprawidłowy JSON: actions must be a list"
                continue
            for action in actions:
                if not isinstance(action, dict):
                    continue
                candidate_id = self._as_int(action.get("id"))
                value = action.get("action")
                if candidate_id in batch_ids and value in {"merge", "split", "keep"}:
                    result[candidate_id] = value
        return result

    @classmethod
    def _valid_levels(cls, levels, count: int) -> list[int] | None:
        if not isinstance(levels, list) or len(levels) != count:
            return None
        cleaned = []
        previous = 0
        for value in levels:
            number = cls._as_int(value)
            if number is None:
                return None
            if number < 1 or number > previous + 1:
                return None
            cleaned.append(number)
            previous = number
        return cleaned

    def list_levels(self, groups: list[dict]) -> dict[int, list[int]]:
        self.last_error = None
        result: dict[int, list[int]] = {}
        for offset in range(0, len(groups), 8):
            batch = groups[offset : offset + 8]
            batch_by_id = {group["id"]: group for group in batch}
            batch_ids = set(batch_by_id)
            items = [
                {
                    "id": group["id"],
                    "items": [str(text)[:180] for text in group["items"][:30]],
                }
                for group in batch
            ]
            prompt = build_list_prompt(items, language="")

            def validate(data: dict, batch_by_id=batch_by_id, batch_ids=batch_ids) -> str | None:
                entries = data.get("groups")
                if not isinstance(entries, list):
                    return "grupy muszą być listą obiektów"
                seen: set[int] = set()
                for entry in entries:
                    if not isinstance(entry, dict):
                        return "każda grupa musi być obiektem"
                    group_id = self._as_int(entry.get("id"))
                    if group_id is None or group_id not in batch_ids:
                        return "id grupy spoza wejściowej partii"
                    if group_id in seen:
                        return "zduplikowane id grupy"
                    seen.add(group_id)
                    group = batch_by_id[group_id]
                    if self._valid_levels(entry.get("levels"), len(group["items"])) is None:
                        return "nieprawidłowe poziomy listy"
                if seen != batch_ids:
                    return "brakująca grupa na liście poziomów"
                return None

            token_budget = min(1024, 32 + 8 * sum(len(item["items"]) for item in items))
            try:
                data = self._request_validated(
                    {
                        "model": self.model,
                        "messages": [{"role": "user", "content": prompt}],
                        **self._generation(token_budget),
                        "chat_template_kwargs": {"enable_thinking": self.thinking},
                        "response_format": _schema_format("list"),
                    },
                    validate,
                )
            except JsonValidationError as error:
                self.last_error = str(error)
                data = error.data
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
                group_id = self._as_int(entry.get("id"))
                if group_id is None or group_id not in batch_ids:
                    continue
                group = batch_by_id[group_id]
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

            def validate(data: dict) -> str | None:
                if not isinstance(data.get("reject"), list) and not isinstance(data.get("merge"), list):
                    return "merge reply must contain a reject list"
                return None

            try:
                data = self._request_validated(
                    {
                        "model": self.model,
                        "messages": [{"role": "user", "content": prompt}],
                        **self._generation(512),
                        "chat_template_kwargs": {"enable_thinking": self.thinking},
                        "response_format": _schema_format("merge"),
                    },
                    validate,
                )
            except RuntimeError as error:
                self.last_error = str(error)
                return set()
            rejected = data.get("reject")
            if isinstance(rejected, list):
                rejected_ids = set()
                for item in rejected:
                    number = self._as_int(item)
                    if number is not None and 0 <= number < len(batch):
                        rejected_ids.add(number)
                selected.update(offset + index for index in range(len(batch)) if index not in rejected_ids)
                continue
            merged = data.get("merge", [])
            if not isinstance(merged, list):
                self.last_error = f"{self.label} zwrócił nieprawidłowy JSON: merge reply must contain a reject list"
                return set()
            for item in merged:
                number = self._as_int(item)
                if number is not None and 0 <= number < len(batch):
                    selected.add(offset + number)
        return selected

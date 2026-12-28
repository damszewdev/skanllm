"""Robust extraction/repair of JSON objects emitted by small local models.

Local editor models (LFM3, Nanbeige) occasionally return JSON with markdown
fences, thinking blocks, trailing prose, Python literals, trailing commas or
unescaped quotes/newlines inside strings.  The regular JSON decoder rejects the
whole reply in those cases even when the useful object is recoverable.
"""

from __future__ import annotations

import ast
import json
import re

_THINKING = re.compile(r"<(think|thinking)>.*?</\1>", re.IGNORECASE | re.DOTALL)
_OPEN_THINKING = re.compile(r"^.*?</(?:think|thinking)>", re.IGNORECASE | re.DOTALL)
_SPECIAL_TOKEN = re.compile(r"<\|[^|>]{1,80}\|>")
_FENCED = re.compile(r"```(?:json)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)


def clean_model_output(text: str) -> str:
    value = str(text or "")
    value = _THINKING.sub("", value)
    value = _OPEN_THINKING.sub("", value)
    blocks = [block for block in _FENCED.findall(value) if "{" in block]
    if blocks:
        value = blocks[0]
    else:
        value = value.replace("```json", "").replace("```", "")
    value = _SPECIAL_TOKEN.sub("", value)
    return value.strip()


def _balanced_object_from(text: str, start: int) -> str | None:
    if start < 0 or start >= len(text) or text[start] != "{":
        return None
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return None


def _looks_like_object_start(text: str, start: int) -> bool:
    probe = start + 1
    while probe < len(text) and text[probe] in " \t\r\n":
        probe += 1
    return probe >= len(text) or text[probe] in '"\'}“'


def _candidate_objects(text: str) -> list[str]:
    candidates: list[str] = []
    seen: set[str] = set()
    index = 0
    unterminated = None
    while len(candidates) < 32:
        start = text.find("{", index)
        if start < 0:
            break
        balanced = _balanced_object_from(text, start)
        if balanced is None and _looks_like_object_start(text, start):
            # An unterminated root object (usually max_tokens truncation): every
            # later brace belongs to it, so do not mistake a nested fragment for
            # the model's response object.
            unterminated = start
            break
        if balanced and balanced not in seen:
            seen.add(balanced)
            candidates.append(balanced)
        index = start + 1
    if unterminated is not None:
        suffix = text[unterminated:].rstrip()
        if suffix not in seen:
            seen.add(suffix)
            candidates.append(suffix)
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        raw = text[start : end + 1]
        if raw not in seen:
            candidates.append(raw)
    return candidates


def _looks_like_value_start(text: str, index: int) -> bool:
    if index >= len(text):
        return False
    char = text[index]
    if char in '"\'[{“':
        return True
    if char in "-0123456789":
        return True
    if char == "]":
        return True
    for literal in ("true", "false", "null"):
        if text.startswith(literal, index):
            end = index + len(literal)
            if end >= len(text) or not (text[end].isalnum() or text[end] == "_"):
                return True
    return False


def _quote_closes_string(text: str, index: int, role: str, stack: list[list[str]]) -> bool:
    length = len(text)
    probe = index + 1
    while probe < length and text[probe] in " \t\r\n":
        probe += 1
    following = text[probe] if probe < length else ""
    if not following:
        return True
    if role == "key":
        return following == ":"
    if following in "}]":
        return True
    if following == ",":
        after = probe + 1
        while after < length and text[after] in " \t\r\n":
            after += 1
        next_char = text[after] if after < length else ""
        if not next_char:
            return True
        kind = stack[-1][0] if stack else ""
        if kind == "object":
            return next_char in '"}]“'
        if kind == "array":
            return _looks_like_value_start(text, after)
        return True
    if following == ":":
        return False
    return False


def _lexical_repair(text: str) -> str:
    out: list[str] = []
    stack: list[list[str]] = []
    index = 0
    length = len(text)
    in_string = False
    escaped = False
    string_role = "value"
    while index < length:
        char = text[index]
        if in_string:
            if escaped:
                out.append(char)
                escaped = False
                index += 1
                continue
            if char == "\\":
                out.append(char)
                escaped = True
                index += 1
                continue
            if char == "\n":
                out.append("\\n")
                index += 1
                continue
            if char == "\r":
                out.append("\\r")
                index += 1
                continue
            if char == "\t":
                out.append("\\t")
                index += 1
                continue
            if char == '"':
                if _quote_closes_string(text, index, string_role, stack):
                    in_string = False
                    out.append(char)
                    if stack:
                        stack[-1][1] = "colon" if string_role == "key" else "comma"
                else:
                    out.append('\\"')
                index += 1
                continue
            out.append(char)
            index += 1
            continue
        if char == '"' or char in "“”":
            string_role = "key" if stack and stack[-1][0] == "object" and stack[-1][1] == "key" else "value"
            in_string = True
            out.append('"')
            index += 1
            continue
        if char == "{":
            out.append(char)
            stack.append(["object", "key"])
            index += 1
            continue
        if char == "[":
            out.append(char)
            stack.append(["array", "value"])
            index += 1
            continue
        if char == "}" or char == "]":
            out.append(char)
            if stack:
                stack.pop()
            if stack:
                stack[-1][1] = "comma"
            index += 1
            continue
        if char == ":":
            out.append(char)
            if stack and stack[-1][0] == "object":
                stack[-1][1] = "value"
            index += 1
            continue
        if char == "/" and index + 1 < length and text[index + 1] == "/":
            line_end = text.find("\n", index + 2)
            if line_end < 0:
                break
            index = line_end
            continue
        if char == "/" and index + 1 < length and text[index + 1] == "*":
            block_end = text.find("*/", index + 2)
            if block_end < 0:
                break
            index = block_end + 2
            continue
        if char == ",":
            probe = index + 1
            while probe < length and text[probe] in " \t\r\n":
                probe += 1
            if probe < length and text[probe] in "}]":
                index += 1
                continue
            out.append(char)
            if stack:
                stack[-1][1] = "key" if stack[-1][0] == "object" else "value"
            index += 1
            continue
        if char.isalpha():
            replaced = False
            for word, replacement in (("True", "true"), ("False", "false"), ("None", "null")):
                end = index + len(word)
                if text.startswith(word, index) and (
                    end >= length or not (text[end].isalnum() or text[end] == "_")
                ):
                    out.append(replacement)
                    index = end
                    replaced = True
                    break
            if replaced:
                continue
        out.append(char)
        index += 1
    return "".join(out)


def _missing_closers(text: str) -> str | None:
    """Return missing closing braces for output that omitted object wrappers.

    Repairs output truncated after its last complete value when only a single
    root ``}`` is missing, or when several unclosed object wrappers remain and
    the reply ended with a closing ``}`` (small models often forget ``}``
    before a later member).  Mid-string truncation, dangling commas/colons and
    unclosed arrays return ``None`` so callers can retry instead of accepting
    partial list data.
    """

    stripped = text.rstrip()
    if not stripped or stripped[-1] not in '}]"':
        return None
    stack: list[str] = []
    in_string = False
    escaped = False
    index = 0
    length = len(stripped)
    while index < length:
        char = stripped[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            stack.append("}")
        elif char == "[":
            stack.append("]")
        elif char in "}]":
            if not stack or stack[-1] != char:
                return None
            stack.pop()
        elif char == "/" and index + 1 < length and stripped[index + 1] == "/":
            line_end = stripped.find("\n", index + 2)
            if line_end < 0:
                return None
            index = line_end
            continue
        elif char == "/" and index + 1 < length and stripped[index + 1] == "*":
            block_end = stripped.find("*/", index + 2)
            if block_end < 0:
                return None
            index = block_end + 2
            continue
        index += 1
    if in_string or escaped or not stack or any(frame != "}" for frame in stack):
        return None
    if len(stack) == 1:
        return "}"
    if not stripped.endswith("}"):
        return None
    return "}" * len(stack)


def _parse_candidate(candidate: str, *, allow_truncated: bool = False) -> dict | None:
    variants = [candidate]
    repaired = _lexical_repair(candidate)
    if repaired != candidate:
        variants.append(repaired)
    for variant in variants:
        for strict in (False, True):
            try:
                data = json.loads(variant, strict=strict)
            except (json.JSONDecodeError, TypeError, ValueError):
                continue
            if isinstance(data, dict):
                return data
    if allow_truncated:
        for variant in variants:
            closers = _missing_closers(variant)
            if closers is None:
                continue
            completed = variant + closers
            for strict in (False, True):
                try:
                    data = json.loads(completed, strict=strict)
                except (json.JSONDecodeError, TypeError, ValueError):
                    continue
                if isinstance(data, dict):
                    return data
    for variant in variants:
        try:
            data = ast.literal_eval(variant)
        except (ValueError, SyntaxError, TypeError, MemoryError):
            continue
        if isinstance(data, dict):
            return {str(key): value for key, value in data.items()}
    return None


_ENVELOPE_KEYS = {"result", "json", "output", "response", "data"}


def _unwrap_envelope(data: dict) -> dict:
    current = data
    for _ in range(3):
        if not isinstance(current, dict) or len(current) != 1:
            break
        key, value = next(iter(current.items()))
        if str(key).lower() in _ENVELOPE_KEYS and isinstance(value, dict):
            current = value
            continue
        break
    return current


def parse_json_object(text: str | None) -> dict | None:
    """Return the first recoverable JSON object in a model reply, or ``None``."""

    cleaned = clean_model_output(text or "")
    if "{" not in cleaned:
        return None
    decoder = json.JSONDecoder()
    start = cleaned.find("{")
    try:
        data, _ = decoder.raw_decode(cleaned, start)
    except json.JSONDecodeError:
        data = None
    if isinstance(data, dict):
        return _unwrap_envelope(data)
    trimmed = cleaned.rstrip()
    for candidate in _candidate_objects(cleaned):
        allow_truncated = trimmed.endswith(candidate.rstrip())
        parsed = _parse_candidate(candidate, allow_truncated=allow_truncated)
        if parsed is not None:
            return _unwrap_envelope(parsed)
    return None

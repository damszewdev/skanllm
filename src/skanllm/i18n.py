from __future__ import annotations

import json
import locale
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

LOCALES_DIR = Path(__file__).with_name("locales")
FALLBACK_LANGUAGE = "en"


@dataclass(frozen=True)
class Language:
    code: str
    name: str


def _catalog_path(code: str) -> Path:
    return LOCALES_DIR / f"{code}.json"


@lru_cache(maxsize=None)
def load_catalog(code: str) -> dict[str, str]:
    path = _catalog_path(code)
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {key: str(value) for key, value in data.items() if not key.startswith("_")}


@lru_cache(maxsize=None)
def available_languages() -> tuple[Language, ...]:
    languages = []
    for path in sorted(LOCALES_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        name = str(data.get("_name") or path.stem.upper())
        languages.append(Language(path.stem, name))
    return tuple(languages)


def _language_candidates() -> list[str]:
    values = [
        os.environ.get("LANGUAGE", ""),
        os.environ.get("LC_ALL", ""),
        os.environ.get("LC_MESSAGES", ""),
        os.environ.get("LANG", ""),
    ]
    if not any(values):
        try:
            values.append(locale.getlocale()[0] or "")
        except (ValueError, TypeError):
            pass
    candidates = []
    for value in values:
        for item in value.split(":"):
            code = re.split(r"[_.@-]", item.strip())[0].lower()
            if code and code not in {"c", "posix"} and code not in candidates:
                candidates.append(code)
    return candidates


def system_language() -> str:
    available = {language.code for language in available_languages()}
    for code in _language_candidates():
        if code in available:
            return code
    return FALLBACK_LANGUAGE if FALLBACK_LANGUAGE in available or not available else available_languages()[0].code


def resolve_language(preference: str | None) -> str:
    if preference and preference != "system" and _catalog_path(preference).is_file():
        return preference
    return system_language()


class Translator:
    def __init__(self, preference: str | None = "system"):
        self.preference = preference or "system"
        self.language = resolve_language(self.preference)
        self.catalog = load_catalog(FALLBACK_LANGUAGE) | load_catalog(self.language)

    def __call__(self, key: str, **values) -> str:
        text = self.catalog.get(key, key)
        try:
            return text.format(**values)
        except (KeyError, ValueError):
            return text

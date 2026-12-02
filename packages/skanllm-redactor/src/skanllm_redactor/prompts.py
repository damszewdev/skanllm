"""Budowniczowie promptów redaktora AI.

Każda funkcja zwraca gotowy prompt tekstowy: reguły systemowe, reguły zadania,
schemat JSON, język dokumentu i dane wejściowe. Funkcje nie wołają modelu i nie
zależą od reszty skanLLM, więc można je testować bez serwera.
"""

from __future__ import annotations

import json

from .rules import DOCUMENT_LANGUAGE_NOTE, schema_block, system_prompt


def _prompt(task: str, language: str, payload: dict) -> str:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    blocks = [system_prompt(task)]
    if language:
        blocks.append(DOCUMENT_LANGUAGE_NOTE.format(language=language))
    blocks.extend(("Schema: " + schema_block(task) if False else schema_block(task), "Input (JSON):", data))
    return "\n".join(blocks)


def build_reorder_prompt(
    blocks: list[dict],
    *,
    page: int | None = None,
    size: tuple[int, int] | list[int] | None = None,
    language: str = "pl",
) -> str:
    """Prompt walidacji kolejności bloków na jednej stronie.

    ``blocks`` to pozycje ``{"id": int, "bbox": [x0, y0, x1, y1], "text": str}``.
    Model zwraca ``{"order": [ids]}``.
    """
    return _prompt(
        "reorder",
        language,
        {"page": page, "size": list(size) if size is not None else None, "blocks": blocks},
    )


def build_merge_prompt(pairs: list[dict], *, language: str = "pl") -> str:
    """Prompt decyzji, czy dwa fragmenty tworzą jedno zdanie lub akapit.

    ``pairs`` to pozycje ``{"id": int, "left": str, "right": str}``.
    Model zwraca ``{"reject": [ids]}`` dla par, których nie wolno scalać.
    """
    return _prompt("merge", language, {"pairs": pairs})


def build_image_break_prompt(items: list[dict], *, language: str = "pl") -> str:
    """Prompt naprawy tekstu rozdzielonego obrazem.

    ``items`` to pozycje ``{"id": int, "before": str, "after": str}``.
    Model zwraca ``{"actions": [{"id": int, "action": "merge" | "split" | "keep"}]}``.
    """
    return _prompt("image_break", language, {"items": items})


def build_list_prompt(groups: list[dict], *, language: str = "pl") -> str:
    """Prompt przypisania poziomów zagnieżdżenia pozycjom listy.

    ``groups`` to pozycje ``{"id": int, "items": [str, ...]}``.
    Model zwraca ``{"groups": [{"id": int, "levels": [int, ...]}]}``.
    """
    return _prompt("list", language, {"groups": groups})


def build_dialogue_prompt(groups: list[dict], *, language: str = "pl") -> str:
    """Prompt rozstrzygnięcia, czy blok listy jest dialogiem.

    ``groups`` to pozycje ``{"id": int, "items": [str, ...]}``.
    Model zwraca ``{"groups": [{"id": int, "dialogue": bool}]}``.
    """
    return _prompt("dialogue", language, {"groups": groups})


def build_metadata_prompt(text: str, *, language: str = "") -> str:
    """Prompt odczytu metadanych z pierwszych stron dokumentu.

    ``text`` to tekst strony tytułowej i początku dokumentu. Model zwraca
    ``{"title": str, "author": str, "publisher": str, "year": str,
    "identifier": str, "language": str}``, puste gdy pole nie występuje.
    """

    return _prompt("metadata", language, {"text": text})


def build_heading_prompt(
    blocks: list[dict],
    *,
    previous_level: int = 0,
    language: str = "pl",
) -> str:
    """Prompt rozstrzygnięcia, które bloki są nagłówkami, i nadania im poziomu.

    ``blocks`` to pozycje ``{"id": int, "text": str}``. ``previous_level`` to
    poziom ostatniego zaakceptowanego nagłówka w dokumencie (0 na starcie).
    Model zwraca ``{"headings": [{"id": int, "level": int}]}``.
    """
    return _prompt(
        "heading",
        language,
        {"previous_level": previous_level, "blocks": blocks},
    )

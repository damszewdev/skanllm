"""Odczyt spisu treści (zakładek) osadzonego w pliku PDF.

Moduł jest niezależny od reszty pipeline'u: korzysta wyłącznie z ``pypdf``
i nie uruchamia OCR ani nie czyta tekstu stron.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pypdf import PdfReader

if TYPE_CHECKING:
    from .export import TocEntry


@dataclass(frozen=True)
class PdfTocEntry:
    level: int
    title: str
    page: int | None = None


def _clean_title(value: Any) -> str:
    return " ".join(str(value or "").split())


def _page_number(reader: PdfReader, item: Any) -> int | None:
    try:
        number = reader.get_destination_page_number(item)
    except Exception:
        return None
    if number is None:
        return None
    return int(number) + 1


_FILE_ID = re.compile(
    r"^(?:\d{2,}[_-]\d{3,}(?:\.\w+)?|\d{2,}[_-]\d+[_-]\d+(?:\.\w+)?|\d{2,}\.(?:jpe?g|png|tiff?|bmp|pdf|djvu?))$",
    re.IGNORECASE,
)


def looks_like_file_id(title: str) -> bool:
    """Outline entries named after scan files carry no information for readers."""

    return bool(_FILE_ID.match(str(title or "").strip()))


def _walk(items: list[Any], reader: PdfReader, level: int, out: list[PdfTocEntry]) -> None:
    for item in items:
        if isinstance(item, list):
            _walk(item, reader, level + 1, out)
            continue
        title = _clean_title(getattr(item, "title", ""))
        if not title or looks_like_file_id(title):
            continue
        out.append(PdfTocEntry(level=level, title=title, page=_page_number(reader, item)))


def extract_pdf_toc(path: str | Path) -> list[PdfTocEntry]:
    """Zwraca wpisy zakładek PDF w kolejności z dokumentu (strony 1-based)."""

    source = Path(path)
    try:
        with source.open("rb") as handle:
            if handle.read(5) != b"%PDF-":
                return []
    except OSError:
        return []
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    reader = PdfReader(str(source))
    outline = reader.outline
    if outline is None:
        return []
    entries: list[PdfTocEntry] = []
    _walk(outline if isinstance(outline, list) else [outline], reader, 1, entries)
    return entries


def toc_to_json(entries: list[PdfTocEntry]) -> str:
    return json.dumps([asdict(entry) for entry in entries], ensure_ascii=False, separators=(",", ":"))


def toc_from_json(value: str | bytes | None) -> list[PdfTocEntry]:
    if not value:
        return []
    if isinstance(value, bytes):
        try:
            value = value.decode("utf-8")
        except UnicodeDecodeError:
            return []
    try:
        data = json.loads(value)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []

    entries: list[PdfTocEntry] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        title = _clean_title(item.get("title"))
        if not title or looks_like_file_id(title):
            continue
        try:
            level = max(1, int(item.get("level", 1)))
        except (TypeError, ValueError):
            level = 1
        page = item.get("page")
        if isinstance(page, bool) or not isinstance(page, int):
            page = None
        entries.append(PdfTocEntry(level=level, title=title, page=page))
    return entries


def assign_anchors(entries: list[PdfTocEntry], prefix: str = "pdf-") -> list["TocEntry"]:
    """Zamienia wpisy PDF na wpisy eksportu, nadając kolejne anchory."""

    from .export import TocEntry

    return [
        TocEntry(level=entry.level, text=entry.title, anchor=f"{prefix}{index}", page=entry.page)
        for index, entry in enumerate(entries)
    ]

"""Fill empty document metadata from the OCR text.

Only fields the pipeline already treats as metadata are filled, and only when
empty: a user value always wins. Heuristics are generic (explicit labels,
copyright lines, ISBN/DOI, stop-word language detection); nothing depends on a
particular book or corpus.
"""

from __future__ import annotations

import re
from dataclasses import replace

from bs4 import BeautifulSoup

from .export import DocumentMetadata, ExportDocument

_HEADING_LABELS = {"sectionheader", "title", "heading", "section"}
_AUTHOR = re.compile(
    r"(?im)^\s*(?:autor(?:zy|ka|owie)?|author(?:s)?|by|przez)\s*[:\-–]\s*(\S.{2,80})$"
)
_PUBLISHER = re.compile(
    r"(?im)^\s*(?:wydawnictwo|publisher|wyd\.?|published by)\s*[:\-–]?\s*(\S.{1,80})$"
)
_YEAR_NEAR = re.compile(
    r"(?i)(?:©|copyright|wydanie|published|printed)\D{0,12}((?:19|20)\d{2})"
)
_YEAR = re.compile(r"\b((?:19|20)\d{2})\b")
_ISBN = re.compile(r"(?i)\bISBN(?:-1[03])?\s*[:\-]?\s*((?:97[89][\d\s\-]{10,17})|[\d\s\-]{9,17}[\dXx])")
_DOI = re.compile(r"(?i)\b(10\.\d{4,9}/[^\s<>\"']+)")
_LANGUAGE_WORDS = {
    "pl": {"i", "w", "z", "na", "się", "jest", "nie", "do", "że", "oraz", "dla"},
    "en": {"the", "and", "of", "to", "in", "is", "that", "for", "with", "this"},
    "de": {"der", "die", "und", "ist", "nicht", "mit", "für", "von", "den", "ein"},
    "fr": {"le", "la", "les", "et", "est", "pour", "dans", "une", "des", "pas"},
    "es": {"el", "la", "los", "y", "es", "para", "con", "una", "del", "que"},
}


def _document_text(document: ExportDocument, limit: int = 8000) -> str:
    if document.markdown_pages:
        text = "\n".join(document.markdown_pages)
    else:
        parts: list[str] = []
        for _, blocks in getattr(document, "pages", []):
            for block in sorted(blocks, key=lambda item: getattr(item, "reading_order", 0)):
                parts.append(BeautifulSoup(str(getattr(block, "html", "") or ""), "html.parser").get_text("\n"))
        text = "\n".join(parts)
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", text)
    return text[:limit]


def _first_heading(document: ExportDocument) -> str:
    for _, blocks in getattr(document, "pages", []):
        for block in sorted(blocks, key=lambda item: getattr(item, "reading_order", 0)):
            if str(getattr(block, "label", "")).lower() in _HEADING_LABELS:
                text = BeautifulSoup(str(getattr(block, "html", "") or ""), "html.parser").get_text(" ", strip=True)
                if 2 <= len(text) <= 140:
                    return text
    if document.markdown_pages:
        match = re.search(r"(?m)^\s{0,3}#{1,3}\s+(.+)$", "\n".join(document.markdown_pages))
        if match:
            return match.group(1).strip()[:140]
    return ""


def _detect_language(text: str) -> str:
    words = re.findall(r"[a-ząćęłńóśźżäöüßàâçéèêëîïôùû]+", text.casefold())
    if not words:
        return ""
    sample = words[:4000]
    scores = {
        code: sum(1 for word in sample if word in vocabulary)
        for code, vocabulary in _LANGUAGE_WORDS.items()
    }
    best = max(scores, key=scores.get)
    return best if scores[best] >= 8 else ""


def fill_metadata(document: ExportDocument, *, text_limit: int = 8000) -> ExportDocument:
    """Return the document with empty metadata fields filled from its text."""

    metadata = getattr(document, "metadata", None)
    if metadata is None:
        return document
    text = _document_text(document, limit=text_limit)
    values = {
        "title": metadata.title.strip(),
        "author": metadata.author.strip(),
        "publisher": metadata.publisher.strip(),
        "year": metadata.year.strip(),
        "identifier": metadata.identifier.strip(),
        "language": metadata.language.strip(),
    }
    if not values["title"]:
        values["title"] = _first_heading(document) or document.name.rsplit(".", 1)[0]
    for key, pattern in (("author", _AUTHOR), ("publisher", _PUBLISHER)):
        if values[key]:
            continue
        match = pattern.search(text)
        if match:
            values[key] = match.group(1).strip(" .,-–")
    if not values["year"]:
        match = _YEAR_NEAR.search(text) or _YEAR.search(text)
        if match:
            values["year"] = match.group(1)
    if not values["identifier"]:
        match = _ISBN.search(text) or _DOI.search(text)
        if match:
            values["identifier"] = re.sub(r"\s+", "", match.group(1))
    if not values["language"]:
        values["language"] = _detect_language(text)
    updated = replace(metadata, **values)
    if updated == metadata:
        return document
    return replace(document, metadata=updated)

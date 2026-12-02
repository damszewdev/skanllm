"""Deterministic editor rules for DocLang documents.

DocLang is an XML vocabulary (namespace ``https://www.doclang.ai/ns/v0``).  This
module derives a table of contents from the ``<heading>`` elements of a document
and normalises a document so that it validates against the bundled XSD and
Schematron rules (``doclang.validate``).

The rules are intentionally generic: they know about numbering conventions
(Roman, Arabic, ``Część I.``, ``Księga pierwsza``, ``1.1.``) but never about a
specific book, its title or its running heads.
"""

from __future__ import annotations

import os
import re
import tempfile
import xml.etree.ElementTree as ET
from typing import Any

from doclang import ValidationError, validate

__all__ = [
    "DOCLANG_NS",
    "derive_toc",
    "normalize_doclang",
    "toc_guidelines",
    "validate_xml",
]

DOCLANG_NS = "https://www.doclang.ai/ns/v0"

# Element names that carry running page furniture and must never feed the TOC.
_FURNITURE = {"page_header", "page_footer"}

# Property elements that make up an element head (must precede content).
_HEAD_PROPERTY = {
    "label",
    "thread",
    "xref",
    "href",
    "layer",
    "location",
    "caption",
    "description",
    "summary",
    "custom",
}

_PAGE_NUMBER = re.compile(
    r"^(?:strona\s*|page\s*)[-–—]?\s*\d+[-–—]?\s*$|^[-–—]\s*\d+\s*[-–—]$",
    re.IGNORECASE,
)

# Numbering patterns.  Each captures an optional numeric/ordinal prefix and the
# remaining title text (which may be empty for a bare number heading).
_PART_CZESC = re.compile(r"(?i)^\s*cz[ęe][śs][ćc]\s+([IVXLCDM]+)\.?\s*(.*)$")
_PART_KSIEGA = re.compile(r"(?i)^\s*ksi[ęe]ga\s+([a-ząćęłńóśźż]+)\b\s*(.*)$")
_ARABIC = re.compile(r"^\s*(\d{1,3}(?:\.\d{1,3})*)\.?\s+(.*)$")
_ARABIC_ONLY = re.compile(r"^\s*(\d{1,3}(?:\.\d{1,3})*)\.?$")
_ROMAN = re.compile(r"^\s*([IVXLCDM]{1,7})\.?\s+(.*)$")
_ROMAN_ONLY = re.compile(r"^\s*([IVXLCDM]{1,7})\.?\s*$")

_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}

# A short title that may follow a bare number heading and be merged into it.
_SENTENCE_END = re.compile(r"[.!?:;…][\"'”’)\]]*$")
_DIALOGUE_VERB = re.compile(
    r"(?i)(?<!\w)(?:powiedzia|mówi|rzek|zapyta|odpowiedzia|mrukn|szepn|krzykn|"
    r"zawoła|woła|odpar|doda|pomyśla|wyszept|stwierdzi|zauważy|wyjaśni|"
    r"ciągną|kontynuowa|przerwa|westchn|parskn|warkn|pisn|odrzek|rzuci|bąkn|"
    r"mamrota|rozkaza|przyzna|zgodzi|zaprotestowa|skwitowa|wycedzi|wrzasn|"
    r"wysycza|chrypia|powtórzy|mrucz)\w*\b"
)


def _local(tag: Any) -> str:
    """Return the local name of an ElementTree tag (namespace stripped)."""

    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _q(name: str) -> str:
    return f"{{{DOCLANG_NS}}}{name}"


def _text_of(elem: ET.Element) -> str:
    return re.sub(r"\s+", " ", "".join(elem.itertext())).strip()


def _normalized(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def _roman_value(value: str) -> int | None:
    digits = value.upper()
    if not digits or any(letter not in _ROMAN_VALUES for letter in digits):
        return None
    total = 0
    previous = 0
    for letter in reversed(digits):
        number = _ROMAN_VALUES[letter]
        if number < previous:
            total -= number
        else:
            total += number
            previous = number
    return total if 0 < total < 4000 else None


def _is_page_number(text: str) -> bool:
    return bool(_PAGE_NUMBER.match(text.strip()))


def _split_number(text: str) -> tuple[str, str] | None:
    """Split ``text`` into a numeric/ordinal prefix and the remaining title.

    Returns ``(prefix, rest)`` where ``prefix`` already carries its trailing
    punctuation (e.g. ``"1."``, ``"IV."``, ``"Część I."``, ``"Księga pierwsza"``)
    and ``rest`` is the leftover title (possibly empty).  Returns ``None`` when
    the text does not start with a recognised numbering pattern.
    """

    match = _PART_CZESC.match(text)
    if match:
        return f"Część {match.group(1).upper()}.", match.group(2).strip()
    match = _PART_KSIEGA.match(text)
    if match:
        return f"Księga {match.group(1)}", match.group(2).strip()
    match = _ARABIC.match(text)
    if match:
        return f"{match.group(1)}.", match.group(2).strip()
    match = _ARABIC_ONLY.match(text)
    if match:
        return f"{match.group(1)}.", ""
    match = _ROMAN.match(text)
    if match and _roman_value(match.group(1)) is not None:
        return f"{match.group(1).upper()}.", match.group(2).strip()
    match = _ROMAN_ONLY.match(text)
    if match and _roman_value(match.group(1)) is not None:
        return f"{match.group(1).upper()}.", ""
    return None


def _is_short_title(text: str) -> bool:
    """Heuristic: a short, plausible title line that can follow a bare number."""

    cleaned = text.strip()
    if not cleaned or _is_page_number(cleaned):
        return False
    if _split_number(cleaned) is not None:
        return False
    if len(cleaned) > 90 or len(cleaned.split()) > 9:
        return False
    if _SENTENCE_END.search(cleaned):
        return False
    if cleaned[:1].islower():
        return False
    if _DIALOGUE_VERB.search(cleaned):
        return False
    return True


def _heading_level(elem: ET.Element) -> int:
    raw = elem.get("level", "1")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 1
    return value if value >= 1 else 1


_INDEX = re.compile(r"(?i)^\s*(?:skorowidz|index)\s*$")


def _toc_kind(title: str, level: int = 2) -> str | None:
    if _PART_CZESC.match(title) or _PART_KSIEGA.match(title):
        return "part"
    if _INDEX.match(title):
        return "index"
    match = _ARABIC.match(title)
    if match:
        if "." in match.group(1):
            return "subsection"
        return "chapter" if level <= 2 else None
    match = _ROMAN.match(title)
    if match and _roman_value(match.group(1)) is not None:
        return "chapter" if level <= 2 else None
    return None


def derive_toc(xml: str) -> list[dict]:
    """Derive a table of contents from the ``<heading>`` elements of ``xml``.

    Each entry is ``{"level": int, "title": str, "page": int}`` with ``page``
    counted from ``<page_break/>`` markers (1-based).  Page headers and footers
    never contribute.  Empty, page-number and duplicated running headings are
    ignored, heading levels are made contiguous, and a bare number heading is
    merged with a short title that follows it.
    """

    root = ET.fromstring(xml)
    entries: list[dict] = []
    seen: set[str] = set()
    state = {"page": 1, "prev_level": 0}
    structured = any(
        _toc_kind(_text_of(heading), _heading_level(heading)) is not None
        for heading in root.iter(_q("heading"))
    )
    started = not structured

    def merge_title(heading: ET.Element, following: ET.Element | None) -> tuple[str, bool]:
        """Return ``(title, consumed_following)`` for a heading."""

        text = _text_of(heading)
        if not text:
            return "", False
        parts = _split_number(text)
        if parts is not None:
            if not parts[1]:
                if following is not None and _is_short_title(_text_of(following)):
                    return f"{parts[0]} {_text_of(following)}".strip(), True
                return parts[0], False
            return f"{parts[0]} {parts[1]}".strip(), False
        return text, False

    def walk(elem: ET.Element) -> None:
        nonlocal started
        children = list(elem)
        skip: set[int] = set()
        for index, child in enumerate(children):
            if index in skip:
                continue
            tag = _local(child.tag)
            if tag in _FURNITURE:
                continue
            if tag == "page_break":
                state["page"] += 1
                continue
            if tag == "heading":
                following = children[index + 1] if index + 1 < len(children) else None
                title, consumed = merge_title(child, following)
                if consumed:
                    skip.add(index + 1)
                if not title or _is_page_number(title):
                    continue
                level = _heading_level(child)
                kind = _toc_kind(title, level)
                if structured:
                    if not started:
                        if kind not in {"part", "chapter"}:
                            continue
                        started = True
                    if kind is None:
                        continue
                key = _normalized(title)
                if key in seen:
                    continue
                seen.add(key)
                if state["prev_level"]:
                    level = min(level, state["prev_level"] + 1)
                level = max(1, level)
                state["prev_level"] = level
                entries.append({"level": level, "title": title, "page": state["page"]})
                continue
            walk(child)

    walk(root)
    return entries


def _list_items(list_elem: ET.Element) -> tuple[list[ET.Element], list[str]]:
    """Split a ``<list>`` into its element-head children and per-item text.

    List items are mixed content: the text of an item lives in the ``tail`` of
    its ``<ldiv>`` (and in any following inline elements) up to the next
    ``<ldiv>``.
    """

    head: list[ET.Element] = []
    items: list[str] = []
    current: list[str] | None = None

    def flush() -> None:
        nonlocal current
        if current is not None:
            items.append(re.sub(r"\s+", " ", "".join(current)).strip())
        current = None

    for child in list(list_elem):
        tag = _local(child.tag)
        if tag == "ldiv":
            flush()
            current = []
            if child.tail and child.tail.strip():
                current.append(child.tail)
            continue
        if current is None:
            if tag in _HEAD_PROPERTY:
                head.append(child)
            continue
        current.append("".join(child.itertext()))
        if child.tail and child.tail.strip():
            current.append(child.tail)
    flush()
    return head, items


def _item_is_dialogue(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    if re.match(r"^[–—-]\s*", stripped):
        return True
    if _DIALOGUE_VERB.search(stripped):
        return True
    if re.search(r"\s[–—]\s", stripped):
        return True
    if stripped.endswith(("!", "?")) and len(stripped.split()) <= 8:
        return True
    if stripped.count("–") + stripped.count("—") >= 2:
        return True
    return False


def _list_is_dialogue(items: list[str]) -> bool:
    texts = [item for item in items if item]
    if not texts:
        return False
    if all(re.match(r"^[–—-]\s*", text) for text in texts):
        return True
    hits = sum(1 for text in texts if _item_is_dialogue(text))
    if len(texts) == 1:
        return hits >= 1
    if len(texts) <= 3:
        return hits >= 1
    required = max(2, (len(texts) * 3 + 4) // 5)
    return hits >= required


def _dialogue_text(item: str) -> str:
    cleaned = re.sub(r"^\s*[–—-]\s*", "", item).strip()
    return f"– {cleaned}" if cleaned else "–"


def _demote_heading(heading: ET.Element) -> ET.Element:
    """Turn a ``<heading>`` into a ``<text>`` in place (keeps its content)."""

    heading.tag = _q("text")
    heading.attrib.pop("level", None)
    return heading


def _convert_dialogue_lists(elem: ET.Element) -> None:
    for child in list(elem):
        tag = _local(child.tag)
        if tag in _FURNITURE:
            continue
        if tag == "list":
            head, items = _list_items(child)
            if _list_is_dialogue(items):
                parent_children = list(elem)
                position = parent_children.index(child)
                tail = child.tail
                elem.remove(child)
                new_texts: list[ET.Element] = []
                for offset, item in enumerate(items):
                    text_elem = ET.Element(_q("text"))
                    if offset == 0 and head:
                        for head_child in head:
                            text_elem.append(head_child)
                        text_elem[-1].tail = _dialogue_text(item)
                    else:
                        text_elem.text = _dialogue_text(item)
                    new_texts.append(text_elem)
                if new_texts and tail:
                    new_texts[-1].tail = tail
                for offset, text_elem in enumerate(new_texts):
                    elem.insert(position + offset, text_elem)
                continue
        _convert_dialogue_lists(child)


def _normalize_headings(elem: ET.Element, state: dict) -> None:
    for child in list(elem):
        tag = _local(child.tag)
        if tag in _FURNITURE:
            continue
        if tag == "heading":
            text = _text_of(child)
            key = _normalized(text)
            if not text or _is_page_number(text):
                continue
            if key in state["seen"]:
                _demote_heading(child)
                continue
            state["seen"].add(key)
            level = _heading_level(child)
            if state["prev_level"]:
                level = min(level, state["prev_level"] + 1)
            level = max(1, level)
            state["prev_level"] = level
            child.set("level", str(level))
            continue
        _normalize_headings(child, state)


def _prune_toc_headings(elem: ET.Element, state: dict) -> None:
    for child in list(elem):
        tag = _local(child.tag)
        if tag in _FURNITURE:
            continue
        if tag == "heading":
            text = _text_of(child)
            level = _heading_level(child)
            kind = _toc_kind(text, level)
            if not state["started"]:
                if kind in {"part", "chapter"}:
                    state["started"] = True
                else:
                    _demote_heading(child)
                    continue
            if kind is None:
                _demote_heading(child)
            continue
        _prune_toc_headings(child, state)


def _local_name(tag) -> str:
    return str(tag).rsplit("}", 1)[-1]


def _fix_property_order(elem: ET.Element) -> None:
    """Move label/location and other property elements before text and body.

    Some inputs (older exports, hand-edited DocLang) put a ``location`` after the
    text of the same element. The spec allows properties only in the element
    head, so the text is moved after the properties instead of being dropped.
    """

    for child in list(elem):
        _fix_property_order(child)
    children = list(elem)
    properties = [child for child in children if _local_name(child.tag) in _HEAD_PROPERTY]
    if not properties:
        return
    body = [child for child in children if child not in properties]
    leading = (elem.text or "").strip()
    if not body and not leading:
        return
    first_body = next((index for index, child in enumerate(children) if child not in properties), len(children))
    misplaced = any(children.index(item) > first_body for item in properties)
    if not misplaced and not leading:
        return
    for child in children:
        elem.remove(child)
    for child in properties:
        elem.append(child)
    if leading:
        properties[-1].tail = (properties[-1].tail or "") + leading
        elem.text = None
    for child in body:
        elem.append(child)


def normalize_doclang(xml: str) -> str:
    """Return a normalised copy of ``xml`` that passes ``doclang.validate``.

    Heading levels are made contiguous, duplicate headings are demoted to
    ``<text>``, dialogue ``<list>`` blocks become ``<text>`` paragraphs prefixed
    with ``– `` while genuine noun lists are kept, page furniture is preserved
    and images and tables are never dropped.
    """

    root = ET.fromstring(xml)
    structured = any(
        _toc_kind(_text_of(heading), _heading_level(heading)) is not None
        for heading in root.iter(_q("heading"))
    )
    _normalize_headings(root, {"seen": set(), "prev_level": 0})
    if structured:
        _prune_toc_headings(root, {"started": False})
    _convert_dialogue_lists(root)
    _fix_property_order(root)
    ET.register_namespace("", DOCLANG_NS)
    body = ET.tostring(root, encoding="unicode")
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{body}'


def validate_xml(xml: str) -> None:
    """Validate a DocLang XML string with the full XSD + Schematron rules.

    Returns ``None`` on success and raises :class:`doclang.ValidationError` (or
    another exception) when the document is invalid.
    """

    if isinstance(xml, bytes):
        xml = xml.decode("utf-8")
    from .doclang import _NodeSchematron, _huge_text_parser

    handle, path = tempfile.mkstemp(suffix=".dclg")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(xml)
        with _huge_text_parser():
            validate(path, schematron=_NodeSchematron())
    except ValidationError:
        raise
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def toc_guidelines() -> list[str]:
    """Return generic, human-readable rules used to build a table of contents."""

    return [
        "Only <heading> elements are table-of-contents candidates; text, lists, "
        "tables, images, captions and page headers/footers never are.",
        "Count pages from <page_break/> markers, starting at page 1; a heading "
        "belongs to the page on which it appears.",
        "Ignore headings that are empty, that are only a page number, or that "
        "repeat a running head already seen (duplicates collapse to the first).",
        "Keep heading levels contiguous: a heading is never more than one level "
        "deeper than the heading before it, and the first heading is level 1.",
        "Recognise generic numbering only — Roman (IV), Arabic (1, 1.1), "
        "'Część I.', 'Księga pierwsza' — and never hard-code a book's own titles.",
        "Merge a bare number heading ('1', 'IV', '1.1') with a short title line "
        "that immediately follows it into a single entry ('1. Title').",
        "Deduplicate entries by their normalised title (case-folded, whitespace "
        "collapsed) so repeated headings appear once.",
        "When normalising, demote duplicate headings to plain <text> instead of "
        "deleting content, and never drop images or tables.",
        "Convert dialogue <list> blocks to <text> paragraphs that begin with an "
        "en dash and a space ('– '); keep genuine noun lists as <list>.",
        "Preserve page furniture (<page_header>, <page_footer>) untouched, and "
        "make sure the result still passes doclang.validate.",
        "Chapter author bylines after a dash are not TOC structure; omitting "
        "them is allowed and is not data loss for the body.",
    ]
from __future__ import annotations

import copy
import html
import json
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup, NavigableString
from markdownify import markdownify

from skanllm_redactor import (
    build_heading_prompt,
    build_image_break_prompt,
    build_list_prompt,
    build_merge_prompt,
    build_metadata_prompt,
    build_reorder_prompt,
)

from .export import IMAGE_LABELS, ExportDocument, TocEntry, metadata_frontmatter
from .markdown import (
    apply_list_levels,
    document_to_markdown,
    is_dialogue_line,
    is_list_line,
    list_hierarchy_is_ambiguous,
    list_item_text,
    nested_list_html,
    normalize_block_lists,
    normalize_bullet_markers,
    normalize_list_html,
    text_pages_to_markdown,
)
from .ocr import model_alias, normalize_url

QWEN_MODEL = "hf://unsloth/Qwen3.5-9B-GGUF:Q4_K_M"


@dataclass(frozen=True)
class EditorModel:
    key: str
    reference: str
    label: str
    ctx_size: int = 8192
    temperature: float = 0.2
    top_p: float | None = 0.8
    top_k: int | None = None
    repetition_penalty: float | None = None
    draft_url: str = ""
    draft_filename: str = ""
    spec_type: str = ""


EDITOR_MODELS = {
    "lfm3-1.7b": EditorModel(
        "lfm3-1.7b",
        "hf://LiquidAI/LFM3-1.7B-GGUF:Q4_K_M",
        "LFM3 1.7B Q4_K_M",
        ctx_size=8192,
        temperature=0.1,
        top_p=None,
        top_k=50,
        repetition_penalty=1.1,
    ),
    "nanbeige-4.3-3b": EditorModel(
        "nanbeige-4.3-3b",
        "hf://prithivMLmods/Nanbeige4.3-3B-GGUF:Q4_K_M",
        "Nanbeige 4.3 3B Q4_K_M",
        ctx_size=16384,
        temperature=0.2,
        top_p=0.8,
        draft_url="https://huggingface.co/prithivMLmods/Nanbeige4.3-3B-GGUF/resolve/main/Nanbeige4.3-3B-dflash2.Q8_0.gguf",
        draft_filename="nanbeige-dflash2.Q8_0.gguf",
        spec_type="draft-dflash",
    ),
}
DEFAULT_EDITOR_MODEL = "lfm3-1.7b"


def editor_model(key: str | None) -> EditorModel:
    return EDITOR_MODELS.get(key or "", EDITOR_MODELS[DEFAULT_EDITOR_MODEL])

FlowProgress = Callable[[str, int, int], None]

_TOC_TITLES = {
    "spis treści",
    "spis tresci",
    "treść",
    "tresc",
    "contents",
    "table of contents",
    "inhaltsverzeichnis",
}
_PAGE_NUMBER = re.compile(r"^(?:strona\s*|page\s*)?[-–—]?\s*\d+[-–—]?\s*$", re.IGNORECASE)
_SPECIAL_TOKEN = re.compile(r"(?:<|&lt;)\|[^|<>]{1,60}\|(?:>|&gt;)")
_TOC_ENTRY = re.compile(r"^(?:.{2,120}?(?:\.{3,}|…+|\t+)\s*\d+|\d+[.)]\s+.{2,100}\s+\d+)$")
_MARKDOWN_TOC_ENTRY = re.compile(r"^(?:[-*+]\s+)?\[[^\]]+\]\(#[^)]+\)")
_HEADING_NUMBER = re.compile(r"^(\d+(?:\.\d+)*)[.)]?\s+")
_TERMINAL = re.compile(r"[!?…][\"'”’)]*$")
_ABBREVIATIONS = {
    "ang",
    "itd",
    "np",
    "dr",
    "hab",
    "inż",
    "mgr",
    "prof",
    "sg",
    "str",
    "tj",
    "tzn",
    "m",
    "in",
    "etc",
    "al",
    "vol",
    "fig",
    "no",
    "nr",
    "s",
    "r",
    "pkt",
    "ust",
    "art",
    "por",
    "zob",
}
_HEADING_TAG = re.compile(r"^h[1-6]$")
_EDGE_LABELS = {"pageheader", "pagefooter", "pagenumber", "header", "footer"}
_MERGE_LABELS = {"text"}
_TABLE_LABELS = {"table", "tabular"}
_TABLE_NUMBER = r"\d+(?:[.,]\d+)*"
_TABLE_CONTINUATION = re.compile(
    rf"(?:"
    rf"^(?:cd|cont)\.?\s+(?:tabeli|tabela|table)\s+{_TABLE_NUMBER}"
    rf"|^ci[ąa]g\s+dalszy\s+tabeli(?:\s+{_TABLE_NUMBER})?"
    rf"|^(?:tabela|table)\s+{_TABLE_NUMBER}\s*\((?:cd|cont)\.?\)"
    rf"|^(?:tabela|table)\s+{_TABLE_NUMBER}\s*\(ci[ąa]g\s+dalszy\)"
    rf"|^continued\s+table(?:\s+{_TABLE_NUMBER})?"
    rf")\s*[:.]?\s*$",
    re.IGNORECASE,
)
_TABLE_CAPTION = re.compile(rf"^\s*\**\s*(?:tabela|tab\.|table)\s*{_TABLE_NUMBER}\b", re.IGNORECASE)
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_DELIMITER = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?\s*$")


@dataclass
class FlowReport:
    repeated_removed: int = 0
    blocks_merged: int = 0
    pages_reordered: int = 0
    headings: int = 0
    scanned_toc_removed: bool = False
    model_requests: int = 0
    dialogue_unlisted: int = 0
    demoted: int = 0
    llm_skipped: bool = False


class FlowPaused(RuntimeError):
    """Raised when the user pauses between editing pages."""


def _check_pause(should_pause: Callable[[], bool] | None) -> None:
    if should_pause is not None and should_pause():
        raise FlowPaused("Wstrzymano redakcję po zapisaniu ostatniej strony.")


def _llm_page_limit() -> int:
    try:
        return max(0, int(os.environ.get("SKANLLM_LLM_MAX_PAGES", "300")))
    except ValueError:
        return 300


MAX_LLM_PAGES = _llm_page_limit()


def _normalized(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def _plain_text(value: str) -> str:
    return re.sub(r"[*_`#]", "", value).strip()


def _is_continuation_cue(text: str) -> bool:
    cleaned = re.sub(r"\s+", " ", _plain_text(text)).strip()
    return bool(cleaned and _TABLE_CONTINUATION.match(cleaned))


def _is_table_caption(text: str) -> bool:
    return bool(_TABLE_CAPTION.match(_plain_text(text)))


def _is_structural_line(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    if stripped.startswith(("#", ">", "|", "```", "~~~")):
        return True
    if is_list_line(stripped):
        return True
    return _is_continuation_cue(stripped) or _is_table_caption(stripped)


def _is_structural_text(text: str) -> bool:
    return any(_is_structural_line(line) for line in text.splitlines() if line.strip())


def _bbox(block) -> list[float]:
    value = getattr(block, "bbox", None)
    if value is not None:
        return [float(item) for item in value]
    polygon = block.polygon
    xs = [float(point[0]) for point in polygon]
    ys = [float(point[1]) for point in polygon]
    return [min(xs), min(ys), max(xs), max(ys)]


def _block_text(block) -> str:
    label = str(getattr(block, "label", "")).lower()
    if label in IMAGE_LABELS:
        return str(getattr(block, "description", "") or "").strip()
    html = str(getattr(block, "html", "") or "").strip()
    if html:
        return BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    return str(getattr(block, "text", "") or "").strip()


def _is_image(block) -> bool:
    return str(getattr(block, "label", "")).lower().rstrip("+") in IMAGE_LABELS


def _page_size(image, blocks) -> tuple[int, int] | None:
    if image is not None:
        return image.size
    for block in blocks:
        width = getattr(block, "page_width", None)
        height = getattr(block, "page_height", None)
        if width and height:
            return int(width), int(height)
    for block in blocks:
        percent = getattr(block, "width_percent", None)
        if percent:
            x0, _, x1, _ = _bbox(block)
            width = round((x1 - x0) / percent * 100)
            return width, round(width * 4 / 3)
    return None


def _at_page_edge(block, size: tuple[int, int] | None) -> bool:
    if not size:
        return False
    _, y0, _, y1 = _bbox(block)
    return y0 < size[1] * 0.12 or y1 > size[1] * 0.88


def _is_heading_block(block) -> bool:
    label = str(getattr(block, "label", "")).lower()
    if label in {"title", "sectionheader", "heading", "section"}:
        return True
    return bool(BeautifulSoup(str(getattr(block, "html", "") or ""), "html.parser").find(_HEADING_TAG))


_SENTENCE_END = re.compile(r"[.!?…][\"'”’)]*$")
_HEADING_DIALOGUE = re.compile(
    r"(?i)(?<!\w)(?:powiedzia|mówi|rzek|zapyta|odpowiedzia(?!ln)|odpowie(?!dzial)|mrukn|szepn|krzykn|"
    r"krzycza|zawoła|woła|odpar|doda(?!tk)|pomyśla|wyszept|stwierdzi|zauważy|wyjaśni|"
    r"ciągną|kontynuowa|przerwa|westchn|parskn|hukn|warkn|pisn|odrzek|rzuci|bąkn|"
    r"mamrota|zawył|rozkaza|przyzna|zgodzi|zaprotestowa|skwitowa|wycedzi|wrzasn|"
    r"wysycza|chrypia|powtórzy|wyszczerz|szczekn|mrucz)\w*\b"
)


def _item_is_dialogue(text: str) -> bool:
    stripped = text.strip()
    if is_dialogue_line(stripped):
        return True
    if _HEADING_DIALOGUE.search(stripped):
        return True
    if stripped.endswith(("!", "?")) and len(stripped.split()) <= 6:
        return True
    if re.search(r"\s[–—]\s", stripped):
        return True
    if stripped.count("-") >= 2:
        return True
    return stripped.endswith((".", "!", "?", "…")) and len(stripped) > 40


def _item_is_speech(text: str) -> bool:
    stripped = text.strip()
    if is_dialogue_line(stripped):
        return True
    if _HEADING_DIALOGUE.search(stripped):
        return True
    if re.search(r"\s[–—]\s", stripped):
        return True
    if re.search(r"[„\"«»]", stripped):
        return True
    if stripped.endswith(("!", "?")) and len(stripped.split()) <= 12:
        return True
    return stripped.count("–") + stripped.count("—") >= 2


def _item_has_dialogue_marker(text: str) -> bool:
    """Explicit speech cues only; a plain question is not dialogue."""
    stripped = text.strip()
    if is_dialogue_line(stripped):
        return True
    if _HEADING_DIALOGUE.search(stripped):
        return True
    if re.search(r"\s[–—]\s", stripped):
        return True
    return bool(re.search(r"[„\"«»]", stripped))


def _numbered_list(soup) -> bool:
    """A real numbered list: every item starts with its own explicit number."""
    for node in soup.find_all("ol"):
        items = node.find_all("li", recursive=False)
        if items and all(re.match(r"^\s*\d+[.)]\s", item.get_text(" ", strip=True)) for item in items):
            return True
    return False


def _block_is_dialogue(texts: list[str]) -> bool:
    if not texts:
        return False
    if any(_item_is_speech(text) for text in texts):
        return True
    if len(texts) == 1:
        text = texts[0].strip()
        return len(text) <= 80 and text[:1].isupper() and text.endswith((".", "!", "?", "…"))
    return False


def _dialogue_html(inner: str) -> str:
    soup = BeautifulSoup(inner, "html.parser")
    node = next((item for item in soup.find_all(string=True) if str(item).strip()), None)
    if node is None:
        return inner
    text = str(node).lstrip()
    marker = re.match(r"^(?:[•●▪◦‣⁃]|[–—]|-(?=\s))\s*", text)
    text = text[marker.end():] if marker else text
    node.replace_with(f"– {text}")
    return str(soup)


def _list_texts(soup) -> list[str]:
    items = [item for node in soup.find_all(["ul", "ol"]) for item in node.find_all("li") if not item.find("li")]
    return [_plain_text(item.get_text(" ", strip=True)) for item in items]


def _dialogue_list(soup, label: str = "") -> bool:
    if not soup.find_all(["ul", "ol"]):
        return False
    texts = _list_texts(soup)
    if not texts:
        return False
    if _numbered_list(soup) and not any(_item_has_dialogue_marker(text) for text in texts):
        return False
    if label == "text" and all(len(text) > 30 for text in texts):
        return True
    if len(texts) == 1:
        return _item_is_dialogue(texts[0])
    hits = sum(1 for text in texts if _item_is_dialogue(text))
    if len(texts) <= 3:
        return hits >= 1
    required = max(2, (len(texts) * 3 + 4) // 5)
    return hits >= required


def _imported_list_is_dialogue(texts: list[str], label: str) -> bool:
    if label == "listgroup" and len(texts) >= 5:
        terminal = sum(1 for text in texts if text[-1:] in ".!?…")
        if terminal < len(texts) * 0.6:
            return False
    return True


def _unlist_dialogue_block(block) -> bool:
    label = str(getattr(block, "label", "")).lower()
    if label in {"table", "index"}:
        return False
    html = str(getattr(block, "html", "") or "").strip()
    if not html:
        return False
    soup = BeautifulSoup(html, "html.parser")
    lists = soup.find_all(["ul", "ol"])
    if not lists:
        return False
    texts = _list_texts(soup)
    if getattr(block, "imported", False):
        if not _imported_list_is_dialogue(texts, label):
            return False
    elif not _dialogue_list(soup, label):
        return False
    dialogue = _block_is_dialogue(texts)
    for node in soup.find_all(["ul", "ol"]):
        paragraphs = []
        for item in node.find_all("li"):
            if item.find("li"):
                continue
            inner = "".join(str(child) for child in item.contents).strip()
            if inner:
                paragraphs.append(f"<p>{_dialogue_html(inner) if dialogue else inner}</p>")
        fragment = BeautifulSoup("".join(paragraphs), "html.parser")
        parent = node.parent
        if parent is not None and parent.name == "p" and not parent.get_text(" ", strip=True).strip():
            parent.replace_with(fragment)
        else:
            node.replace_with(fragment)
    for paragraph in soup.find_all("p"):
        if not paragraph.get_text(" ", strip=True):
            paragraph.decompose()
    block.html = str(soup)
    if str(getattr(block, "label", "")).lower() in {"sectionheader", "heading", "title", "section"}:
        block.label = "Text"
    return True


def _unlist_dialogue_blocks(pages: list[tuple[object, list]]) -> int:
    changed = 0
    for _, blocks in pages:
        for block in blocks:
            if _unlist_dialogue_block(block):
                changed += 1
    return changed


def _heading_is_plausible(text: str, block=None) -> bool:
    cleaned = _plain_text(text).strip()
    if not cleaned:
        return False
    if len(cleaned) > 110 or len(cleaned.split()) > 16:
        if not (
            cleaned.isupper()
            and len(cleaned.split()) <= 28
            and len(cleaned) <= 220
            and not cleaned.endswith((".", "!", "?", "…"))
        ):
            return False
    if cleaned[:1].islower():
        return False
    if is_dialogue_line(cleaned):
        return False
    if re.match(r"^[–—•●▪◦‣⁃*+<>]", cleaned):
        return False
    if cleaned.endswith(("?", "…")):
        return False
    if cleaned.endswith("!") and len(cleaned.split()) < 4 and not _HEADING_NUMBER.match(cleaned):
        return False
    if _HEADING_DIALOGUE.search(cleaned):
        return False
    if _PAGE_NUMBER.fullmatch(cleaned):
        return False
    if re.search(r"[.!?]\s+[a-ząćęłńóśźż]", cleaned):
        return False
    if block is not None:
        soup = BeautifulSoup(str(getattr(block, "html", "") or ""), "html.parser")
        if soup.find(["ul", "ol", "table"]):
            return False
        paragraphs = [item for item in soup.find_all("p") if item.get_text(" ", strip=True)]
        if len(paragraphs) > 2:
            return False
    return True


def _split_first_sentence(text: str) -> tuple[str, str]:
    for match in re.finditer(r"[.!?…]", text):
        prefix = text[: match.start()]
        word = re.search(r"(\w+)$", prefix)
        if word and word.group(1).lower() in _ABBREVIATIONS:
            continue
        tail = text[match.end() :].lstrip()
        if not tail:
            return text.strip(), ""
        if tail[:1].isupper() or tail[:1] in "„\"«»":
            return text[: match.end()].strip(), tail
    return "", ""


def _merge_text_fragment(block, text: str) -> None:
    if not text.strip():
        return
    fragment = f"<p>{html.escape(text.strip())}</p>"
    block.html = _merge_html(str(getattr(block, "html", "") or ""), fragment)


def _image_action(before: str, after: str) -> str:
    open_before = not _SENTENCE_END.search(before)
    if _heading_is_plausible(after) and len(after.split()) <= 8 and not after.rstrip().endswith((".", "!", "?", "…")):
        return "keep"
    if after[:1].islower():
        if len(after) <= 240 or len(after.split()) <= 30:
            return "merge"
        return "split" if open_before else "keep"
    return "merge" if open_before else "keep"


def _resolve_image_breaks(
    pages: list[tuple[object, list]],
    validator,
    report: FlowReport,
    progress: FlowProgress | None,
    should_pause: Callable[[], bool] | None = None,
) -> None:
    candidates: list[tuple[int, int, str]] = []
    for page_index, (_, blocks) in enumerate(pages):
        _check_pause(should_pause)
        for image_index in range(1, len(blocks) - 1):
            if not _is_image(blocks[image_index]):
                continue
            before, after = blocks[image_index - 1], blocks[image_index + 1]
            if _is_image(before) or _is_image(after):
                continue
            if str(getattr(before, "label", "")).lower().rstrip("+") not in _MERGE_LABELS:
                continue
            if str(getattr(after, "label", "")).lower().rstrip("+") not in _MERGE_LABELS:
                continue
            before_text = _block_text(before).strip()
            after_text = _block_text(after).strip()
            if not before_text or not after_text:
                continue
            if _is_structural_block(before) or _is_structural_block(after):
                continue
            candidates.append((page_index, image_index, _image_action(before_text, after_text)))
    if not candidates:
        return
    if validator is not None and hasattr(validator, "image_breaks"):
        groups = [
            {
                "id": candidate_id,
                "before": _block_text(pages[page_index][1][image_index - 1])[-320:],
                "after": _block_text(pages[page_index][1][image_index + 1])[:420],
            }
            for candidate_id, (page_index, image_index, _) in enumerate(candidates)
        ]
        try:
            decisions = validator.image_breaks(groups)
        except RuntimeError:
            decisions = {}
        report.model_requests += validator.request_count
        validator.request_count = 0
        for candidate_id, action in decisions.items():
            if action in {"merge", "split", "keep"}:
                page_index, image_index, _ = candidates[candidate_id]
                candidates[candidate_id] = (page_index, image_index, action)
    for page_index, image_index, action in candidates:
        _check_pause(should_pause)
        if action == "keep":
            continue
        blocks = pages[page_index][1]
        before, after = blocks[image_index - 1], blocks[image_index + 1]
        after_text = _block_text(after).strip()
        if action == "split":
            first, rest = _split_first_sentence(after_text)
            if first and rest:
                _merge_text_fragment(before, first)
                after.html = f"<p>{html.escape(rest)}</p>"
                report.blocks_merged += 1
                if progress:
                    progress("Łączę zdania rozdzielone obrazem", page_index + 1, len(pages))
                continue
        _merge_text_fragment(before, after_text)
        after.html = ""
        report.blocks_merged += 1
        if progress:
            progress("Przenoszę krótki tekst przed obraz", page_index + 1, len(pages))



def _demote_numbered_runs(pages: list[tuple[object, list]]) -> int:
    """Turn runs of short numbered headings into plain text.

    A list of topics ("1. Intentional Torts", "2. Negligence", ...) is often
    labelled as a section header by OCR. Real chapter titles are isolated; a run
    of two or more numbered blocks in the same column, with similar height, is a list.
    """

    demoted = 0

    def flush(run: list, *, force: bool = False) -> None:
        nonlocal demoted
        if len(run) < 2 and not force:
            run.clear()
            return
        for block in run:
            soup = BeautifulSoup(str(getattr(block, "html", "") or ""), "html.parser")
            changed = False
            for heading in soup.find_all(_HEADING_TAG):
                heading.name = "p"
                heading.attrs.pop("id", None)
                changed = True
            if changed:
                block.html = str(soup)
                block.label = "ListGroup"
                demoted += 1
        run.clear()

    for _, blocks in pages:
        run: list = []
        for index, block in enumerate(blocks):
            label = str(getattr(block, "label", "")).lower()
            text = re.sub(r"\s+", " ", _block_text(block)).strip()
            numbered = bool(
                _ARABIC_HEADING.match(text) or re.match(r"^[IVXLCDM]{1,7}\.\s+\S", text)
            )
            short = 1 < len(text.split()) <= 12 and not text.endswith((".", "!", "?", "…"))
            headingish = numbered and short and label in {"title", "sectionheader", "heading", "section"}
            # A numbered line that introduces a lettered list is a list caption, not a title.
            intro = headingish and _next_starts_list(blocks, index)
            # ...and a numbered line right after a lettered list continues that list.
            continuation = headingish and _previous_is_list(blocks, index, block)
            if not headingish:
                flush(run)
                continue
            if run and not _same_column(run[-1], block):
                flush(run)
            run.append(block)
            if (intro or continuation) and len(run) == 1:
                flush(run, force=True)
        flush(run)
    return demoted


def _previous_is_list(blocks: list, index: int, block) -> bool:
    if index == 0:
        return False
    previous = blocks[index - 1]
    label = str(getattr(previous, "label", "")).lower()
    text = re.sub(r"\s+", " ", _block_text(previous)).strip()
    if label not in {"listgroup", "list"} and not re.match(r"^[a-zżźćńóęąśl][.)]\s+\S", text):
        return False
    previous_box = _bbox(previous)
    box = _bbox(block)
    # List markers sit to the left of their item text, so the list block starts
    # further right than the numbered heading that follows it.
    indent = previous_box[0] - box[0]
    if not 0 <= indent <= 100:
        return False
    gap = box[1] - previous_box[3]
    height = max(1.0, box[3] - box[1])
    return -5 <= gap <= max(height * 2, 120)


def _next_starts_list(blocks: list, index: int) -> bool:
    if index + 1 >= len(blocks):
        return False
    text = re.sub(r"\s+", " ", _block_text(blocks[index + 1])).strip()
    return bool(re.match(r"^[a-zżźćńóęąśl][.)]\s+\S", text))


def _same_column(left, right) -> bool:
    lx0, ly0, _, ly1 = _bbox(left)
    rx0, ry0, _, ry1 = _bbox(right)
    lheight = max(1.0, ly1 - ly0)
    rheight = max(1.0, ry1 - ry0)
    return abs(lx0 - rx0) <= 25 and 0.5 <= lheight / rheight <= 2.0


def _remove_repeated_blocks(pages: list[tuple[object, list]]) -> int:
    minimum = 2 if len(pages) < 8 else max(3, len(pages) // 10)
    occurrences: dict[str, set[int]] = defaultdict(set)
    records = []
    for page_index, (image, blocks) in enumerate(pages):
        size = _page_size(image, blocks)
        for block_index, block in enumerate(blocks):
            text = _normalized(_block_text(block))
            if not text or _is_image(block) or _is_table_block(block) or _is_continuation_cue(text):
                continue
            label = str(getattr(block, "label", "")).lower()
            edge = _at_page_edge(block, size)
            # Running heads change dates and page numbers from page to page, so compare
            # them with digits collapsed instead of requiring an exact match.
            occurrences[re.sub(r"\d+", "#", text)].add(page_index)
            records.append((page_index, block_index, text, label, edge, _is_heading_block(block)))
    removed = {
        (page_index, block_index)
        for page_index, block_index, text, label, edge, heading in records
        if label in _EDGE_LABELS
        or (edge and not heading and len(occurrences[re.sub(r"\d+", "#", text)]) >= minimum)
        or (edge and _PAGE_NUMBER.fullmatch(text))
    }
    if not removed:
        return 0
    for page_index, block_index in sorted(removed, reverse=True):
        del pages[page_index][1][block_index]
    return len(removed)


def _remove_repeated_markdown(pages: list[str]) -> int:
    minimum = 2 if len(pages) < 8 else max(3, len(pages) // 10)
    occurrences: dict[str, set[int]] = defaultdict(set)
    positions = []
    for page_index, page in enumerate(pages):
        lines = page.splitlines()
        content = [(index, line.strip()) for index, line in enumerate(lines) if line.strip()]
        edge = set(range(min(6, len(content)))) | set(range(max(0, len(content) - 6), len(content)))
        for position, (line_index, text) in enumerate(content):
            if _TABLE_ROW.match(text) or _TABLE_DELIMITER.match(text) or _is_continuation_cue(text):
                continue
            normalized = _normalized(text)
            occurrences[re.sub(r"\d+", "#", normalized)].add(page_index)
            positions.append((page_index, line_index, normalized, position in edge, bool(re.match(r"^#{1,6}\s", text))))
    removed = {
        (page_index, line_index)
        for page_index, line_index, text, edge, heading in positions
        if edge and not heading and (
            len(occurrences[re.sub(r"\d+", "#", text)]) >= minimum or _PAGE_NUMBER.fullmatch(text)
        )
    }
    for page_index, page in enumerate(pages):
        pages[page_index] = "\n".join(
            line for line_index, line in enumerate(page.splitlines()) if (page_index, line_index) not in removed
        ).strip()
    return len(removed)


def _without_closing_marks(text: str) -> str:
    return text.rstrip('"\'”’)]}')


def _is_abbreviation(text: str) -> bool:
    stripped = _without_closing_marks(text)
    if not stripped.endswith("."):
        return False
    if re.fullmatch(r"(?:[A-Za-z]\.){2,}", stripped):
        return True
    words = stripped[:-1].split()
    token = words[-1] if words else ""
    return token.casefold() in _ABBREVIATIONS or re.fullmatch(r"[A-Za-z]", token) is not None


def _starts_new_line(previous: str, following: str) -> bool:
    if _is_structural_line(following) or _is_structural_line(previous):
        return True
    left = _without_closing_marks(previous)
    if _TERMINAL.search(left):
        return True
    if left.endswith("."):
        if _is_abbreviation(left):
            return False
        first = following.lstrip("“”([{").lstrip("\"'")[:1]
        return not first.islower()
    return False


def _join_paragraph(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00ad\n", "")
    paragraphs = re.split(r"\n\s*\n", text)
    joined = []
    for paragraph in paragraphs:
        lines = [re.sub(r"\s+", " ", line).strip() for line in paragraph.splitlines() if line.strip()]
        output: list[str] = []
        for line in lines:
            if output and not _starts_new_line(output[-1], line):
                previous = output[-1]
                if re.search(r"\w-$", previous) and line and line[0].islower():
                    output[-1] = previous[:-1] + line
                else:
                    output[-1] = f"{previous} {line}"
            else:
                output.append(line)
        joined.append("\n".join(output))
    return "\n\n".join(part for part in joined if part)


def _enabled(fixes: dict | None, key: str) -> bool:
    """Every correction is on unless the settings explicitly disable it."""

    if not fixes:
        return True
    return bool(fixes.get(key, True))


def _strip_special_tokens(value: str) -> str:
    """Drop model control tokens such as ``<|Section-Header|>`` or ``<|71|>``."""

    if "<|" not in value and "&lt;|" not in value:
        return value
    return re.sub(r"[ \t]{2,}", " ", _SPECIAL_TOKEN.sub("", value)).strip()


def _normalize_block_html(html: str, *, strip_tokens: bool = True) -> str:
    if strip_tokens:
        html = _strip_special_tokens(html)
    soup = BeautifulSoup(html, "html.parser")
    for br in soup.find_all("br"):
        if br.find_parent("table") is not None:
            continue
        br.replace_with(" ")
    for node in soup.find_all(string=True):
        if node.find_parent(["pre", "code", "table"]):
            continue
        raw = str(node)
        if not raw.strip():
            node.replace_with(NavigableString(" "))
            continue
        leading = " " if raw[:1].isspace() else ""
        trailing = " " if raw[-1:].isspace() else ""
        node.replace_with(NavigableString(leading + _join_paragraph(raw.strip()) + trailing))
    return str(soup)


def _normalize_markdown(text: str, *, strip_tokens: bool = True) -> str:
    if strip_tokens:
        text = _strip_special_tokens(text)
    text = normalize_bullet_markers(text)
    output: list[str] = []
    paragraph: list[str] = []
    fenced = False

    def flush() -> None:
        if paragraph:
            output.append(_join_paragraph("\n".join(paragraph)))
            paragraph.clear()

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            flush()
            output.append(line)
            fenced = not fenced
        elif fenced or not stripped:
            flush()
            output.append(line)
        elif line[:1].isspace() or _is_structural_line(stripped):
            flush()
            output.append(line)
        else:
            paragraph.append(line)
    flush()
    return re.sub(r"\n{3,}", "\n\n", "\n".join(output)).strip()


def _heading_level(label: str, text: str, existing: int | None = None) -> int:
    lowered = label.lower()
    if lowered == "title" or re.match(r"^(?:rozdział|chapter)\b", text, re.IGNORECASE):
        return 1
    numbered = _HEADING_NUMBER.match(text)
    if numbered:
        return min(6, numbered.group(1).count(".") + 2)
    if existing:
        return existing
    return 2 if lowered in {"sectionheader", "heading", "section"} else existing or 2


def _toc_blank() -> object:
    return SimpleNamespace(
        label="TOCBlank",
        html="",
        reading_order=0,
        bbox=[0.0, 0.0, 0.0, 0.0],
        polygon=[],
        skipped=False,
        error=False,
        page_width=0,
        page_height=0,
    )


def _toc_placeholder() -> object:
    return SimpleNamespace(
        label="TOCPlaceholder",
        html="",
        reading_order=0,
        bbox=[0.0, 0.0, 0.0, 0.0],
        polygon=[],
        skipped=False,
        error=False,
        page_width=0,
        page_height=0,
    )


def _insert_default_toc_placeholder(document: ExportDocument, entries: list[TocEntry]) -> None:
    if not entries or document.pages is None:
        return
    if any(str(getattr(block, "label", "")) == "TOCPlaceholder" for _, blocks in document.pages for block in blocks):
        return
    page = entries[0].page or 1
    index = max(0, min(len(document.pages) - 1, page - 1))
    document.pages[index][1].insert(0, _toc_placeholder())


def _looks_like_toc_page(blocks: list) -> bool:
    """A scanned TOC page is a TOC title plus short lines only, never body paragraphs."""

    labels = [str(getattr(block, "label", "")).lower() for block in blocks]
    if "tableofcontents" in labels:
        return True
    texts = [_block_text(block).strip() for block in blocks]
    if any(len(text.split()) > 60 for text in texts):
        return False
    if any(_normalized(text) in _TOC_TITLES for text in texts):
        return True
    # Re-imported HTML keeps the generated TOC placeholder; leftovers of the old
    # scanned TOC page still hold part/chapter lines and must not become headings.
    if "tocplaceholder" in labels:
        headingish = sum(
            1
            for text in texts
            if _PART_LINE.match(text) or _CHAPTER_LINE.match(text) or _TOC_ENTRY.match(text)
        )
        return headingish >= 2
    return False


def _strip_scanned_toc_blocks(pages: list[tuple[object, list]]) -> bool:
    removed = False
    inserted = False
    kept: list[tuple[object, list]] = []
    for image, blocks in pages:
        if not _looks_like_toc_page(blocks):
            kept.append((image, blocks))
            continue
        removed = True
        # A scanned TOC is fully replaced; only its pictures survive as page placeholders.
        remaining = [
            block
            for block in blocks
            if str(getattr(block, "label", "")).lower() in {"picture", "figure", "diagram"}
        ]
        if not inserted:
            remaining.insert(0, _toc_placeholder())
            inserted = True
        elif not remaining:
            remaining.append(_toc_blank())
        kept.append((image, remaining))
    pages[:] = kept
    return removed

def _strip_scanned_toc_markdown(pages: list[str]) -> bool:
    removed = False
    for page_index, page in enumerate(pages):
        lines = page.splitlines()
        start = next(
            (
                index
                for index, line in enumerate(lines)
                if _normalized(re.sub(r"^#{1,6}\s+", "", line).strip()) in _TOC_TITLES
            ),
            None,
        )
        if start is None:
            continue
        end = start + 1
        while end < len(lines):
            stripped = lines[end].strip()
            if not stripped or _TOC_ENTRY.match(stripped) or _MARKDOWN_TOC_ENTRY.match(stripped):
                end += 1
                continue
            break
        del lines[start:end]
        pages[page_index] = "\n".join(lines).strip()
        removed = True
    return removed


_PART_ORDINALS = {
    "pierwsza",
    "druga",
    "trzecia",
    "czwarta",
    "piąta",
    "szósta",
    "siódma",
    "ósma",
    "dziewiąta",
    "dziesiąta",
    "jedenasta",
    "dwunasta",
    "trzynasta",
    "czternasta",
    "piętnasta",
    "szesnasta",
    "siedemnasta",
    "osiemnasta",
    "dziewiętnasta",
    "dwudziesta",
}
_PART_LINE = re.compile(r"(?i)^\s*ksi[ęe]ga\s+([a-ząćęłńóśźż]+)\b\s*(.*)$")
_PART_CZESC = re.compile(r"(?i)^\s*cz[ęe][śs][ćc]\s+([IVXLCDM]+)\.?\s*(.*)$")
_CHAPTER_LINE = re.compile(r"^\s*([IVXLCDMivxlcdm]+)\.?\s+(\S.*)$")
_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
_ARABIC_HEADING = re.compile(r"^\s*(\d{1,3})\.?\s+(\S.*)$")
_ROMAN_HEADING = re.compile(r"^\s*([IVXLCDM]{1,7})\.?\s+(\S.*)$")
_NUMBER_ONLY = re.compile(r"^\s*(\d{1,3})\.?\s*$")
_ROMAN_ONLY = re.compile(r"^\s*([IVXLCDM]{1,7})\.?\s*$")
_SUBSECTION = re.compile(r"^\s*(\d{1,3}(?:\.\d{1,3})+?)\.?\s+(\S.*)$")
_RUNNING_CHAPTER = re.compile(r"^\s*(\d{1,3})\.\s+(\S.*)$")
_RUNNING_ROMAN = re.compile(r"^\s*([IVXLCDM]{1,7})\.\s+(\S.*)$")
_RUNNING_PART_CZESC = re.compile(r"(?i)^\s*cz[ęe][śs][ćc]\s+([IVXLCDM]+)\.?\s+(.+)$")
_RUNNING_PART_KSIEGA = re.compile(r"(?i)^\s*ksi[ęe]ga\s+([a-ząćęłńóśźż]+)\b\s*[-–—:.]?\s+(.+)$")
_INDEX_HEADING = re.compile(r"(?i)^\s*(?:skorowidz|indeks|index)\s*$")
_BYLINE = re.compile(r"\s+[—–-]\s+(?=\S)")
_ACRONYMS = frozenset({"WHO", "EBS", "EKG", "CT", "MR", "TK", "USG", "AI", "ECG", "MRI", "RTG"})
_FURNITURE_LABELS = _EDGE_LABELS | {"tableofcontents"}
_NAME_PARTICLES = {"van", "von", "de", "der", "den", "da", "di", "du", "la", "le", "al", "el"}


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


def _sentence_case(text: str) -> str:
    """Lowercase ALL-CAPS titles while keeping acronyms and numbered part/chapter prefixes."""
    if any(character.islower() for character in text):
        return text

    def fix(word: str, previous: str) -> str:
        core = word.strip(".,;:()[]{}„”\"'!?—–-")
        if core in _ACRONYMS or any(character.isdigit() for character in core):
            return word
        numbered = word.endswith(".") and _roman_value(core) is not None
        if numbered or (core.upper() == core and previous.casefold() in {"część", "cześć", "części", "księga", "tom", "rozdział"}):
            return word
        return word.lower()

    words = text.split()
    result_words: list[str] = []
    for position, word in enumerate(words):
        previous = words[position - 1] if position else ""
        result_words.append(fix(word, previous))
    result = " ".join(result_words)
    return re.sub(r"(^|[.!?]\s+)([a-ząćęłńóśźż])", lambda match: match.group(1) + match.group(2).upper(), result)


def _looks_like_names(value: str) -> bool:
    chunks = [chunk.strip() for chunk in value.split(",") if chunk.strip()]
    if not chunks or len(chunks) > 8:
        return False
    for chunk in chunks:
        words = chunk.split()
        if not 1 <= len(words) <= 4:
            return False
        for word in words:
            token = word.rstrip(".")
            if token.casefold() in _NAME_PARTICLES:
                continue
            if not re.fullmatch(r"[A-ZĄĆĘŁŃÓŚŹŻ][\w'’.-]*", token):
                return False
    return True


def _strip_byline(text: str) -> str:
    for match in reversed(list(_BYLINE.finditer(text))):
        head = text[: match.start()].strip()
        tail = text[match.end() :].strip()
        if head and _looks_like_names(tail):
            return head
    return text


@dataclass(frozen=True)
class TocProfile:
    """TOC conventions inferred from one document's own headings and running headers."""

    part_kind: str = ""
    chapter_kind: str = ""
    max_level: int = 2
    chapter_titles: dict[str, str] | None = None
    chapter_pages: dict[str, int] | None = None
    part_titles: dict[str, str] | None = None

    @property
    def structured(self) -> bool:
        return bool(self.part_kind or (self.chapter_kind and len(self.chapter_titles or {})))


def _part_match(text: str, kind: str) -> tuple[str, str, str] | None:
    if kind == "czesc":
        match = _PART_CZESC.match(text)
        if match:
            roman = match.group(1).upper()
            return f"czesc:{roman}", f"Część {roman}.", match.group(2).strip()
        return None
    if kind == "ksiega":
        match = _PART_LINE.match(text)
        if match:
            ordinal = match.group(1).casefold()
            if ordinal in _PART_ORDINALS:
                title = re.sub(r"^[\s\-–—:.,]+", "", match.group(2)).strip()
                return f"ksiega:{ordinal}", f"Księga {ordinal}", title
    return None


def _format_part(kind: str, base: str, title: str) -> str:
    if not title:
        return base
    return f"{base} - {title}" if kind == "ksiega" else f"{base} {title}"


def _chapter_number(text: str, kind: str) -> str | None:
    if kind == "arabic":
        match = _ARABIC_HEADING.match(text)
        if match:
            return match.group(1)
    elif kind == "roman":
        match = _ROMAN_HEADING.match(text)
        if match and _roman_value(match.group(1)) is not None:
            return match.group(1).upper()
    return None


def _number_only(text: str, kind: str) -> str | None:
    if kind == "arabic":
        match = _NUMBER_ONLY.match(text)
        if match:
            return match.group(1)
    elif kind == "roman":
        match = _ROMAN_ONLY.match(text)
        if match and _roman_value(match.group(1)) is not None:
            return match.group(1).upper()
    return None


def _format_chapter(kind: str, key: str, title: str) -> str:
    prefix = f"{int(key)}." if kind == "arabic" else f"{key.upper()}."
    return f"{prefix} {title}".strip()


def _strip_chapter_prefix(text: str, kind: str) -> str:
    if kind == "arabic":
        match = _ARABIC_HEADING.match(text)
        if match:
            return match.group(2).strip()
    elif kind == "roman":
        match = _ROMAN_HEADING.match(text)
        if match:
            return match.group(2).strip()
    return text.strip()


def _toc_entry_key(text: str) -> tuple[str, ...] | None:
    for kind in ("czesc", "ksiega"):
        part = _part_match(text, kind)
        if part:
            return ("part", kind, part[0].split(":", 1)[1])
    for kind in ("arabic", "roman"):
        number = _chapter_number(text, kind)
        if number is not None:
            return ("chapter", kind, number)
    if _INDEX_HEADING.match(text):
        return ("index",)
    return None


def _strip_entry_prefix(text: str, key: tuple[str, ...] | None) -> str:
    if key and key[0] == "part":
        part = _part_match(text, key[1])
        return part[2] if part else text
    if key and key[0] == "chapter":
        return _strip_chapter_prefix(text, key[1])
    return text


def _clean_toc_text(value: str) -> str:
    text = re.sub(r"\s+", " ", str(value)).strip()
    text = re.sub(r"\s*(?:\.{3,}|…)+\s*$", "", text).strip()
    key = _toc_entry_key(text)
    if key is not None and key[0] == "chapter":
        text = _strip_byline(text)
    if len(text.split()) > 1:
        text = _sentence_case(text)
    return text


def _heading_records(pages: list[tuple[object, list]]) -> list[tuple[int, str]]:
    records: list[tuple[int, str]] = []
    for page_index, (_, blocks) in enumerate(pages):
        for block in blocks:
            if str(getattr(block, "label", "")).lower() in _FURNITURE_LABELS:
                continue
            if not _is_heading_block(block):
                continue
            html = str(getattr(block, "html", "") or "")
            soup = BeautifulSoup(html, "html.parser")
            heading = soup.find(_HEADING_TAG)
            text = heading.get_text(" ", strip=True) if heading is not None else _block_text(block)
            text = re.sub(r"\s+", " ", text).strip()
            if text and (
                (_heading_is_number(text) and str(getattr(block, "label", "")).lower() in {"title", "sectionheader", "heading", "section"})
                or _heading_is_plausible(text, block)
            ):
                records.append((page_index + 1, text))
    return records


def _running_title_map(pages: list[tuple[object, list]]) -> tuple[dict[str, str], dict[str, str], dict[str, int]]:
    chapters: dict[str, Counter] = defaultdict(Counter)
    parts: dict[str, Counter] = defaultdict(Counter)
    pages_seen: dict[str, int] = {}
    for page_index, (_, blocks) in enumerate(pages):
        for block in blocks:
            if str(getattr(block, "label", "")).lower() not in _EDGE_LABELS:
                continue
            text = re.sub(r"\s+", " ", _block_text(block)).strip()
            if not text:
                continue
            match = _RUNNING_CHAPTER.match(text)
            if match is not None:
                chapters[match.group(1)][_clean_toc_text(match.group(2))] += 1
                pages_seen.setdefault(match.group(1), page_index + 1)
                continue
            match = _RUNNING_ROMAN.match(text)
            if match is not None and _roman_value(match.group(1)) is not None:
                key = match.group(1).upper()
                chapters[key][_clean_toc_text(match.group(2))] += 1
                pages_seen.setdefault(key, page_index + 1)
                continue
            part = _RUNNING_PART_CZESC.match(text)
            if part:
                parts[f"czesc:{part.group(1).upper()}"][_clean_toc_text(part.group(2))] += 1
                continue
            part = _RUNNING_PART_KSIEGA.match(text)
            if part and part.group(1).casefold() in _PART_ORDINALS:
                parts[f"ksiega:{part.group(1).casefold()}"][_clean_toc_text(part.group(2))] += 1
    chapter_titles = {
        key: counter.most_common(1)[0][0]
        for key, counter in chapters.items()
        if len(pages) > 3 or sum(counter.values()) >= 2
    }
    part_titles = {
        key: counter.most_common(1)[0][0]
        for key, counter in parts.items()
        if len(pages) > 3 or sum(counter.values()) >= 2
    }
    chapter_pages = {key: page for key, page in pages_seen.items() if key in chapter_titles}
    return chapter_titles, part_titles, chapter_pages


def _part_block_titles(
    pages: list[tuple[object, list]],
    part_kind: str,
    titles: dict[str, str],
) -> dict[str, str]:
    """Take a part title from the short block printed right under a bare part heading."""
    for _, blocks in pages:
        for block_index, block in enumerate(blocks):
            if str(getattr(block, "label", "")).lower() in _FURNITURE_LABELS:
                continue
            text = re.sub(r"\s+", " ", _block_text(block)).strip()
            part = _part_match(text, part_kind)
            if part is None or part[2] or part[0] in titles:
                continue
            for follower in blocks[block_index + 1 : block_index + 3]:
                if str(getattr(follower, "label", "")).lower() in _FURNITURE_LABELS:
                    continue
                follow_text = re.sub(r"\s+", " ", _block_text(follower)).strip()
                if not follow_text or len(follow_text.split()) > 18:
                    continue
                if _toc_entry_key(follow_text) is not None or _SUBSECTION.match(follow_text):
                    continue
                if follow_text.endswith((".", "!", "?", ":")) and len(follow_text.split()) > 6:
                    continue
                titles[part[0]] = _clean_toc_text(follow_text)
                break
    return titles


def _infer_toc_profile(
    pages: list[tuple[object, list]] | None = None,
    entries: list[TocEntry] | None = None,
) -> TocProfile:
    """Infer part style, chapter numbering, subsection depth and titles from the document itself."""
    records = _heading_records(pages) if pages is not None else []
    texts = [text for _, text in records] or [entry.text.strip() for entry in entries or []]
    ksiega = sum(1 for text in texts if _part_match(text, "ksiega"))
    czesc = sum(1 for text in texts if _part_match(text, "czesc"))
    part_kind = "czesc" if czesc > ksiega else "ksiega" if ksiega else ""
    arabic = sum(1 for text in texts if _chapter_number(text, "arabic") is not None or _number_only(text, "arabic") is not None)
    roman = sum(1 for text in texts if _chapter_number(text, "roman") is not None or _number_only(text, "roman") is not None)
    if roman > arabic:
        chapter_kind = "roman"
    elif arabic:
        chapter_kind = "arabic"
    elif roman:
        chapter_kind = "roman"
    else:
        chapter_kind = ""
    max_level = 3 if sum(1 for text in texts if _SUBSECTION.match(text)) >= 2 else 2
    chapter_titles: dict[str, str] = {}
    chapter_pages: dict[str, int] = {}
    part_titles: dict[str, str] = {}
    if pages is not None:
        chapter_titles, part_titles, chapter_pages = _running_title_map(pages)
        if chapter_kind:
            for position, (page_number, text) in enumerate(records):
                key = _number_only(text, chapter_kind)
                if key is None:
                    continue
                for _, follower in records[position + 1 : position + 3]:
                    if _toc_entry_key(follower) is not None or _SUBSECTION.match(follower):
                        continue
                    candidate = _clean_toc_text(follower)
                    mapped = chapter_titles.get(key)
                    if mapped is not None and (
                        len(candidate) <= len(mapped) or _title_similarity(candidate, mapped) < 0.75
                    ):
                        break
                    chapter_titles[key] = candidate
                    chapter_pages.setdefault(key, page_number)
                    break
        if part_kind:
            part_titles = _part_block_titles(pages, part_kind, part_titles)
    return TocProfile(
        part_kind=part_kind,
        chapter_kind=chapter_kind,
        max_level=max_level,
        chapter_titles=chapter_titles,
        chapter_pages=chapter_pages,
        part_titles=part_titles,
    )


def _comparable(text: str) -> str:
    value = re.sub(r"[^\w\s]", " ", _normalized(text))
    return re.sub(r"\s+", " ", value).strip()


def _title_similarity(first: str, second: str) -> float:
    left = _comparable(first)
    right = _comparable(second)
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    if min(len(left), len(right)) >= 12 and (left in right or right in left):
        return 0.9
    left_tokens = set(left.split())
    right_tokens = set(right.split())
    union = left_tokens | right_tokens
    return len(left_tokens & right_tokens) / len(union) if union else 0.0


def _match_chapter_title(text: str, profile: TocProfile, seen: set[str]) -> str | None:
    target = _comparable(text)
    if not target:
        return None
    best: tuple[float, str] | None = None
    for key, title in (profile.chapter_titles or {}).items():
        if key in seen:
            continue
        score = _title_similarity(text, title)
        if score >= 0.7 and (best is None or score > best[0]):
            best = (score, key)
    return best[1] if best else None


def _unify_toc(entries: list[TocEntry], profile: TocProfile | None = None) -> list[TocEntry]:
    """Rename and re-level TOC entries according to the document's inferred conventions."""
    if profile is None:
        profile = _infer_toc_profile(entries=entries)
    if not profile.structured:
        return entries

    unified: list[tuple[TocEntry, int]] = []
    seen_parts: set[str] = set()
    seen_chapters: set[str] = set()
    seen_in_part: set[str] = set()
    pending: tuple[str, str, TocEntry] | None = None
    order = 0

    def emit(entry: TocEntry) -> None:
        nonlocal order
        unified.append((entry, order))
        order += 1

    def emit_part(key: str, base: str, title: str, source: TocEntry) -> None:
        nonlocal seen_in_part
        text = _format_part(profile.part_kind, base, title or (profile.part_titles or {}).get(key, ""))
        marker = _normalized(text)
        if marker in seen_parts:
            return
        seen_parts.add(marker)
        seen_in_part = set()
        emit(TocEntry(1, text, source.anchor, source.page))

    def flush_pending(title: str = "") -> None:
        nonlocal pending
        if pending is None:
            return
        key, base, source = pending
        pending = None
        emit_part(key, base, title, source)

    for position, entry in enumerate(entries):
        text = entry.text.strip()
        if not text:
            continue
        part = _part_match(text, profile.part_kind) if profile.part_kind else None
        if part is not None:
            flush_pending()
            key, base, inline = part
            title = inline or (profile.part_titles or {}).get(key, "")
            if title:
                emit_part(key, base, title, entry)
            else:
                pending = (key, base, entry)
            continue
        if pending is not None:
            following = _toc_entry_key(text)
            if len(text.split()) <= 6 and following is None:
                flush_pending(text)
            else:
                flush_pending()
        if _INDEX_HEADING.match(text):
            emit(TocEntry(1, text, entry.anchor, entry.page))
            continue
        if _SUBSECTION.match(text):
            if profile.max_level >= 3 and seen_chapters:
                emit(TocEntry(3, text, entry.anchor, entry.page))
            continue
        number = _chapter_number(text, profile.chapter_kind) if profile.chapter_kind else None
        if number is not None:
            if number in seen_in_part:
                continue
            mapped = (profile.chapter_titles or {}).get(number)
            inline = _clean_toc_text(_strip_byline(_strip_chapter_prefix(text, profile.chapter_kind)))
            if mapped is not None:
                if _title_similarity(inline, mapped) < 0.55:
                    continue
                title = mapped
            elif entry.level > 2:
                continue
            else:
                title = inline
            seen_in_part.add(number)
            seen_chapters.add(number)
            emit(TocEntry(2, _format_chapter(profile.chapter_kind, number, title), entry.anchor, entry.page))
            continue
        number = _number_only(text, profile.chapter_kind) if profile.chapter_kind else None
        if number is not None:
            if number in seen_in_part:
                continue
            title = (profile.chapter_titles or {}).get(number, "")
            if not title:
                for follower in entries[position + 1 : position + 3]:
                    follow_text = follower.text.strip()
                    if _toc_entry_key(follow_text) is not None or _SUBSECTION.match(follow_text):
                        continue
                    title = _clean_toc_text(follow_text)
                    break
            seen_in_part.add(number)
            seen_chapters.add(number)
            emit(TocEntry(2, _format_chapter(profile.chapter_kind, number, title), entry.anchor, entry.page))
            continue
        if not profile.chapter_kind or not profile.chapter_titles:
            continue
        if len(text.split()) < 2 or not text.isupper():
            continue
        key = _match_chapter_title(text, profile, seen_in_part)
        if key is not None:
            seen_in_part.add(key)
            seen_chapters.add(key)
            emit(TocEntry(2, _format_chapter(profile.chapter_kind, key, profile.chapter_titles[key]), entry.anchor, entry.page))
    flush_pending()
    for key, title in (profile.chapter_titles or {}).items():
        if key in seen_chapters or key not in (profile.chapter_pages or {}):
            continue
        seen_chapters.add(key)
        emit(TocEntry(2, _format_chapter(profile.chapter_kind, key, title), "", profile.chapter_pages[key]))
    unified.sort(key=lambda item: (item[0].page is None, item[0].page or 0, item[1]))
    return [entry for entry, _ in unified]


def _heading_is_number(text: str) -> bool:
    match = _NUMBER_ONLY.match(text)
    if match is not None:
        return True
    match = _ROMAN_ONLY.match(text)
    return bool(match is not None and _roman_value(match.group(1)) is not None)


def _dedupe_headings(entries: list[TocEntry]) -> list[TocEntry]:
    unique: list[TocEntry] = []
    seen: set[str] = set()
    for entry in entries:
        key = _normalized(entry.text)
        if key in seen:
            continue
        seen.add(key)
        unique.append(entry)
    return unique


def _process_block_headings(
    pages: list[tuple[object, list]],
    anchor_prefix: str = "",
    validator=None,
) -> list[TocEntry]:
    return _dedupe_headings(_collect_block_headings(pages, anchor_prefix, validator))


def _collect_block_headings(
    pages: list[tuple[object, list]],
    anchor_prefix: str = "",
    validator=None,
    progress: FlowProgress | None = None,
    should_pause: Callable[[], bool] | None = None,
) -> list[TocEntry]:
    """Return every heading in reading order, keeping duplicates (needed for PDF-outline matching).

    When an editor model is available it gets the last word on which blocks are
    headings and at which level; anything it omits becomes a regular paragraph.
    """

    entries: list[TocEntry] = []
    serial = 0
    for page_index, (_, blocks) in enumerate(pages):
        _check_pause(should_pause)
        if progress:
            progress("Redaguję nagłówki", page_index + 1, len(pages))
        soups: list[tuple[object, object]] = []
        candidates: list[tuple[TocEntry, object]] = []
        for block in blocks:
            html = str(getattr(block, "html", "") or "").strip()
            if not html:
                continue
            soup = BeautifulSoup(html, "html.parser")
            label = str(getattr(block, "label", ""))
            if label.lower() in _FURNITURE_LABELS:
                for heading in soup.find_all(_HEADING_TAG):
                    heading.name = "p"
                soups.append((block, soup))
                continue
            headings = soup.find_all(_HEADING_TAG)
            text = _block_text(block)
            if not headings and label.lower() in {"title", "sectionheader", "heading", "section"} and text:
                if not (_heading_is_number(text) and label.lower() in {"title", "sectionheader", "heading", "section"}) and not _heading_is_plausible(text, block):
                    soups.append((block, soup))
                    continue
                level = _heading_level(label, text)
                wrapper = soup.new_tag(f"h{level}")
                paragraph = soup.find("p")
                if paragraph is not None and len(soup.find_all("p")) == 1 and not soup.find(["table", "ul", "ol", "div"]):
                    for child in list(paragraph.contents):
                        wrapper.append(child.extract())
                    paragraph.decompose()
                else:
                    for child in list(soup.contents):
                        wrapper.append(child.extract())
                soup.append(wrapper)
                headings = [wrapper]
            for heading in headings:
                heading_text = heading.get_text(" ", strip=True)
                if not heading_text:
                    continue
                if not (_heading_is_number(heading_text) and label.lower() in {"title", "sectionheader", "heading", "section"}) and not _heading_is_plausible(heading_text):
                    replacement = soup.new_tag("p")
                    for child in list(heading.contents):
                        replacement.append(child.extract())
                    heading.replace_with(replacement)
                    continue
                level = _heading_level(label, heading_text, int(heading.name[1]))
                if entries and level > entries[-1].level + 1:
                    level = entries[-1].level + 1
                heading.name = f"h{level}"
                anchor = f"{anchor_prefix}flow-{serial}"
                serial += 1
                heading["id"] = anchor
                entry = TocEntry(level, heading_text, anchor, page_index + 1)
                entries.append(entry)
                candidates.append((entry, heading))
            soups.append((block, soup))
        if validator is not None and candidates:
            levels = validator.headings(
                [{"id": index, "text": entry.text} for index, (entry, _) in enumerate(candidates)]
            )
            if levels is not None:
                kept: list[TocEntry] = []
                for index, (entry, heading) in enumerate(candidates):
                    raw_level = levels.get(index)
                    if raw_level is None:
                        heading.name = "p"
                        heading.attrs.pop("id", None)
                        entries[:] = [item for item in entries if item is not entry]
                        continue
                    try:
                        level = max(1, min(6, int(raw_level)))
                    except (TypeError, ValueError):
                        level = entry.level
                    heading.name = f"h{level}"
                    kept.append(TocEntry(level, entry.text, entry.anchor, entry.page))
                if kept:
                    replaced = {entry.anchor: entry for entry in kept}
                    entries = [replaced.get(entry.anchor, entry) for entry in entries]
        for block, soup in soups:
            block.html = str(soup)
    return entries


def _apply_toc_headings(document: ExportDocument, entries: list[TocEntry], *, force: bool = False) -> None:
    if not force and not any(_PART_LINE.match(entry.text.strip()) for entry in entries):
        return
    by_anchor = {entry.anchor: entry for entry in entries if entry.anchor}
    if document.markdown_pages is not None:
        for page_index, page in enumerate(document.markdown_pages):
            lines = []
            for line in page.splitlines():
                match = re.match(r"^(#{1,6})\s+(.+?)\s*\{#([^}]+)\}\s*$", line)
                if not match:
                    lines.append(line)
                    continue
                anchor = match.group(3)
                entry = by_anchor.get(anchor)
                if entry is not None:
                    lines.append(f"{'#' * entry.level} {entry.text} {{#{anchor}}}")
                elif len(match.group(1)) <= 2:
                    lines.append(f"### {match.group(2)} {{#{anchor}}}")
                else:
                    lines.append(line)
            document.markdown_pages[page_index] = "\n".join(lines)
        return
    for _, blocks in document.pages:
        for block in blocks:
            html = str(getattr(block, "html", "") or "").strip()
            if not html:
                continue
            soup = BeautifulSoup(html, "html.parser")
            changed = False
            for heading in soup.find_all(_HEADING_TAG):
                anchor = str(heading.get("id", "") or "")
                entry = by_anchor.get(anchor)
                if entry is not None:
                    heading.name = f"h{entry.level}"
                    heading.string = entry.text
                    changed = True
                elif heading.name in {"h1", "h2"}:
                    heading.name = "h3"
                    changed = True
            if changed:
                block.html = str(soup)


def _insert_heading(document: ExportDocument, level: int, text: str, anchor: str, page: int | None) -> None:
    heading = f"{'#' * level} {text} {{#{anchor}}}"
    if document.markdown_pages is not None:
        if not document.markdown_pages:
            return
        index = min(max((page or 1) - 1, 0), len(document.markdown_pages) - 1)
        existing = document.markdown_pages[index]
        document.markdown_pages[index] = heading + ("\n\n" + existing if existing.strip() else "")
        return
    if not document.pages:
        return
    index = min(max((page or 1) - 1, 0), len(document.pages) - 1)
    document.pages[index][1].insert(
        0,
        SimpleNamespace(
            label="SectionHeader",
            html=f'<h{level} id="{anchor}">{html.escape(text)}</h{level}>',
            reading_order=-1,
            bbox=[0.0, 0.0, 0.0, 0.0],
            polygon=[[0.0, 0.0], [0.0, 0.0], [0.0, 0.0], [0.0, 0.0]],
            skipped=False,
            error=False,
        ),
    )


def _heading_match_score(candidate: str, key: tuple[str, ...] | None, target: str) -> int:
    candidate_key = _toc_entry_key(candidate)
    candidate_title = _comparable(_strip_entry_prefix(candidate, candidate_key))
    exact = bool(target) and candidate_title == target
    if key is not None and candidate_key == key:
        # Same numbering is not enough: "III. Wolperting" must not match "III. Miedziana Dziewica".
        return 100 if exact else 80
    if not target or not candidate_title:
        return 0
    if exact:
        return 90
    if min(len(candidate_title), len(target)) >= 12 and (candidate_title in target or target in candidate_title):
        return 85
    tokens = set(target.split())
    other = set(candidate_title.split())
    union = tokens | other
    score = len(tokens & other) / len(union) if union else 0.0
    return 60 + int(score * 20) if score >= 0.7 else 0


def _apply_pdf_toc(
    document: ExportDocument,
    entries: list[TocEntry],
    anchor_prefix: str = "",
    headings: list[TocEntry] | None = None,
) -> list[TocEntry]:
    """Use an embedded PDF outline verbatim, anchoring each entry to a body heading."""
    if headings is None:
        if document.markdown_pages is not None:
            headings = _process_markdown_headings(document.markdown_pages, anchor_prefix)
        else:
            headings = _collect_block_headings(document.pages, anchor_prefix)
    used: set[str] = set()
    result: list[TocEntry] = []
    for position, entry in enumerate(entries):
        text = _clean_toc_text(entry.text)
        key = _toc_entry_key(text)
        target = _comparable(_strip_entry_prefix(text, key))
        best: TocEntry | None = None
        best_score = 0
        best_distance = 0
        for heading in headings:
            if not heading.anchor or heading.anchor in used:
                continue
            score = _heading_match_score(heading.text, key, target)
            if score <= 0:
                continue
            distance = 0
            if entry.page and heading.page:
                distance = abs(heading.page - entry.page)
                score -= min(distance, 100)
            if score > best_score or (score == best_score and best is not None and distance < best_distance):
                best, best_score, best_distance = heading, score, distance
        if best is not None and best_score >= 50:
            used.add(best.anchor)
            anchor = best.anchor
        else:
            anchor = f"{anchor_prefix}pdf-{position}"
            _insert_heading(document, entry.level, text, anchor, entry.page)
        page = best.page if best is not None and best.page is not None else entry.page
        result.append(TocEntry(entry.level, text, anchor, page))
    return result


def _ensure_toc_anchors(document: ExportDocument, entries: list[TocEntry], anchor_prefix: str = "") -> list[TocEntry]:
    filled: list[TocEntry] = []
    for position, entry in enumerate(entries):
        if entry.anchor:
            filled.append(entry)
            continue
        anchor = f"{anchor_prefix}toc-{position}"
        _insert_heading(document, entry.level, entry.text, anchor, entry.page)
        filled.append(TocEntry(entry.level, entry.text, anchor, entry.page))
    return filled


def _process_markdown_headings(pages: list[str], anchor_prefix: str = "") -> list[TocEntry]:
    entries: list[TocEntry] = []
    seen: set[str] = set()
    serial = 0
    fenced = False
    for page_index, page in enumerate(pages):
        lines = page.splitlines()
        for line_index, line in enumerate(lines):
            stripped = line.strip()
            if stripped.startswith("```"):
                fenced = not fenced
                continue
            if fenced:
                continue
            match = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
            if not match:
                continue
            text = re.sub(r"\s*\{#[^}]+\}\s*$", "", match.group(2)).strip()
            if not text:
                continue
            if not _heading_is_plausible(text):
                lines[line_index] = text
                continue
            key = _normalized(text)
            if key in seen:
                lines[line_index] = text
                continue
            seen.add(key)
            level = _heading_level("", text, len(match.group(1)))
            if entries and level > entries[-1].level + 1:
                level = entries[-1].level + 1
            anchor = f"{anchor_prefix}flow-{serial}"
            serial += 1
            lines[line_index] = f"{'#' * level} {text} {{#{anchor}}}"
            entries.append(TocEntry(level, text, anchor, page_index + 1))
        pages[page_index] = "\n".join(lines).strip()
    return entries


_XY_GAP_RATIO = 0.015
_XY_MIN_GAP = 6.0
_XY_MIN_COVERAGE = 0.55
_XY_SPANNING_WIDTH = 1.25
_XY_SPANNING_PAGE_SHARE = 0.6
_XY_COLUMN_PRIORITY = 1.15
_XY_MAX_DEPTH = 12


def _xy_gaps(intervals: list[tuple[float, float]]) -> list[tuple[float, float, float]]:
    merged: list[list[float]] = []
    for start, stop in sorted(intervals):
        if merged and start <= merged[-1][1] + 0.5:
            merged[-1][1] = max(merged[-1][1], stop)
        else:
            merged.append([start, stop])
    return [
        (merged[index][1], merged[index + 1][0], merged[index + 1][0] - merged[index][1])
        for index in range(len(merged) - 1)
    ]


def _xy_cuts(items: list[int], boxes: list[list[float]], median_width: float) -> list[tuple]:
    min_gap = max(_XY_MIN_GAP, _XY_GAP_RATIO * median_width)
    top = min(boxes[index][1] for index in items)
    bottom = max(boxes[index][3] for index in items)
    left = min(boxes[index][0] for index in items)
    right = max(boxes[index][2] for index in items)
    height = max(1.0, bottom - top)
    width = max(1.0, right - left)
    found = []
    for start, stop, gap in _xy_gaps([(boxes[index][0], boxes[index][2]) for index in items]):
        if gap < min_gap:
            continue
        first = [index for index in items if boxes[index][2] <= start + 0.5]
        second = [index for index in items if boxes[index][0] >= stop - 0.5]
        if not first or not second:
            continue
        span_first = max(boxes[index][3] for index in first) - min(boxes[index][1] for index in first)
        span_second = max(boxes[index][3] for index in second) - min(boxes[index][1] for index in second)
        share = min(1.0, min(span_first, span_second) / height)
        if share >= _XY_MIN_COVERAGE:
            found.append((gap * share, "x", start, stop, first, second))
    for start, stop, gap in _xy_gaps([(boxes[index][1], boxes[index][3]) for index in items]):
        if gap < min_gap:
            continue
        first = [index for index in items if boxes[index][3] <= start + 0.5]
        second = [index for index in items if boxes[index][1] >= stop - 0.5]
        if not first or not second:
            continue
        span_first = max(boxes[index][2] for index in first) - min(boxes[index][0] for index in first)
        span_second = max(boxes[index][2] for index in second) - min(boxes[index][0] for index in second)
        share = min(1.0, min(span_first, span_second) / width)
        if share >= _XY_MIN_COVERAGE:
            found.append((gap * share, "y", start, stop, first, second))
    return found


def _spatial_order(blocks: list, size: tuple[int, int] | None) -> list[int] | None:
    """Recursive XY-cut: newspapers and multi-column pages read region by region."""

    if not size or len(blocks) < 4:
        return None
    boxes = [_bbox(block) for block in blocks]
    texts = [_block_text(block).strip() for block in blocks]
    labels = [str(getattr(block, "label", "")).lower() for block in blocks]
    widths = sorted(
        box[2] - box[0]
        for index, box in enumerate(boxes)
        if texts[index] and labels[index] not in _FURNITURE_LABELS
    )
    if len(widths) < 3:
        return None
    median_width = widths[len(widths) // 2]
    # A narrow sidebar makes the median block width small, so the main column
    # would look "spanning". Only a block wider than most of the page may glue
    # columns together; anything narrower stays a candidate for a column cut.
    spanning_limit = max(_XY_SPANNING_WIDTH * median_width, _XY_SPANNING_PAGE_SHARE * size[0])

    def by_position(items: list[int]) -> list[int]:
        return sorted(items, key=lambda index: (boxes[index][1], boxes[index][0]))

    def cut(items: list[int], depth: int) -> list[int]:
        if len(items) <= 1 or depth > _XY_MAX_DEPTH:
            return by_position(items)
        content = [
            index
            for index in items
            if texts[index] and labels[index] not in _FURNITURE_LABELS
        ]
        cuttable = [
            index for index in content if boxes[index][2] - boxes[index][0] <= spanning_limit
        ]
        spanning = [index for index in items if index not in cuttable]
        if len(cuttable) < 2:
            return by_position(items)
        candidates = _xy_cuts(cuttable, boxes, median_width)
        if not candidates:
            return by_position(items)
        # Column cuts are the common case; a horizontal cut must be clearly
        # stronger before it wins, otherwise sidebars interleave with the body.
        candidates.sort(
            key=lambda item: (
                -(item[0] * (_XY_COLUMN_PRIORITY if item[1] == "x" else 1.0)),
                item[1] != "x",
            )
        )
        _, axis, start, stop, first, second = candidates[0]
        glue: list[int] = []
        for index in spanning:
            box = boxes[index]
            if axis == "x":
                if box[2] <= start + 0.5:
                    first.append(index)
                elif box[0] >= stop - 0.5:
                    second.append(index)
                else:
                    glue.append(index)
            else:
                if box[3] <= start + 0.5:
                    first.append(index)
                elif box[1] >= stop - 0.5:
                    second.append(index)
                else:
                    glue.append(index)
        first_order = cut(first, depth + 1)
        second_order = cut(second, depth + 1)
        pending = by_position(glue)
        result: list[int] = []
        for order in (first_order, second_order):
            if not order:
                continue
            top = min(boxes[index][1] for index in order)
            while pending and boxes[pending[0]][1] <= top:
                result.append(pending.pop(0))
            result.extend(order)
        result.extend(pending)
        return result

    root_items = list(range(len(blocks)))
    content = [index for index in root_items if texts[index] and labels[index] not in _FURNITURE_LABELS]
    cuttable = [
        index for index in content if boxes[index][2] - boxes[index][0] <= spanning_limit
    ]
    if len(cuttable) < 2 or not _xy_cuts(cuttable, boxes, median_width):
        return None
    return cut(root_items, 0)


def _order_is_uncertain(blocks: list, size: tuple[int, int] | None) -> bool:
    if not size or len(blocks) < 6:
        return False
    current = sorted(range(len(blocks)), key=lambda index: getattr(blocks[index], "reading_order", index))
    by_position = sorted(range(len(blocks)), key=lambda index: (_bbox(blocks[index])[1], _bbox(blocks[index])[0]))
    rank = {block_index: position for position, block_index in enumerate(by_position)}
    deviation = sum(abs(position - rank[block_index]) for position, block_index in enumerate(current))
    return deviation > len(blocks) * 1.5


def _order_metrics(order: list[int], boxes: list[list[float]], gap: tuple[float, float, float] | None) -> tuple[int, float]:
    """Column changes and total upward travel for one reading order."""
    if gap is None:
        sides: list[int] = []
    else:
        start, stop, _ = gap
        sides = []
        for index in order:
            if boxes[index][2] <= start + 0.5:
                sides.append(0)
            elif boxes[index][0] >= stop - 0.5:
                sides.append(1)
    transitions = sum(1 for first, second in zip(sides, sides[1:]) if first != second)
    backward = sum(
        max(0.0, boxes[order[index]][1] - boxes[order[index + 1]][1])
        for index in range(len(order) - 1)
    )
    return transitions, backward


def _dominant_column_gap(blocks: list, boxes: list[list[float]]) -> tuple[float, float, float] | None:
    """Widest vertical gutter between content blocks, if it is a real column gap."""
    content = [
        index
        for index, block in enumerate(blocks)
        if _block_text(block).strip()
        and str(getattr(block, "label", "")).lower() not in _FURNITURE_LABELS
    ]
    if len(content) < 2:
        return None
    widths = sorted(boxes[index][2] - boxes[index][0] for index in content)
    min_gap = max(_XY_MIN_GAP, _XY_GAP_RATIO * widths[len(widths) // 2])
    gaps = _xy_gaps([(boxes[index][0], boxes[index][2]) for index in content])
    if not gaps:
        return None
    best = max(gaps, key=lambda item: item[2])
    return best if best[2] >= min_gap else None


def _reorder_pages(
    pages: list[tuple[object, list]],
    validator,
    report: FlowReport,
    progress: FlowProgress | None,
    should_pause: Callable[[], bool] | None = None,
    page_offset: int = 0,
    page_total: int | None = None,
) -> None:
    total = page_total or len(pages)
    for page_index, (image, blocks) in enumerate(pages):
        _check_pause(should_pause)
        if progress:
            progress("Porządkuję kolejność bloków", page_offset + page_index + 1, total)
        current = sorted(range(len(blocks)), key=lambda index: getattr(blocks[index], "reading_order", index))
        size = _page_size(image, blocks)
        spatial = _spatial_order(blocks, size)
        if spatial is None:
            if validator is None or not _order_is_uncertain(blocks, size):
                continue
            fallback = None
        else:
            if spatial == current:
                continue
            # XY-cut must not make a page that already reads column by column
            # worse. Only accept it when it reduces column switching, or keeps
            # the same switching but travels less upwards.
            boxes = [_bbox(block) for block in blocks]
            gap = _dominant_column_gap(blocks, boxes)
            current_metrics = _order_metrics(current, boxes, gap)
            spatial_metrics = _order_metrics(spatial, boxes, gap)
            if not (
                spatial_metrics[0] < current_metrics[0]
                or (spatial_metrics[0] == current_metrics[0] and spatial_metrics[1] < current_metrics[1])
            ):
                continue
            fallback = spatial
        order = validator.order_page(page_offset + page_index + 1, blocks, size) if validator else None
        if validator:
            report.model_requests += validator.request_count
            validator.request_count = 0
        if order is None or sorted(order) != list(range(len(blocks))):
            order = fallback
        if order is None or order == current:
            continue
        reordered = [copy.copy(blocks[index]) for index in order]
        for reading_order, block in enumerate(reordered):
            block.reading_order = reading_order
        pages[page_index] = (image, reordered)
        report.pages_reordered += 1


def _merge_html(left: str, right: str) -> str:
    left_soup = BeautifulSoup(left, "html.parser")
    right_soup = BeautifulSoup(right, "html.parser")
    left_paragraph = left_soup.find("p")
    right_paragraph = right_soup.find("p")
    if left_paragraph is not None and right_paragraph is not None and len(left_soup.find_all("p")) == len(right_soup.find_all("p")) == 1:
        separator = "" if left_paragraph.get_text(" ", strip=True).endswith("-") else " "
        if separator:
            left_paragraph.append(NavigableString(separator))
        for child in list(right_paragraph.contents):
            left_paragraph.append(child)
        return str(left_soup)
    separator = "" if left_soup.get_text(" ", strip=True).endswith("-") else " "
    return f"{left_soup}{separator}{right_soup}"


def _merge_blocks(
    pages: list[tuple[object, list]],
    validator,
    report: FlowReport,
    progress: FlowProgress | None,
    should_pause: Callable[[], bool] | None = None,
) -> None:
    candidates: list[tuple[int, int, int, int]] = []
    for page_index, (_, blocks) in enumerate(pages):
        _check_pause(should_pause)
        for block_index in range(len(blocks) - 1):
            left, right = blocks[block_index : block_index + 2]
            if _is_image(left) or _is_image(right):
                continue
            if str(getattr(left, "label", "")).lower().rstrip("+") not in _MERGE_LABELS or str(getattr(right, "label", "")).lower().rstrip("+") not in _MERGE_LABELS:
                continue
            left_text = _block_text(left).strip()
            right_text = _block_text(right).strip()
            if (
                left_text
                and right_text
                and not _PAGE_NUMBER.fullmatch(left_text)
                and not _is_structural_block(left)
                and not _is_structural_block(right)
                and (
                    (left_text.endswith("-") and right_text[:1].islower())
                    or (not _TERMINAL.search(left_text) and right_text[:1].islower())
                )
            ):
                candidates.append((page_index, block_index, page_index, block_index + 1))
        if page_index + 1 < len(pages):
            left_page = pages[page_index][1]
            right_page = pages[page_index + 1][1]
            if left_page and right_page:
                left, right = left_page[-1], right_page[0]
                left_text = _block_text(left)
                right_text = _block_text(right)
                if (
                    not _is_image(left)
                    and not _is_image(right)
                    and str(getattr(left, "label", "")).lower().rstrip("+") in _MERGE_LABELS
                    and str(getattr(right, "label", "")).lower().rstrip("+") in _MERGE_LABELS
                    and not _is_structural_block(left)
                    and not _is_structural_block(right)
                    and not _PAGE_NUMBER.fullmatch(left_text)
                    and not _TERMINAL.search(left_text)
                    and right_text[:1].islower()
                ):
                    candidates.append((page_index, len(left_page) - 1, page_index + 1, 0))
    if not candidates:
        return
    if progress:
        progress("Łączę fragmenty zdań", 0, len(candidates))
    selected = set(range(len(candidates)))
    if validator:
        selected = validator.merge_pairs(candidates, pages)
        report.model_requests += validator.request_count
        validator.request_count = 0
        if validator.last_error:
            selected = set(range(len(candidates)))
    for candidate_index in sorted(selected, reverse=True):
        _check_pause(should_pause)
        left_page, left_index, right_page, right_index = candidates[candidate_index]
        left = pages[left_page][1][left_index]
        right = pages[right_page][1][right_index]
        left.html = _merge_html(str(left.html), str(right.html))
        del pages[right_page][1][right_index]
        report.blocks_merged += 1
        if progress:
            progress("Łączę fragmenty zdań", report.blocks_merged, len(candidates))


def _merge_markdown_pages(pages: list[str]) -> int:
    merged = 0
    index = 0
    while index + 1 < len(pages):
        left = pages[index].strip()
        right = pages[index + 1].strip()
        if not left or not right:
            index += 1
            continue
        left_paragraph = left.rsplit("\n\n", 1)[-1]
        right_paragraph, separator, rest = right.partition("\n\n")
        if (
            _TERMINAL.search(left_paragraph)
            or _PAGE_NUMBER.fullmatch(left_paragraph.strip())
            or not right_paragraph[:1].islower()
            or _is_structural_text(left_paragraph)
            or _is_structural_text(right_paragraph)
        ):
            index += 1
            continue
        joiner = "" if left_paragraph.endswith("-") else " "
        pages[index] = f"{left}{joiner}{right_paragraph}"
        if separator and rest.strip():
            pages[index + 1] = rest.strip()
            index += 1
        else:
            del pages[index + 1]
        merged += 1
    return merged


def _table_cells(line: str) -> list[str]:
    value = line.strip()
    if value.startswith("|"):
        value = value[1:]
    if value.endswith("|"):
        value = value[:-1]
    return [cell.strip() for cell in value.split("|")]


def _table_header_key(line: str) -> tuple[str, ...]:
    return tuple(_normalized(_plain_text(cell)) for cell in _table_cells(line))


def _table_shape(line: str) -> tuple[str, ...]:
    shape = []
    for cell in _table_cells(line):
        left = cell.startswith(":")
        right = cell.endswith(":")
        shape.append("both" if left and right else "left" if left else "right" if right else "plain")
    return tuple(shape)


def _markdown_table_start(lines: list[str]) -> dict | None:
    index = 0
    while index < len(lines) and not lines[index].strip():
        index += 1
    cue_index = None
    if index < len(lines) and _is_continuation_cue(lines[index]):
        cue_index = index
        index += 1
        while index < len(lines) and not lines[index].strip():
            index += 1
    if index + 1 >= len(lines) or not _TABLE_ROW.match(lines[index]) or not _TABLE_DELIMITER.match(lines[index + 1]):
        return None
    end = index + 2
    while end < len(lines) and _TABLE_ROW.match(lines[end]):
        end += 1
    if end == index + 2:
        return None
    header = _table_header_key(lines[index])
    return {
        "cue_index": cue_index,
        "start": index,
        "end": end,
        "header": header,
        "columns": len(header),
        "shape": _table_shape(lines[index + 1]),
        "rows": lines[index + 2 : end],
    }


def _markdown_table_end(lines: list[str]) -> dict | None:
    end = len(lines)
    while end > 0 and not lines[end - 1].strip():
        end -= 1
    if end == 0 or not _TABLE_ROW.match(lines[end - 1]):
        return None
    start = end - 1
    while start > 0 and _TABLE_ROW.match(lines[start - 1]):
        start -= 1
    if start + 2 >= end or not _TABLE_DELIMITER.match(lines[start + 1]):
        return None
    header = _table_header_key(lines[start])
    return {
        "start": start,
        "end": end,
        "header": header,
        "columns": len(header),
        "shape": _table_shape(lines[start + 1]),
        "rows": lines[start + 2 : end],
    }


def _compatible_markdown_tables(first: dict, second: dict) -> bool:
    if not first["columns"] or first["columns"] != second["columns"]:
        return False
    if first["header"] == second["header"]:
        return True
    return second["cue_index"] is not None and first["shape"] == second["shape"]


def _merge_continued_markdown_tables(pages: list[str]) -> int:
    merged = 0
    table_page = None
    for index, page in enumerate(pages):
        lines = page.splitlines()
        continuation = _markdown_table_start(lines)
        if continuation is not None and table_page is not None and table_page < index:
            previous_lines = pages[table_page].splitlines()
            previous = _markdown_table_end(previous_lines)
            if previous is not None and _compatible_markdown_tables(previous, continuation):
                previous_lines[previous["end"] : previous["end"]] = continuation["rows"]
                pages[table_page] = "\n".join(previous_lines).strip("\n")
                remove_start = (
                    continuation["cue_index"]
                    if continuation["cue_index"] is not None
                    else continuation["start"]
                )
                remaining = lines[:remove_start] + lines[continuation["end"] :]
                pages[index] = "\n".join(remaining).strip("\n")
                merged += 1
                if any(line.strip() for line in remaining):
                    table_page = None
                continue
        table_page = index if _markdown_table_end(lines) is not None else None
    return merged


def _table_element(html: str) -> dict | None:
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table")
    if table is None:
        return None
    rows = [row for row in table.find_all("tr") if row.find_parent("table") is table]
    if not rows:
        return None
    cells = rows[0].find_all(["th", "td"], recursive=False)
    if not cells:
        return None
    header = tuple(_normalized(cell.get_text(" ", strip=True)) for cell in cells)
    columns = sum(int(cell.get("colspan", 1) or 1) for cell in cells)
    shape = tuple((cell.name, str(cell.get("colspan", 1))) for cell in cells)
    data = [
        row
        for row in rows[1:]
        if row.find_parent("thead") is None and row is not rows[0]
    ]
    return {
        "table": table,
        "rows": rows,
        "header": header,
        "columns": columns,
        "shape": shape,
        "data": data,
    }


def _is_table_block(block) -> bool:
    if _is_image(block):
        return False
    label = str(getattr(block, "label", "")).lower().rstrip("+")
    html = str(getattr(block, "html", "") or "")
    return label in _TABLE_LABELS or "<table" in html.lower()


def _is_structural_block(block) -> bool:
    if _is_table_block(block):
        return True
    label = str(getattr(block, "label", "")).lower().rstrip("+")
    if label in {"listgroup", "list"}:
        return True
    html = str(getattr(block, "html", "") or "")
    if BeautifulSoup(html, "html.parser").find(["ul", "ol"]):
        return True
    return _is_structural_text(_block_text(block))


def _compatible_html_tables(first: dict, second: dict, cue: object | None) -> bool:
    if not first["columns"] or first["columns"] != second["columns"]:
        return False
    if first["header"] == second["header"]:
        return True
    return cue is not None and first["shape"] == second["shape"]


def _merge_table_html(first_html: str, second_html: str) -> str:
    first_soup = BeautifulSoup(first_html, "html.parser")
    second_soup = BeautifulSoup(second_html, "html.parser")
    first_table = first_soup.find("table")
    second_table = second_soup.find("table")
    if first_table is None or second_table is None:
        return first_html
    second_rows = [row for row in second_table.find_all("tr") if row.find_parent("table") is second_table]
    if not second_rows:
        return first_html
    data = [
        row
        for row in second_rows
        if row.find_parent("thead") is None and row is not second_rows[0]
    ]
    target = first_table.find("tbody") or first_table
    for row in data:
        target.append(row.extract())
    return str(first_soup)


def _merge_continued_table_blocks(pages: list[tuple[object, list]]) -> int:
    merged = 0
    last_table = None
    for page_index, (_, blocks) in enumerate(pages):
        if not blocks:
            continue
        start = 0
        cue = None
        if not _is_table_block(blocks[0]) and _is_continuation_cue(_block_text(blocks[0])):
            cue = blocks[0]
            start = 1
        table_block = blocks[start] if start < len(blocks) and _is_table_block(blocks[start]) else None
        if table_block is not None and last_table is not None:
            first_block = pages[last_table[0]][1][last_table[1]]
            first = _table_element(str(getattr(first_block, "html", "") or ""))
            second = _table_element(str(getattr(table_block, "html", "") or ""))
            if first is not None and second is not None and _compatible_html_tables(first, second, cue):
                first_block.html = _merge_table_html(str(first_block.html), str(table_block.html))
                del blocks[start]
                if cue is not None:
                    del blocks[0]
                merged += 1
                if blocks:
                    last_table = None
                continue
        if blocks and _is_table_block(blocks[-1]):
            last_table = (page_index, len(blocks) - 1)
        else:
            last_table = None
    return merged


def _plain_list_lines(block) -> list[str] | None:
    if _is_image(block):
        return None
    html = str(getattr(block, "html", "") or "").strip()
    if not html:
        return None
    soup = BeautifulSoup(html, "html.parser")
    if soup.find(["ul", "ol"]):
        return None
    if soup.find("math"):
        # markdownify drops <math>; a list rewrite would silently lose formulas.
        return None
    text = markdownify(html, heading_style="ATX", bullets="-")
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    return lines if lines and all(is_list_line(line) for line in lines) else None


def _group_has_geometry_levels(page_index: int, group: list[tuple[int, list[str]]], pages: list[tuple[object, list]]) -> bool:
    if len(group) < 2:
        return False
    blocks = pages[page_index][1]
    size = _page_size(pages[page_index][0], blocks)
    tolerance = max(6.0, float(size[0] if size else 0) * 0.015)
    lefts = [_bbox(blocks[block_index])[0] for block_index, _ in group]
    return max(lefts) - min(lefts) > tolerance


def _resolve_block_lists(
    pages: list[tuple[object, list]],
    validator,
    report: FlowReport,
    progress: FlowProgress | None = None,
    should_pause: Callable[[], bool] | None = None,
    page_offset: int = 0,
    page_total: int | None = None,
) -> int:
    candidates = []
    total = page_total or len(pages)
    for page_index, (_, blocks) in enumerate(pages):
        _check_pause(should_pause)
        if progress:
            progress("Redaguję listy", page_offset + page_index + 1, total)
        index = 0
        while index < len(blocks):
            lines = _plain_list_lines(blocks[index])
            if lines is None:
                index += 1
                continue
            group = [(index, lines)]
            index += 1
            while index < len(blocks):
                more = _plain_list_lines(blocks[index])
                if more is None:
                    break
                group.append((index, more))
                index += 1
            all_lines = [line for _, lines in group for line in lines]
            normalized = normalize_bullet_markers("\n".join(all_lines)).splitlines()
            levels = [len(line) - len(line.lstrip(" ")) for line in normalized]
            levels = [level // 4 + 1 for level in levels]
            if max(levels, default=1) > 1:
                blocks = pages[page_index][1]
                first = blocks[group[0][0]]
                first.html = nested_list_html(all_lines, levels)
                first.label = "ListGroup"
                for block_index, _ in group[1:]:
                    blocks[block_index].html = ""
                continue
            if (
                len(all_lines) <= 30
                and list_hierarchy_is_ambiguous(all_lines)
                and not _group_has_geometry_levels(page_index, group, pages)
            ):
                candidates.append((page_index, group, all_lines))
    if validator is None or not candidates or not hasattr(validator, "list_levels"):
        return 0
    groups = [
        {"id": candidate_id, "items": [list_item_text(line) for line in all_lines]}
        for candidate_id, (_, _, all_lines) in enumerate(candidates)
    ]
    levels = validator.list_levels(groups)
    report.model_requests += validator.request_count
    validator.request_count = 0
    for candidate_id, candidate_levels in levels.items():
        page_index, group, all_lines = candidates[candidate_id]
        nested = nested_list_html(all_lines, candidate_levels)
        blocks = pages[page_index][1]
        first = blocks[group[0][0]]
        first.html = nested
        first.label = "ListGroup"
        for block_index, _ in group[1:]:
            blocks[block_index].html = ""
    return len(levels)


def _resolve_markdown_lists(pages: list[str], validator, report: FlowReport) -> int:
    candidates = []
    page_lines = []
    for page_index, page in enumerate(pages):
        lines = page.splitlines()
        page_lines.append(lines)
        fenced = False
        index = 0
        while index < len(lines):
            stripped = lines[index].strip()
            if stripped.startswith(("```", "~~~")):
                fenced = not fenced
                index += 1
                continue
            if fenced or not stripped or not is_list_line(lines[index]):
                index += 1
                continue
            indices = [index]
            index += 1
            while index < len(lines):
                if not lines[index].strip():
                    probe = index
                    while probe < len(lines) and not lines[probe].strip():
                        probe += 1
                    if probe < len(lines) and is_list_line(lines[probe]):
                        index = probe
                        continue
                    break
                if not is_list_line(lines[index]):
                    break
                indices.append(index)
                index += 1
            group = [lines[line_index] for line_index in indices]
            if len(group) <= 30 and list_hierarchy_is_ambiguous(group):
                candidates.append((page_index, indices, group))
    if validator is None or not candidates or not hasattr(validator, "list_levels"):
        return 0
    groups = [
        {"id": candidate_id, "items": [list_item_text(line) for line in group]}
        for candidate_id, (_, _, group) in enumerate(candidates)
    ]
    levels = validator.list_levels(groups)
    report.model_requests += validator.request_count
    validator.request_count = 0
    for candidate_id, candidate_levels in levels.items():
        page_index, indices, group = candidates[candidate_id]
        normalized = apply_list_levels(group, candidate_levels)
        lines = page_lines[page_index]
        for line_index, value in zip(indices, normalized):
            lines[line_index] = value
        pages[page_index] = "\n".join(lines)
    return len(levels)


def document_markdown(document: ExportDocument) -> str:
    if document.markdown_pages is not None:
        markdown = text_pages_to_markdown(document.name, document.markdown_pages)
    else:
        markdown = document_to_markdown(document.name, [blocks for _, blocks in document.pages])
    frontmatter = metadata_frontmatter(document.metadata)
    if not document.toc_entries:
        return frontmatter + markdown
    lines = ["## Spis treści", ""]
    for entry in document.toc_entries:
        page = f" — str. {entry.page}" if entry.page is not None else ""
        text = re.sub(r"\s+", " ", entry.text).replace("[", "\\[").replace("]", "\\]")
        lines.append(f"{'  ' * max(0, entry.level - 1)}- [{text}](#{entry.anchor}){page}")
    toc = "\n".join(lines) + "\n\n"
    first_line, separator, rest = markdown.partition("\n")
    return f"{frontmatter}{first_line}\n\n{toc}{rest.lstrip()}"


def document_toc(document: ExportDocument) -> list[TocEntry]:
    if document.toc_entries is None:
        if document.pdf_toc is not None:
            document.toc_entries = _apply_pdf_toc(document, document.pdf_toc)
        elif document.markdown_pages is not None:
            document.toc_entries = _process_markdown_headings(document.markdown_pages)
        else:
            document.toc_entries = _process_block_headings(document.pages)
    if document.pdf_toc is not None:
        _apply_toc_headings(document, document.toc_entries, force=True)
        return document.toc_entries
    profile = getattr(document, "toc_profile", None)
    if profile is None:
        if document.markdown_pages is not None:
            profile = _infer_toc_profile(entries=document.toc_entries)
        else:
            profile = _infer_toc_profile(document.pages, document.toc_entries)
    document.toc_entries = _ensure_toc_anchors(document, _unify_toc(document.toc_entries, profile))
    _apply_toc_headings(document, document.toc_entries, force=profile.structured)
    return document.toc_entries


def fix_document_flow(
    document: ExportDocument,
    *,
    validator=None,
    progress: FlowProgress | None = None,
    anchor_prefix: str = "",
    validate_order: bool = True,
    fixes: dict | None = None,
    should_pause: Callable[[], bool] | None = None,
) -> FlowReport:
    _check_pause(should_pause)
    report = FlowReport()
    if MAX_LLM_PAGES == 0:
        report.llm_skipped = validator is not None
        validator = None
    if document.metadata is not None:
        from .metadata import apply_metadata, metadata_text

        if _enabled(fixes, "llm_metadata") and validator is not None:
            generated = validator.metadata(metadata_text(document))
            if generated:
                document.metadata = apply_metadata(document, generated).metadata
        if _enabled(fixes, "generate_metadata"):
            from .metadata import fill_metadata

            document.metadata = fill_metadata(document).metadata
    toc_enabled = _enabled(fixes, "toc")
    early_profile = (
        _infer_toc_profile(document.pages)
        if toc_enabled and document.markdown_pages is None and document.pdf_toc is None and document.pages
        else None
    )
    if document.markdown_pages is not None:
        if toc_enabled:
            report.scanned_toc_removed = _strip_scanned_toc_markdown(document.markdown_pages)
        if _enabled(fixes, "page_furniture"):
            report.repeated_removed += _remove_repeated_markdown(document.markdown_pages)
        report.blocks_merged += _merge_continued_markdown_tables(document.markdown_pages)
        _resolve_markdown_lists(
            document.markdown_pages, validator if _enabled(fixes, "llm_list_levels") else None, report
        )
        document.markdown_pages = [
            _normalize_markdown(page, strip_tokens=_enabled(fixes, "strip_tokens"))
            for page in document.markdown_pages
        ]
        report.blocks_merged += _merge_markdown_pages(document.markdown_pages)
        if toc_enabled:
            entries = _process_markdown_headings(document.markdown_pages, anchor_prefix)
            if document.pdf_toc is not None:
                document.toc_entries = _apply_pdf_toc(document, document.pdf_toc, anchor_prefix, entries)
                _apply_toc_headings(document, document.toc_entries, force=True)
            else:
                profile = _infer_toc_profile(entries=entries)
                document.toc_entries = _ensure_toc_anchors(document, _unify_toc(entries, profile), anchor_prefix)
                _apply_toc_headings(document, document.toc_entries, force=profile.structured)
            report.headings = len(document.toc_entries)
        else:
            document.toc_entries = []
            document.toc_profile = None
        return report
    if toc_enabled:
        report.scanned_toc_removed = _strip_scanned_toc_blocks(document.pages)
    if _enabled(fixes, "page_furniture"):
        report.repeated_removed += _remove_repeated_blocks(document.pages)
    if _enabled(fixes, "numbered_runs"):
        report.demoted = _demote_numbered_runs(document.pages)
    if _enabled(fixes, "dialogue_lists"):
        report.dialogue_unlisted = _unlist_dialogue_blocks(document.pages)
    # Large books are edited in page chunks, so the editor still runs instead of
    # being skipped wholesale. Merge passes get one page of lookahead so a
    # sentence split across a chunk border is still joined.
    window_size = MAX_LLM_PAGES or len(document.pages) or 1
    total_pages = len(document.pages)
    windows = [
        (start, document.pages[start : start + window_size])
        for start in range(0, total_pages, window_size)
    ]
    for start, window in windows:
        span = document.pages[start : start + len(window) + 1]
        if validate_order and _enabled(fixes, "reorder_blocks"):
            _reorder_pages(
                window,
                validator if _enabled(fixes, "llm_order") else None,
                report,
                progress,
                should_pause,
                page_offset=start,
                page_total=total_pages,
            )
        if _enabled(fixes, "merge_lines"):
            report.blocks_merged += _merge_continued_table_blocks(window)
        _resolve_block_lists(
            window,
            validator if _enabled(fixes, "llm_list_levels") else None,
            report,
            progress,
            should_pause,
            page_offset=start,
            page_total=total_pages,
        )
        for _, blocks in window:
            for block in blocks:
                if not _is_image(block) and getattr(block, "html", ""):
                    block.html = normalize_list_html(block.html)
                    block.html = _normalize_block_html(block.html, strip_tokens=_enabled(fixes, "strip_tokens"))
        if _enabled(fixes, "merge_lines"):
            _merge_blocks(
                span,
                validator if _enabled(fixes, "llm_merge") else None,
                report,
                progress,
                should_pause,
            )
            _resolve_image_breaks(
                span,
                validator if _enabled(fixes, "llm_image_breaks") else None,
                report,
                progress,
                should_pause,
            )
        document.pages[start : start + len(window)] = window
    document.pages = [
        (image, normalize_block_lists(blocks))
        for image, blocks in document.pages
        if blocks
    ]
    document.layout = False
    headings = _collect_block_headings(
        document.pages,
        anchor_prefix,
        validator if toc_enabled and _enabled(fixes, "llm_headings") else None,
        progress=progress,
        should_pause=should_pause,
    )
    entries = _dedupe_headings(headings)
    if not toc_enabled:
        document.toc_entries = []
        document.toc_profile = None
        report.headings = len(entries)
        return report
    if document.pdf_toc is not None:
        document.toc_entries = _apply_pdf_toc(document, document.pdf_toc, anchor_prefix, headings)
        _insert_default_toc_placeholder(document, document.toc_entries)
        _apply_toc_headings(document, document.toc_entries, force=True)
        report.headings = len(document.toc_entries)
        return report
    profile = early_profile if early_profile is not None and early_profile.structured else _infer_toc_profile(document.pages, entries)
    document.toc_profile = profile
    document.toc_entries = _ensure_toc_anchors(document, _unify_toc(entries, profile), anchor_prefix)
    _insert_default_toc_placeholder(document, document.toc_entries)
    _apply_toc_headings(document, document.toc_entries, force=profile.structured)
    report.headings = len(document.toc_entries)
    return report


def fix_documents_flow(
    documents: list[ExportDocument],
    *,
    validator=None,
    progress: FlowProgress | None = None,
    document_progress: Callable[[int, int, ExportDocument], None] | None = None,
    validate_order: bool = True,
    fixes: dict | None = None,
    should_pause: Callable[[], bool] | None = None,
) -> list[FlowReport]:
    reports: list[FlowReport] = []
    total = len(documents)
    for index, document in enumerate(documents):
        _check_pause(should_pause)
        if document_progress is not None:
            document_progress(index, total, document)
        reports.append(
            fix_document_flow(
                document,
                validator=validator,
                progress=progress,
                anchor_prefix=f"doc{index}-" if index else "",
                validate_order=validate_order,
                fixes=fixes,
                should_pause=should_pause,
            )
        )
    return reports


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
        request = Request(
            self.endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=300) as response:
                data = json.load(response)
            content = str(data["choices"][0]["message"]["content"] or "").strip()
        except HTTPError as error:
            details = error.read().decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"{self.label} odpowiedział {error.code}: {details}") from error
        except (URLError, TimeoutError, KeyError, IndexError, TypeError, json.JSONDecodeError) as error:
            raise RuntimeError(f"{self.label} nie zwrócił JSON: {error}") from error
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
            {"id": index, "bbox": [round(value, 1) for value in _bbox(block)], "text": _block_text(block)[:600]}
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
                left = _block_text(pages[left_page][1][left_index])[-500:]
                right = _block_text(pages[right_page][1][right_index])[:500]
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

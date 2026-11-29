from __future__ import annotations

import copy
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup, NavigableString

from .export import IMAGE_LABELS, ExportDocument, TocEntry
from .markdown import document_to_markdown, normalize_bullet_markers, text_pages_to_markdown
from .ocr import model_alias, normalize_url

QWEN_MODEL = "hf://unsloth/Qwen3.5-9B-GGUF:Q4_K_M"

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


@dataclass
class FlowReport:
    repeated_removed: int = 0
    blocks_merged: int = 0
    pages_reordered: int = 0
    headings: int = 0
    scanned_toc_removed: bool = False
    model_requests: int = 0


def _normalized(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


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
    return str(getattr(block, "label", "")).lower() in IMAGE_LABELS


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


def _remove_repeated_blocks(pages: list[tuple[object, list]]) -> int:
    minimum = 2 if len(pages) < 8 else max(3, len(pages) // 10)
    occurrences: dict[str, set[int]] = defaultdict(set)
    records = []
    for page_index, (image, blocks) in enumerate(pages):
        size = _page_size(image, blocks)
        for block_index, block in enumerate(blocks):
            text = _normalized(_block_text(block))
            if not text or _is_image(block):
                continue
            label = str(getattr(block, "label", "")).lower()
            edge = _at_page_edge(block, size)
            occurrences[text].add(page_index)
            records.append((page_index, block_index, text, label, edge, _is_heading_block(block)))
    removed = {
        (page_index, block_index)
        for page_index, block_index, text, label, edge, heading in records
        if label in _EDGE_LABELS
        or (edge and not heading and len(occurrences[text]) >= minimum)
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
            normalized = _normalized(text)
            occurrences[normalized].add(page_index)
            positions.append((page_index, line_index, normalized, position in edge, bool(re.match(r"^#{1,6}\s", text))))
    removed = {
        (page_index, line_index)
        for page_index, line_index, text, edge, heading in positions
        if edge and not heading and (len(occurrences[text]) >= minimum or _PAGE_NUMBER.fullmatch(text))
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
    if re.match(r"^(?:#{1,6}\s|[-*+]\s|\d+[.)]\s|\|)", following):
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


def _normalize_block_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for br in soup.find_all("br"):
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


def _normalize_markdown(text: str) -> str:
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
        elif line[:1].isspace() or re.match(r"^(?:#{1,6}\s|[-*+]\s|\d+[.)]\s|>|\|)", stripped):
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


def _strip_scanned_toc_blocks(pages: list[tuple[object, list]]) -> bool:
    removed = False
    for _, blocks in pages:
        start = next(
            (
                index
                for index, block in enumerate(blocks)
                if str(getattr(block, "label", "")).lower() == "tableofcontents"
                or _normalized(_block_text(block)) in _TOC_TITLES
            ),
            None,
        )
        if start is None:
            continue
        end = start + 1
        while end < len(blocks) and _TOC_ENTRY.match(_block_text(blocks[end]).strip()):
            end += 1
        del blocks[start:end]
        removed = True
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


def _process_block_headings(pages: list[tuple[object, list]], anchor_prefix: str = "") -> list[TocEntry]:
    entries: list[TocEntry] = []
    serial = 0
    for page_index, (_, blocks) in enumerate(pages):
        for block in blocks:
            html = str(getattr(block, "html", "") or "").strip()
            if not html:
                continue
            soup = BeautifulSoup(html, "html.parser")
            headings = soup.find_all(_HEADING_TAG)
            label = str(getattr(block, "label", ""))
            text = _block_text(block)
            if not headings and label.lower() in {"title", "sectionheader", "heading", "section"} and text:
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
                level = _heading_level(label, heading_text, int(heading.name[1]))
                if entries and level > entries[-1].level + 1:
                    level = entries[-1].level + 1
                heading.name = f"h{level}"
                anchor = f"{anchor_prefix}flow-{serial}"
                serial += 1
                heading["id"] = anchor
                entries.append(TocEntry(level, heading_text, anchor, page_index + 1))
            block.html = str(soup)
    return entries


def _process_markdown_headings(pages: list[str], anchor_prefix: str = "") -> list[TocEntry]:
    entries: list[TocEntry] = []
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
            level = _heading_level("", text, len(match.group(1)))
            if entries and level > entries[-1].level + 1:
                level = entries[-1].level + 1
            anchor = f"{anchor_prefix}flow-{serial}"
            serial += 1
            lines[line_index] = f"{'#' * level} {text} {{#{anchor}}}"
            entries.append(TocEntry(level, text, anchor, page_index + 1))
        pages[page_index] = "\n".join(lines).strip()
    return entries


def _spatial_order(blocks: list, size: tuple[int, int] | None) -> list[int] | None:
    if not size or len(blocks) < 4:
        return None
    width, height = size
    boxes = [(index, _bbox(block)) for index, block in enumerate(blocks)]
    intervals = sorted((box[0], box[2]) for _, box in boxes)
    right = intervals[0][1]
    has_gutter = False
    for left, end in intervals[1:]:
        if left - right > width * 0.04:
            has_gutter = True
            break
        right = max(right, end)
    if not has_gutter:
        return None
    bands: list[list[tuple[int, list[float]]]] = []
    for item in sorted(boxes, key=lambda value: (value[1][1], value[1][0])):
        _, box = item
        center = (box[1] + box[3]) / 2
        for band in bands:
            band_top = min(value[1][1] for value in band)
            band_bottom = max(value[1][3] for value in band)
            band_center = (band_top + band_bottom) / 2
            if (box[1] <= band_bottom and box[3] >= band_top) or abs(center - band_center) < height * 0.04:
                band.append(item)
                break
        else:
            bands.append([item])
    return [index for band in bands for index, _ in sorted(band, key=lambda value: (value[1][0], value[1][1]))]


def _reorder_pages(pages: list[tuple[object, list]], validator, report: FlowReport, progress: FlowProgress | None) -> None:
    for page_index, (image, blocks) in enumerate(pages):
        current = sorted(range(len(blocks)), key=lambda index: getattr(blocks[index], "reading_order", index))
        size = _page_size(image, blocks)
        spatial = _spatial_order(blocks, size)
        if spatial is None or spatial == current:
            continue
        order = validator.order_page(page_index + 1, blocks, size) if validator else None
        if validator:
            report.model_requests += validator.request_count
            validator.request_count = 0
        if order is None or sorted(order) != list(range(len(blocks))):
            order = spatial
        if order == current:
            continue
        reordered = [copy.copy(blocks[index]) for index in order]
        for reading_order, block in enumerate(reordered):
            block.reading_order = reading_order
        pages[page_index] = (image, reordered)
        report.pages_reordered += 1
        if progress:
            progress("Porządkuję kolejność bloków", page_index + 1, len(pages))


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


def _merge_blocks(pages: list[tuple[object, list]], validator, report: FlowReport, progress: FlowProgress | None) -> None:
    candidates: list[tuple[int, int, int, int]] = []
    for page_index, (_, blocks) in enumerate(pages):
        for block_index in range(len(blocks) - 1):
            left, right = blocks[block_index : block_index + 2]
            if _is_image(left) or _is_image(right):
                continue
            if str(getattr(left, "label", "")).lower() not in _MERGE_LABELS or str(getattr(right, "label", "")).lower() not in _MERGE_LABELS:
                continue
            left_text = _block_text(left).strip()
            right_text = _block_text(right).strip()
            if left_text and right_text and (
                left_text.endswith("-") or (not _TERMINAL.search(left_text) and right_text[:1].islower())
            ):
                candidates.append((page_index, block_index, page_index, block_index + 1))
        if page_index + 1 < len(pages):
            left_page = pages[page_index][1]
            right_page = pages[page_index + 1][1]
            if left_page and right_page:
                left, right = left_page[-1], right_page[0]
                if not _is_image(left) and not _is_image(right) and str(getattr(left, "label", "")).lower() in _MERGE_LABELS and str(getattr(right, "label", "")).lower() in _MERGE_LABELS and not _TERMINAL.search(_block_text(left)) and _block_text(right)[:1].islower():
                    candidates.append((page_index, len(left_page) - 1, page_index + 1, 0))
    if not candidates:
        return
    selected = set(range(len(candidates)))
    if validator:
        selected = validator.merge_pairs(candidates, pages)
        report.model_requests += validator.request_count
        validator.request_count = 0
        if validator.last_error:
            selected = set(range(len(candidates)))
    for candidate_index in sorted(selected, reverse=True):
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
        if _TERMINAL.search(left_paragraph) or not right_paragraph[:1].islower():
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


def document_markdown(document: ExportDocument) -> str:
    if document.markdown_pages is not None:
        markdown = text_pages_to_markdown(document.name, document.markdown_pages)
    else:
        markdown = document_to_markdown(document.name, [blocks for _, blocks in document.pages])
    if not document.toc_entries:
        return markdown
    lines = ["## Spis treści", ""]
    for entry in document.toc_entries:
        page = f" — str. {entry.page}" if entry.page is not None else ""
        text = re.sub(r"\s+", " ", entry.text).replace("[", "\\[").replace("]", "\\]")
        lines.append(f"{'  ' * max(0, entry.level - 1)}- [{text}](#{entry.anchor}){page}")
    toc = "\n".join(lines) + "\n\n"
    first_line, separator, rest = markdown.partition("\n")
    return f"{first_line}\n\n{toc}{rest.lstrip()}"


def fix_document_flow(
    document: ExportDocument,
    *,
    validator=None,
    progress: FlowProgress | None = None,
    anchor_prefix: str = "",
) -> FlowReport:
    report = FlowReport()
    if document.markdown_pages is not None:
        report.scanned_toc_removed = _strip_scanned_toc_markdown(document.markdown_pages)
        report.repeated_removed += _remove_repeated_markdown(document.markdown_pages)
        document.markdown_pages = [_normalize_markdown(page) for page in document.markdown_pages]
        report.blocks_merged += _merge_markdown_pages(document.markdown_pages)
        document.toc_entries = _process_markdown_headings(document.markdown_pages, anchor_prefix)
        report.headings = len(document.toc_entries)
        return report
    report.scanned_toc_removed = _strip_scanned_toc_blocks(document.pages)
    report.repeated_removed += _remove_repeated_blocks(document.pages)
    for _, blocks in document.pages:
        for block in blocks:
            if not _is_image(block) and getattr(block, "html", ""):
                block.html = _normalize_block_html(block.html)
    _reorder_pages(document.pages, validator, report, progress)
    _merge_blocks(document.pages, validator, report, progress)
    document.pages = [(image, blocks) for image, blocks in document.pages if blocks]
    document.layout = False
    document.toc_entries = _process_block_headings(document.pages, anchor_prefix)
    report.headings = len(document.toc_entries)
    return report


def fix_documents_flow(
    documents: list[ExportDocument],
    *,
    validator=None,
    progress: FlowProgress | None = None,
) -> list[FlowReport]:
    return [
        fix_document_flow(
            document,
            validator=validator,
            progress=progress,
            anchor_prefix=f"doc{index}-" if index else "",
        )
        for index, document in enumerate(documents)
    ]


class QwenFlowValidator:
    def __init__(self, url: str, model: str = QWEN_MODEL):
        self.endpoint = f"{normalize_url(url)}/chat/completions"
        self.model = model_alias(model)
        self.last_error: str | None = None
        self.request_count = 0

    def _request(self, payload: dict) -> dict:
        self.request_count += 1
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
            raise RuntimeError(f"Qwen3.5-9B odpowiedział {error.code}: {details}") from error
        except (URLError, TimeoutError, KeyError, IndexError, TypeError, json.JSONDecodeError) as error:
            raise RuntimeError(f"Qwen3.5-9B nie zwrócił JSON: {error}") from error
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE).strip()
        start, end = content.find("{"), content.rfind("}")
        if start < 0 or end < start:
            raise RuntimeError("Qwen3.5-9B nie zwrócił obiektu JSON.")
        try:
            return json.loads(content[start : end + 1])
        except json.JSONDecodeError as error:
            raise RuntimeError(f"Qwen3.5-9B zwrócił nieprawidłowy JSON: {error}") from error

    def order_page(self, page: int, blocks: list, size: tuple[int, int]) -> list[int] | None:
        self.last_error = None
        items = [
            {"id": index, "bbox": [round(value, 1) for value in _bbox(block)], "text": _block_text(block)[:600]}
            for index, block in enumerate(blocks)
        ]
        prompt = (
            "Validate OCR reading order. Return JSON only: {\"order\":[ids]}. "
            "Use visual columns and semantic continuity. Keep every id exactly once. Do not rewrite text.\n"
            + json.dumps({"page": page, "size": size, "blocks": items}, ensure_ascii=False)
        )
        try:
            data = self._request(
                {
                    "model": self.model,
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 1024,
                    "temperature": 0.2,
                    "top_p": 0.8,
                    "chat_template_kwargs": {"enable_thinking": False},
                }
            )
        except RuntimeError as error:
            self.last_error = str(error)
            return None
        order = data.get("order")
        if not isinstance(order, list) or not all(isinstance(item, int) for item in order):
            return None
        return order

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
            prompt = (
                "Decide whether OCR fragments form one continuous sentence or paragraph. "
                "Return JSON only: {\"reject\":[pair ids]}. Reject only pairs that are clearly unrelated; "
                "if unsure, do not reject. Never reject a clear sentence continuation.\n"
                + json.dumps({"pairs": pairs}, ensure_ascii=False)
            )
            try:
                data = self._request(
                    {
                        "model": self.model,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": 512,
                        "temperature": 0.2,
                    "top_p": 0.8,
                        "chat_template_kwargs": {"enable_thinking": False},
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

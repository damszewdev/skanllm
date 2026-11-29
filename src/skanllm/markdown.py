from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable
from urllib.parse import quote

from bs4 import BeautifulSoup, NavigableString
from markdownify import markdownify


_LIST_MARKER = re.compile(
    r"^\s*(?:(?:\d+(?:\.\d+)*|[A-Za-z])[.)]|•|●|▪|◦|‣|⁃|[-*+])(?:\s+|$)",
    flags=re.IGNORECASE,
)
_BULLET_MARKER = re.compile(r"^(\s*)[•●▪◦‣⁃]\s*", flags=re.MULTILINE)


def normalize_bullet_markers(text: str) -> str:
    return _BULLET_MARKER.sub(r"\1- ", text)


def _list_text_nodes(node):
    for child in node.contents:
        if isinstance(child, NavigableString):
            if str(child).strip():
                yield child
        elif child.name not in {"ol", "ul"}:
            yield from _list_text_nodes(child)


def _strip_list_marker(node) -> bool:
    text_node = next(_list_text_nodes(node), None)
    if text_node is None:
        return False
    text = str(text_node)
    cleaned = _LIST_MARKER.sub("", text, count=1)
    if cleaned == text:
        return False
    text_node.replace_with(NavigableString(cleaned))
    return True


def normalize_list_markers(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(["ol", "ul"]):
        if "none" in tag.get("style", "").replace(" ", "").lower():
            for item in tag.find_all("li", recursive=False):
                item.name = "p"
            tag.unwrap()
    for item in soup.find_all("li"):
        _strip_list_marker(item)
    return str(soup)


def _prepare_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")

    for tag in soup(["script", "style"]):
        tag.decompose()

    for tag in soup.find_all("math"):
        tag.replace_with(NavigableString(f"${tag.get_text().strip()}$"))

    return normalize_list_markers(str(soup))


def _block_markdown(block) -> str:
    if block.skipped:
        if block.label == "Picture":
            description = str(getattr(block, "description", "") or "").strip()
            return f"*[Obraz: {description}]*" if description else "*[Obraz]*"
        return ""
    if block.error:
        return "> Błąd rozpoznawania tego bloku."

    html = block.html.strip()
    if not html:
        return ""

    if block.label == "Equation":
        equation = BeautifulSoup(html, "html.parser").get_text(" ", strip=True).strip()
        if equation.startswith("$$") and equation.endswith("$$") and len(equation) > 4:
            equation = equation[2:-2].strip()
        elif equation.startswith("$") and equation.endswith("$") and len(equation) > 2:
            equation = equation[1:-1].strip()
        return f"$$\n{equation}\n$$" if equation else ""

    prepared = _prepare_html(html)
    if block.label == "SectionHeader" and not BeautifulSoup(prepared, "html.parser").find(
        ["h1", "h2", "h3", "h4", "h5", "h6"]
    ):
        text = markdownify(prepared, heading_style="ATX").strip()
        return f"## {text}" if text else ""

    return markdownify(
        prepared,
        heading_style="ATX",
        bullets="-",
        strong_em_symbol="*",
    ).strip()


def blocks_to_markdown(blocks: Iterable) -> str:
    parts = []
    for block in sorted(blocks, key=lambda item: item.reading_order):
        text = _block_markdown(block)
        if text:
            parts.append(text)
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(parts)).strip()


def document_to_markdown(filename: str, pages: Iterable[Iterable]) -> str:
    pages = list(pages)
    parts = [f"# {filename.replace(chr(10), ' ')}"]
    for number, blocks in enumerate(pages, start=1):
        if len(pages) > 1:
            parts.append(f"## Strona {number}")
        text = blocks_to_markdown(blocks)
        if text:
            parts.append(text)
    return "\n\n".join(parts) + "\n"


def text_pages_to_markdown(filename: str, pages: Iterable[str]) -> str:
    pages = [normalize_bullet_markers(page.strip()) for page in pages]
    parts = [f"# {filename.replace(chr(10), ' ')}"]
    for number, text in enumerate(pages, start=1):
        if len(pages) > 1:
            parts.append(f"## Strona {number}")
        if text:
            parts.append(text)
    return "\n\n".join(parts) + "\n"


def index_to_markdown(title: str, entries: Iterable[tuple[str, Path]], root: Path) -> str:
    links = []
    for label, path in entries:
        relative = path.relative_to(root).as_posix()
        links.append(f"- [{label.replace(chr(10), ' ')}]({quote(relative)})")
    return f"# {title}\n\n" + "\n".join(links) + "\n"


def combine_markdown(documents: Iterable[str]) -> str:
    parts = [document.strip() for document in documents if document.strip()]
    return "\n\n---\n\n".join(parts) + "\n" if parts else ""

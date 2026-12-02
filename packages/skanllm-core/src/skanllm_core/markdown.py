from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Iterable
from urllib.parse import quote

from bs4 import BeautifulSoup, NavigableString, Tag
from markdown_it import MarkdownIt
from markdownify import markdownify


_BULLETS = "•●▪◦‣⁃"
_SUBBULLETS = "–—"
_ALL_BULLETS = _BULLETS + _SUBBULLETS
_MARKER = rf"(?:(?:\d+(?:\.\d+)*|[A-Za-z])[.)](?=\s|$)|(?:[{re.escape(_ALL_BULLETS)}]|[-*+](?=\s|$)))"
_LIST_LINE = re.compile(rf"^(?P<indent>[ \t]*)(?P<marker>{_MARKER})(?P<gap>[ \t]*)(?P<text>.*)$")
_LIST_MARKER = re.compile(rf"^\s*(?:{_MARKER})[ \t]*")
_HTML_MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table")
_DASH_DIALOGUE = re.compile(r"^[ \t]*[–—][ \t]*")
_HYPHEN_DIALOGUE = re.compile(r"^[ \t]*-[ \t]+")
_DIALOGUE_ATTRIBUTION = re.compile(
    r"(?i)(?:powiedzia|mówi|rzek|rzekł|zapyta|odpowiedzia|odpowie|mrukn|szepn|"
    r"krzykn|krzycza|zawoła|woła|odpar|doda|pomyśla|wyszept|stwierdzi|zauważy|"
    r"wyjaśni|ciągną|kontynuowa|przerwa|westchn|parskn|hukn|warkn|pisn|odrzek|"
    r"rzuci|bąkn|mamrota|zawył|rozkaza|przyzna|zgodzi|zaprotestowa|skwitowa|"
    r"wycedzi|wrzasn|wysycza|chrypia|powtórzy|wyszczerz|szczekn|mrucz)\w*\b"
)


def is_dialogue_line(line: str) -> bool:
    stripped = line.strip()
    dash = _DASH_DIALOGUE.match(stripped)
    if dash:
        body = _DASH_DIALOGUE.sub("", stripped, count=1).strip()
        if not body:
            return False
        if len(body.split()) >= 3 and body[:1].isupper():
            return True
        if len(re.findall(r"[–—]", stripped)) >= 2:
            return True
        if _DIALOGUE_ATTRIBUTION.search(stripped):
            return True
        if body[:1] in "„\"«»'":
            return True
        return body[:1].isupper() and body[-1:] in ".!?…"
    if not _HYPHEN_DIALOGUE.match(stripped):
        return False
    body = _HYPHEN_DIALOGUE.sub("", stripped, count=1).strip()
    if not body:
        return False
    if stripped.count("-") >= 2:
        return True
    if _DIALOGUE_ATTRIBUTION.search(stripped):
        return True
    if body[:1] in "„\"«»'":
        return True
    return body[:1].isupper() and body[-1:] in ".!?…"


def is_list_line(line: str) -> bool:
    return _LIST_LINE.match(line) is not None and not is_dialogue_line(line)


def _marker_kind(marker: str) -> tuple[str, bool]:
    if marker[0].isdigit():
        return "number", "." in marker[:-1]
    if marker[0].isalpha():
        return "letter", False
    if marker[0] in _SUBBULLETS:
        return "subbullet", False
    return "bullet", False


def _inferred_level(marker: str, previous: tuple[str, int, bool] | None, previous_text: str = "") -> int:
    kind, dotted = _marker_kind(marker)
    if previous is None:
        return 0
    previous_kind, previous_level, _ = previous
    colon = previous_text.rstrip().endswith(":")
    if kind == "subbullet":
        if previous_kind in {"bullet", "number", "letter"}:
            return previous_level + 1
        return previous_level
    if kind == "number":
        if dotted:
            return min(6, marker[:-1].count("."))
        if colon and previous_kind in {"bullet", "number", "letter"}:
            return previous_level + 1
        if previous_kind in {"subbullet", "letter"}:
            return max(0, previous_level - 1)
        return 0
    if kind == "letter":
        if previous_kind == "letter":
            return previous_level
        if colon or previous_kind in {"bullet", "number", "subbullet"}:
            return previous_level + 1
        return 0
    if previous_kind == "bullet":
        return previous_level
    return max(0, previous_level - 1)


def normalize_bullet_markers(text: str) -> str:
    lines = text.splitlines()
    matches: dict[int, re.Match] = {}
    runs: list[list[int]] = []
    fenced = False
    active = False
    for index, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            fenced = not fenced
            active = False
            continue
        match = None if fenced else _LIST_LINE.match(line)
        if match is not None and is_dialogue_line(line):
            match = None
        if match is not None:
            matches[index] = match
            if not active:
                runs.append([])
            runs[-1].append(index)
            active = True
        elif active and (not stripped or line[:1].isspace()):
            continue
        else:
            active = False
    for run in runs:
        widths = [len(matches[index].group("indent").expandtabs(4)) for index in run]
        indented = any(widths)
        base_indent = min(widths)
        indent_unit = min((width for width in widths if width), default=4)
        previous = None
        previous_text = ""
        for index, width in zip(run, widths):
            match = matches[index]
            marker = match.group("marker")
            kind, dotted = _marker_kind(marker)
            if not indented:
                level = _inferred_level(marker, previous, previous_text)
            else:
                level = (width - base_indent) // indent_unit
            previous = (kind, level, dotted)
            indent = "    " * level
            previous_text = match.group("text")
            normalized = "-" if marker in _ALL_BULLETS else marker
            gap = match.group("gap") or (" " if match.group("text") else "")
            lines[index] = f"{indent}{normalized}{gap}{match.group('text')}"
    result = "\n".join(lines)
    return result + ("\n" if text.endswith(("\n", "\r")) else "")


def list_lines(text: str) -> list[str] | None:
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    if len(lines) < 2 or not all(is_list_line(line) for line in lines):
        return None
    return lines


def list_hierarchy_is_ambiguous(lines: list[str]) -> bool:
    matches = [_LIST_LINE.match(line) if is_list_line(line) else None for line in lines]
    if len(matches) < 2 or any(match is None for match in matches):
        return False
    if any(match.group("indent") for match in matches):
        return False
    markers = [match.group("marker") for match in matches]
    if any(_marker_kind(marker)[0] != "bullet" for marker in markers):
        return False
    # OCR normalizes bullet glyphs to "-" before flow, so a flat bullet run is still ambiguous.
    return True


def list_item_text(line: str) -> str:
    match = _LIST_LINE.match(line)
    return match.group("text") if match is not None else line.strip()


def _ordered_list(lines: list[str]) -> bool:
    return all(
        _marker_kind(match.group("marker"))[0] in {"number", "letter"}
        for match in (_LIST_LINE.match(line) for line in lines)
        if match is not None
    )


def _markdown_list_lines(lines: list[str], levels: list[int]) -> list[str]:
    ordered = _ordered_list(lines)
    output = []
    for line, level in zip(lines, levels):
        marker = "1." if ordered else "-"
        output.append("    " * max(0, level - 1) + f"{marker} {list_item_text(line)}")
    return output


def apply_list_levels(lines: list[str], levels: list[int]) -> list[str]:
    return _markdown_list_lines(lines, levels)


def nested_list_html(lines: list[str], levels: list[int]) -> str:
    return _HTML_MARKDOWN.render("\n".join(_markdown_list_lines(lines, levels))).strip()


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
    if is_dialogue_line(text):
        return False
    cleaned = _LIST_MARKER.sub("", text, count=1)
    if cleaned == text:
        return False
    text_node.replace_with(NavigableString(cleaned))
    return True


def normalize_list_markers(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(["ol", "ul"]):
        if "none" in tag.get("style", "").replace(" ", "").lower():
            stripped = False
            for item in tag.find_all("li", recursive=False):
                stripped = _strip_list_marker(item) or stripped
            if stripped:
                # The markers were real list numbers; keep the list so items
                # stay grouped and inline markup (math, emphasis) survives.
                del tag["style"]
                continue
            for item in tag.find_all("li", recursive=False):
                item.name = "p"
            tag.unwrap()
    for item in soup.find_all("li"):
        _strip_list_marker(item)
    return str(soup)


def _restore_math(fragment: Tag, math_nodes: list[tuple[str, str]]) -> None:
    for token, raw in math_nodes:
        for node in list(fragment.find_all(string=lambda text: token in text)):
            parts = str(node).split(token)
            parent = node.parent
            if parent is None:
                continue
            position = parent.index(node)
            node.extract()
            for index, part in enumerate(parts):
                if part:
                    parent.insert(position, NavigableString(part))
                    position += 1
                if index < len(parts) - 1:
                    math = BeautifulSoup(raw, "html.parser").find("math")
                    if math is not None:
                        parent.insert(position, math)
                        position += 1


def normalize_list_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in list(soup.find_all(["p", "div"])):
        if tag.parent is None or tag.find_parent(["ul", "ol", "pre", "code", "table"]):
            continue
        working = BeautifulSoup(str(tag), "html.parser")
        math_nodes: list[tuple[str, str]] = []
        for index, math in enumerate(working.find_all("math")):
            token = f"SKANLLMMATH{index}TOKEN"
            math_nodes.append((token, str(math)))
            math.replace_with(NavigableString(token))
        markdown = normalize_bullet_markers(markdownify(str(working), bullets="-").strip())
        lines = [line for line in markdown.splitlines() if line.strip()]
        markers = [_LIST_LINE.match(line) if is_list_line(line) else None for line in lines]
        if not any(markers) or any(
            match is None and not line[:1].isspace() for line, match in zip(lines, markers)
        ):
            continue
        indents = sorted({len(match.group("indent").expandtabs(4)) for match in markers if match})
        levels = {indent: 4 * index for index, indent in enumerate(indents)}
        normalized = []
        for line, match in zip(lines, markers):
            if match is not None and match.group("indent"):
                indent = levels[len(match.group("indent").expandtabs(4))]
                line = " " * indent + line.lstrip()
            normalized.append(line)
        fragment = BeautifulSoup(_HTML_MARKDOWN.render("\n".join(normalized)), "html.parser")
        _restore_math(fragment, math_nodes)
        if tag.get("id") and fragment.contents and isinstance(fragment.contents[0], Tag):
            fragment.contents[0]["id"] = tag["id"]
        for child in list(fragment.contents):
            tag.insert_before(child.extract())
        tag.decompose()
    return str(soup)


def _list_roots(block) -> tuple[BeautifulSoup, list[Tag]] | None:
    html = normalize_list_html(str(getattr(block, "html", "") or "").strip())
    if not html:
        return None
    soup = BeautifulSoup(normalize_list_markers(html), "html.parser")
    contents = [child for child in soup.contents if not isinstance(child, NavigableString) or str(child).strip()]
    if not contents or any(not isinstance(child, Tag) or child.name not in {"ul", "ol"} for child in contents):
        return None
    return soup, contents


def _block_bbox(block) -> list[float]:
    bbox = getattr(block, "bbox", None)
    if bbox is not None:
        return [float(value) for value in bbox]
    polygon = getattr(block, "polygon", None) or []
    if polygon:
        xs = [float(point[0]) for point in polygon]
        ys = [float(point[1]) for point in polygon]
        return [min(xs), min(ys), max(xs), max(ys)]
    return [0.0, 0.0, 0.0, 0.0]


def normalize_block_lists(blocks: Iterable) -> list:
    blocks = list(blocks)
    output = []
    index = 0
    while index < len(blocks):
        roots = _list_roots(blocks[index])
        if roots is None:
            output.append(blocks[index])
            index += 1
            continue
        group = [blocks[index]]
        index += 1
        page_width = next(
            (getattr(block, "page_width", None) for block in blocks[index - 1 :] if getattr(block, "page_width", None)),
            0,
        )
        max_column_shift = max(60.0, float(page_width) * 0.15)
        first_left = _block_bbox(blocks[index - 1])[0]
        while index < len(blocks) and _list_roots(blocks[index]) is not None:
            if abs(_block_bbox(blocks[index])[0] - first_left) > max_column_shift:
                break  # a list in another column, not an indented sublist
            group.append(blocks[index])
            index += 1
        first = copy.copy(group[0])
        first.html = str(roots[0]) if len(group) == 1 else ""
        if len(group) > 1:
            combined = BeautifulSoup("", "html.parser")
            stack: list[tuple[int, Tag]] = []
            lefts = sorted({_block_bbox(block)[0] for block in group})
            page_width = next((getattr(block, "page_width", None) for block in group if getattr(block, "page_width", None)), 0)
            tolerance = max(6.0, float(page_width) * 0.015)
            clusters: list[list[float]] = []
            for left in lefts:
                if not clusters or left - clusters[-1][-1] > tolerance:
                    clusters.append([])
                clusters[-1].append(left)
            levels = {left: level for level, cluster in enumerate(clusters) for left in cluster}
            for block in group:
                level = levels[_block_bbox(block)[0]]
                for root in _list_roots(block)[1]:
                    if (
                        stack
                        and stack[-1][0] == level
                        and stack[-1][1].name == root.name
                        and not stack[-1][1].has_attr("start")
                        and not root.has_attr("start")
                    ):
                        for child in list(root.contents):
                            stack[-1][1].append(child.extract())
                        continue
                    while stack and stack[-1][0] >= level:
                        stack.pop()
                    container = combined
                    if stack:
                        item = stack[-1][1].find("li", recursive=False)
                        if item is not None:
                            container = item
                    nested = combined.new_tag(root.name)
                    for name, value in root.attrs.items():
                        nested[name] = value
                    for child in list(root.contents):
                        nested.append(child.extract())
                    container.append(nested)
                    stack.append((level, nested))
            first.html = str(combined)
        output.append(first)
    return output


def _prepare_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")

    for tag in soup(["script", "style"]):
        tag.decompose()

    for tag in soup.find_all("math"):
        tag.replace_with(NavigableString(f"${tag.get_text().strip()}$"))

    return normalize_list_html(normalize_list_markers(str(soup)))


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
        ["h1", "h2", "h3", "h4", "h5", "h6", "ol", "ul", "table"]
    ):
        text = markdownify(prepared, heading_style="ATX").strip()
        return f"## {text}" if text else ""

    return normalize_bullet_markers(
        markdownify(
            prepared,
            heading_style="ATX",
            bullets="-",
            strong_em_symbol="*",
        ).strip()
    )


def blocks_to_markdown(blocks: Iterable) -> str:
    parts = []
    for block in normalize_block_lists(sorted(blocks, key=lambda item: item.reading_order)):
        text = _block_markdown(block)
        if text:
            parts.append(text)
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(parts)).strip()


def document_to_markdown(filename: str, pages: Iterable[Iterable]) -> str:
    pages = list(pages)
    parts = [f"# {filename.replace(chr(10), ' ')}"]
    for number, blocks in enumerate(pages, start=1):
        text = blocks_to_markdown(blocks)
        if not text:
            continue
        if len(pages) > 1:
            parts.append(f"## Strona {number}")
        parts.append(text)
    return "\n\n".join(parts) + "\n"


def text_pages_to_markdown(filename: str, pages: Iterable[str]) -> str:
    pages = [normalize_bullet_markers(page.strip()) for page in pages]
    parts = [f"# {filename.replace(chr(10), ' ')}"]
    for number, text in enumerate(pages, start=1):
        if not text:
            continue
        if len(pages) > 1:
            parts.append(f"## Strona {number}")
        parts.append(text)
    return "\n\n".join(parts) + "\n"


def index_to_markdown(title: str, entries: Iterable[tuple[str, Path]], root: Path) -> str:
    links = []
    for label, path in entries:
        relative = path.relative_to(root).as_posix()
        links.append(f"- [{label.replace(chr(10), ' ')}]({quote(relative)})")
    return f"# {title}\n\n" + "\n".join(links) + "\n"


_FRONTMATTER = re.compile(r"\A---\r?\n.*?\r?\n---\r?\n*", flags=re.DOTALL)


def _split_frontmatter(markdown: str) -> tuple[str, str]:
    match = _FRONTMATTER.match(markdown)
    if match is None:
        return "", markdown
    return match.group(0).rstrip() + "\n\n", markdown[match.end() :]


def combine_markdown(documents: Iterable[str]) -> str:
    parts = []
    frontmatter = ""
    for document in documents:
        current, body = _split_frontmatter(document)
        if current and not frontmatter:
            frontmatter = current
        if body.strip():
            parts.append(body.strip())
    if not parts:
        return frontmatter
    return frontmatter + "\n\n---\n\n".join(parts) + "\n"

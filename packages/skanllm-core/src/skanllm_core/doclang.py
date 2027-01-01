"""DocLang export for skanLLM.

DocLang is an XML vocabulary for structured documents.  skanLLM writes it as an
additional artifact next to the human-facing HTML/EPUB/DOCX/ODT output; the XML
is self-contained (images are embedded as ``data:`` URIs) and validated before
it is accepted.
"""

from __future__ import annotations

import base64
import io
import os
import re
import tempfile
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from dataclasses import fields, replace
from pathlib import Path
from typing import Iterable

from bs4 import BeautifulSoup, NavigableString, Tag
from PIL import Image

from .image_ops import quantize_two_bit

DOCLANG_NS = "https://www.doclang.ai/ns/v0"
DOCLANG_VERSION = "0.8"
_FALLBACK_SIZE = (1200, 1700)
_INVALID_XML_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def sanitize_xml(xml: str) -> str:
    """Drop characters XML 1.0 forbids (e.g. stray control characters from editors)."""

    return _INVALID_XML_CHARS.sub("", xml)


class DocLangValidationError(RuntimeError):
    """Raised when generated DocLang XML does not pass XSD/Schematron validation."""


def _q(name: str) -> str:
    return f"{{{DOCLANG_NS}}}{name}"


def _local(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _image_data(image: Image.Image | bytes, *, two_bit_images: bool = False) -> str:
    if isinstance(image, (bytes, bytearray)):
        if two_bit_images:
            try:
                decoded = Image.open(io.BytesIO(bytes(image)))
                image = quantize_two_bit(decoded, output=True)
            except Exception:
                return "data:image/png;base64," + base64.b64encode(bytes(image)).decode("ascii")
        else:
            return "data:image/png;base64," + base64.b64encode(bytes(image)).decode("ascii")
    elif two_bit_images:
        image = quantize_two_bit(image, output=True)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


PAGE_IMAGE_SIZE = (1400, 1400)
PAGE_IMAGE_QUALITY = 80


def _page_image_data(image: Image.Image, webp: bool = False, two_bit_images: bool = False) -> str:
    """Page scans are photos; WebP is smaller, JPEG is the safe fallback."""

    prepared = image.convert("RGB")
    prepared.thumbnail(PAGE_IMAGE_SIZE, Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    if two_bit_images:
        quantize_two_bit(prepared, output=True).save(buffer, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    if webp:
        prepared.save(buffer, format="WEBP", quality=PAGE_IMAGE_QUALITY, method=4)
        return "data:image/webp;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    prepared.save(buffer, format="JPEG", quality=PAGE_IMAGE_QUALITY, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _block_bbox(block) -> tuple[float, float, float, float]:
    bbox = getattr(block, "bbox", None)
    if bbox is None:
        polygon = getattr(block, "polygon", None) or []
        if polygon:
            xs = [float(point[0]) for point in polygon]
            ys = [float(point[1]) for point in polygon]
            return min(xs), min(ys), max(xs), max(ys)
        return 0.0, 0.0, 0.0, 0.0
    values = list(bbox)[:4]
    if len(values) != 4:
        return 0.0, 0.0, 0.0, 0.0
    return tuple(float(value) for value in values)  # type: ignore[return-value]


def _document_size(document) -> tuple[float, float]:
    widths: list[float] = []
    heights: list[float] = []
    for image, blocks in getattr(document, "pages", []):
        if image is not None:
            widths.append(float(image.width))
            heights.append(float(image.height))
    for path in (getattr(document, "page_images", None) or [])[:1]:
        try:
            with Image.open(path) as opened:
                widths.append(float(opened.width))
                heights.append(float(opened.height))
        except OSError:
            pass
        for block in blocks:
            width = float(getattr(block, "page_width", 0) or 0)
            height = float(getattr(block, "page_height", 0) or 0)
            if width > 0 and height > 0:
                widths.append(width)
                heights.append(height)
    return (max(widths) if widths else _FALLBACK_SIZE[0], max(heights) if heights else _FALLBACK_SIZE[1])


def _add_location(parent: ET.Element, block, page_size: tuple[float, float], document_size: tuple[float, float]) -> None:
    x0, y0, x1, y1 = _block_bbox(block)
    if not any((x0, y0, x1, y1)):
        return
    page_width, page_height = page_size
    target_width, target_height = document_size
    scale_x = target_width / page_width if page_width > 0 else 1.0
    scale_y = target_height / page_height if page_height > 0 else 1.0
    for index, value in enumerate((x0 * scale_x, y0 * scale_y, x1 * scale_x, y1 * scale_y), start=1):
        limit = target_width if index % 2 else target_height
        clamped = max(0, min(int(round(value)), max(0, int(limit) - 1)))
        ET.SubElement(parent, _q("location"), {"value": str(clamped)})


def _append_inline(parent: ET.Element, node) -> None:
    if isinstance(node, NavigableString):
        text = str(node)
        if text:
            if len(parent):
                last = parent[-1]
                last.tail = (last.tail or "") + text
            else:
                parent.text = (parent.text or "") + text
        return
    if not isinstance(node, Tag):
        return
    name = node.name.lower()
    if name in {"i", "em"}:
        child = ET.SubElement(parent, _q("italic"))
    elif name in {"b", "strong"}:
        child = ET.SubElement(parent, _q("bold"))
    elif name in {"code", "tt"}:
        child = ET.SubElement(parent, _q("code"))
    elif name == "br":
        if len(parent):
            parent[-1].tail = (parent[-1].tail or "") + " "
        else:
            parent.text = (parent.text or "") + " "
        return
    else:
        for item in node.contents:
            _append_inline(parent, item)
        return
    for item in node.contents:
        _append_inline(child, item)


def _clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _html_text(value: str) -> str:
    return _clean_text(BeautifulSoup(value or "", "html.parser").get_text(" ", strip=True))


def _heading_level(block) -> int:
    html = str(getattr(block, "html", "") or "")
    soup = BeautifulSoup(html, "html.parser")
    for level in range(1, 7):
        if soup.find(f"h{level}") is not None:
            return level
    return 0


def _append_text(parent: ET.Element, block, page_size, document_size) -> None:
    soup = BeautifulSoup(str(getattr(block, "html", "") or ""), "html.parser")
    paragraphs = soup.find_all("p") or ([soup] if soup.get_text(strip=True) else [])
    for paragraph in paragraphs:
        element = ET.SubElement(parent, _q("text"))
        _add_location(element, block, page_size, document_size)
        for item in paragraph.contents:
            _append_inline(element, item)


def _fill_list(list_tag: ET.Element, node: BeautifulSoup | Tag, block, page_size, document_size) -> None:
    for item in node.find_all("li", recursive=False):
        own = BeautifulSoup(str(item), "html.parser")
        for nested in own.find_all(["ul", "ol"]):
            nested.decompose()
        text = _clean_text(own.get_text(" ", strip=True))
        ET.SubElement(list_tag, _q("ldiv"))
        if text:
            ET.SubElement(list_tag, _q("text")).text = text
        for nested in item.find_all(["ul", "ol"], recursive=False):
            child = ET.SubElement(list_tag, _q("list"), {"class": "ordered" if nested.name == "ol" else "unordered"})
            _add_location(child, block, page_size, document_size)
            _fill_list(child, nested, block, page_size, document_size)


def _append_list(parent: ET.Element, block, page_size, document_size) -> None:
    soup = BeautifulSoup(str(getattr(block, "html", "") or ""), "html.parser")
    node = soup.find(["ol", "ul"]) or soup
    ordered = getattr(node, "name", "") == "ol"
    list_tag = ET.SubElement(parent, _q("list"), {"class": "ordered" if ordered else "unordered"})
    _add_location(list_tag, block, page_size, document_size)
    _fill_list(list_tag, node, block, page_size, document_size)


def _append_table(parent: ET.Element, block, page_size, document_size) -> None:
    soup = BeautifulSoup(str(getattr(block, "html", "") or ""), "html.parser")
    table = soup.find("table")
    if table is None:
        element = ET.SubElement(parent, _q("text"))
        _add_location(element, block, page_size, document_size)
        element.text = _html_text(str(getattr(block, "html", "") or ""))
        return
    table_tag = ET.SubElement(parent, _q("table"))
    _add_location(table_tag, block, page_size, document_size)
    rows = [row.find_all(["th", "td"], recursive=False) for row in table.find_all("tr")]
    width = max((len(row) for row in rows), default=0)
    for row_index, cells in enumerate(rows):
        for cell_index in range(width):
            cell = cells[cell_index] if cell_index < len(cells) else None
            cell_tag = ET.SubElement(table_tag, _q("ched") if row_index == 0 else _q("fcel"))
            cell_tag.tail = _clean_text(cell.get_text(" ", strip=True)) if cell is not None else ""
        ET.SubElement(table_tag, _q("nl"))


def _append_picture(parent: ET.Element, block, page_size, document_size, two_bit_images: bool = False) -> bool:
    source = str(getattr(block, "image_src", "") or "")
    if not re.match(r"^data:image/(?:png|jpe?g|webp|gif);base64,[A-Za-z0-9+/=]+$", source):
        crop = getattr(block, "crop", None)
        if crop is None:
            return False
        source = _image_data(crop, two_bit_images=two_bit_images)
    elif two_bit_images and source.startswith("data:image/"):
        try:
            payload = source.split(",", 1)[1]
            decoded = Image.open(io.BytesIO(base64.b64decode(payload)))
            source = _image_data(decoded, two_bit_images=True)
        except Exception:
            pass
    picture = ET.SubElement(parent, _q("picture"))
    _add_location(picture, block, page_size, document_size)
    ET.SubElement(picture, _q("src"), {"uri": source})
    return True


def _append_formula(parent: ET.Element, block, page_size, document_size) -> None:
    formula = ET.SubElement(parent, _q("formula"))
    _add_location(formula, block, page_size, document_size)
    text = _html_text(str(getattr(block, "html", "") or "")).strip("$")
    if len(formula):
        formula[-1].tail = text
    else:
        formula.text = text


def _append_page_image(parent: ET.Element, image: Image.Image, document_size: tuple[float, float], webp: bool = False, two_bit_images: bool = False) -> None:
    if image is None:
        return
    picture = ET.SubElement(parent, _q("picture"))
    for value in (0, 0, max(0, int(document_size[0]) - 1), max(0, int(document_size[1]) - 1)):
        ET.SubElement(picture, _q("location"), {"value": str(value)})
    ET.SubElement(picture, _q("src"), {"uri": _page_image_data(image, webp, two_bit_images=two_bit_images)})


class _HtmlBlock:
    """Minimal block stand-in so markdown HTML reuses the layout exporters."""

    bbox = None

    def __init__(self, html: str) -> None:
        self.html = html


def _append_markdown(parent: ET.Element, page: str) -> None:
    from markdown_it import MarkdownIt

    soup = BeautifulSoup(MarkdownIt("commonmark").enable("table").render(page), "html.parser")
    for node in soup.find_all(recursive=False):
        name = node.name or ""
        if re.fullmatch(r"h[1-6]", name):
            element = ET.SubElement(parent, _q("heading"), {"level": name[1]})
            for item in node.contents:
                _append_inline(element, item)
        elif name in {"ul", "ol"}:
            _append_list(parent, _HtmlBlock(str(node)), (0, 0), (0, 0))
        elif name == "table":
            _append_table(parent, _HtmlBlock(str(node)), (0, 0), (0, 0))
        elif name in {"p", "blockquote", "pre"}:
            for paragraph in node.find_all("p") or [node]:
                element = ET.SubElement(parent, _q("text"))
                for item in paragraph.contents:
                    _append_inline(element, item)


_METADATA_FIELDS = {
    "type": "kind",
    "title": "title",
    "author": "author",
    "publisher": "publisher",
    "date": "year",
    "identifier": "identifier",
    "lang": "language",
}


def _metadata_values(document) -> dict[str, str]:
    metadata = getattr(document, "metadata", None)
    if metadata is None or not hasattr(metadata, "fields"):
        return {}
    return {key: str(value) for key, value in metadata.fields().items() if value}


def _metadata_from_head(head) -> dict[str, str]:
    from .export import DocumentMetadata

    values: dict[str, str] = {}
    if head is None:
        return values
    known = {field.name for field in fields(DocumentMetadata)}
    for meta in head.findall(_q("meta")):
        for child in meta:
            name = _METADATA_FIELDS.get(str(child.get("name") or ""), "")
            text = _clean_text(child.text or "")
            if name in known and text:
                values[name] = text
    return values


def _cover_page_image(document, size: tuple[float, float]) -> Image.Image | None:
    """Load the user-picked cover and fit it onto a page of the document's shape."""

    source = str(getattr(getattr(document, "metadata", None), "cover", "") or "").strip()
    if not source:
        return None
    from .export import cover_from_source

    cover = cover_from_source(source)
    if cover is None:
        return None
    width, height = max(1, int(size[0])), max(1, int(size[1]))
    canvas = Image.new("RGB", (width, height), "white")
    fitted = cover.convert("RGB")
    fitted.thumbnail((width, height), Image.Resampling.LANCZOS)
    canvas.paste(fitted, ((width - fitted.width) // 2, (height - fitted.height) // 2))
    return canvas


def _append_blocks(parent, blocks, page_size, document_size, include_images: bool, two_bit_images: bool = False) -> None:
    """Append every rendered block of one page to ``parent``."""

    for block in sorted(blocks, key=lambda item: getattr(item, "reading_order", 0)):
        label = str(getattr(block, "label", "") or "")
        key = label.lower().rstrip("+")
        has_image = key in {"picture", "figure", "diagram"} and (
            getattr(block, "image_src", "") or getattr(block, "crop", None) is not None
        )
        if getattr(block, "skipped", False) and not has_image:
            continue
        if key in {"pageheader", "page_header"}:
            element = ET.SubElement(parent, _q("page_header"))
            _append_inline(element, NavigableString(_html_text(str(getattr(block, "html", "") or ""))))
            continue
        if key in {"pagefooter", "page_footer"}:
            element = ET.SubElement(parent, _q("page_footer"))
            _append_inline(element, NavigableString(_html_text(str(getattr(block, "html", "") or ""))))
            continue
        if key in {"sectionheader", "title", "heading", "section"}:
            level = _heading_level(block)
            if level:
                element = ET.SubElement(parent, _q("heading"), {"level": str(level)})
                _add_location(element, block, page_size, document_size)
                _append_inline(element, NavigableString(_html_text(str(getattr(block, "html", "") or ""))))
            else:
                element = ET.SubElement(parent, _q("text"))
                _add_location(element, block, page_size, document_size)
                _append_inline(element, NavigableString(_html_text(str(getattr(block, "html", "") or ""))))
            continue
        if key in {"picture", "figure", "diagram"}:
            if include_images:
                _append_picture(parent, block, page_size, document_size, two_bit_images=two_bit_images)
            continue
        if key in {"listgroup", "list"}:
            _append_list(parent, block, page_size, document_size)
            continue
        if key == "table":
            _append_table(parent, block, page_size, document_size)
            continue
        if key in {"equation", "formula"}:
            _append_formula(parent, block, page_size, document_size)
            continue
        if key in {"caption", "footnote", "bibliography", "reference", "index"}:
            element = ET.SubElement(parent, _q("text"))
            _add_location(element, block, page_size, document_size)
            _append_inline(element, NavigableString(_html_text(str(getattr(block, "html", "") or ""))))
            continue
        _append_text(parent, block, page_size, document_size)


def export_to_doclang(
    document,
    *,
    include_images: bool = True,
    include_page_images: bool = True,
    page_webp: bool = False,
    two_bit_images: bool = False,
    two_bit_cover: bool = False,
) -> str:
    """Render an ``ExportDocument`` as a self-contained DocLang XML string."""

    ET.register_namespace("", DOCLANG_NS)
    document_size = _document_size(document)
    root = ET.Element(_q("doclang"), {"version": DOCLANG_VERSION})
    head = ET.SubElement(root, _q("head"))
    ET.SubElement(head, _q("default_resolution"), {"width": f"{document_size[0]:.0f}", "height": f"{document_size[1]:.0f}"})
    values = _metadata_values(document)
    if values:
        meta = ET.SubElement(head, _q("meta"))
        for key, value in values.items():
            ET.SubElement(meta, _q("entry"), {"name": key}).text = value

    cover = _cover_page_image(document, document_size) if include_images and include_page_images else None
    pages = getattr(document, "pages", [])
    if not pages and getattr(document, "markdown_pages", None):
        if cover is not None:
            _append_page_image(root, cover, document_size, page_webp, two_bit_images=two_bit_cover)
        for page_index, page in enumerate(document.markdown_pages, start=1):
            if page_index > 1 or cover is not None:
                ET.SubElement(root, _q("page_break"))
            _append_markdown(root, page)
        return sanitize_xml('<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode"))

    if cover is not None:
        _append_page_image(root, cover, document_size, page_webp, two_bit_images=two_bit_cover)
        ET.SubElement(root, _q("page_break"))

    for page_index, (image, blocks) in enumerate(pages, start=1):
        if page_index > 1:
            ET.SubElement(root, _q("page_break"))
        if image is None and include_images and (
            getattr(document, "page_images", None) or getattr(document, "source", None)
        ):
            from .export import page_bitmap

            image = page_bitmap(document, page_index - 1)
        page_size = (float(image.width), float(image.height)) if image is not None else document_size
        if include_images and include_page_images and image is not None:
            _append_page_image(root, image, document_size, page_webp, two_bit_images=two_bit_images)
        _append_blocks(root, blocks, page_size, document_size, include_images, two_bit_images=two_bit_images)
    return sanitize_xml('<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode"))


DOCLANG_STREAM_PAGES = 80


def _chunk(element) -> str:
    return sanitize_xml(ET.tostring(element, encoding="unicode")) + "\n"


def iter_doclang_chunks(
    document,
    *,
    include_images: bool = True,
    include_page_images: bool = True,
    page_webp: bool = False,
    two_bit_images: bool = False,
    two_bit_cover: bool = False,
):
    """Yield one DocLang fragment per page so huge documents stay out of RAM."""

    ET.register_namespace("", DOCLANG_NS)
    document_size = _document_size(document)
    root = ET.Element(_q("doclang"), {"version": DOCLANG_VERSION})
    head = ET.SubElement(root, _q("head"))
    ET.SubElement(head, _q("default_resolution"), {"width": f"{document_size[0]:.0f}", "height": f"{document_size[1]:.0f}"})
    values = _metadata_values(document)
    if values:
        meta = ET.SubElement(head, _q("meta"))
        for key, value in values.items():
            ET.SubElement(meta, _q("entry"), {"name": key}).text = value
    header = ET.tostring(root, encoding="unicode")
    closing = "</doclang>"
    if not header.endswith(closing):
        raise RuntimeError("Nie udało się otworzyć dokumentu DocLang.")
    yield sanitize_xml('<?xml version="1.0" encoding="UTF-8"?>\n' + header[: -len(closing)] + "\n")

    cover = _cover_page_image(document, document_size) if include_images and include_page_images else None
    pages = getattr(document, "pages", [])
    if not pages and getattr(document, "markdown_pages", None):
        batch = ET.Element("batch")
        if cover is not None:
            _append_page_image(batch, cover, document_size, page_webp, two_bit_images=two_bit_cover)
        for page_index, page in enumerate(document.markdown_pages, start=1):
            if page_index > 1 or cover is not None:
                ET.SubElement(batch, _q("page_break"))
            _append_markdown(batch, page)
        for element in list(batch):
            yield _chunk(element)
        yield closing + "\n"
        return

    batch = ET.Element("batch")
    if cover is not None:
        _append_page_image(batch, cover, document_size, page_webp, two_bit_images=two_bit_cover)
        ET.SubElement(batch, _q("page_break"))
    for element in list(batch):
        yield _chunk(element)

    for page_index, (image, blocks) in enumerate(pages, start=1):
        batch = ET.Element("batch")
        if page_index > 1:
            ET.SubElement(batch, _q("page_break"))
        if image is None and include_images and (
            getattr(document, "page_images", None) or getattr(document, "source", None)
        ):
            from .export import page_bitmap

            image = page_bitmap(document, page_index - 1)
        page_size = (float(image.width), float(image.height)) if image is not None else document_size
        if include_images and include_page_images and image is not None:
            _append_page_image(batch, image, document_size, page_webp, two_bit_images=two_bit_images)
        _append_blocks(batch, blocks, page_size, document_size, include_images, two_bit_images=two_bit_images)
        for element in list(batch):
            yield _chunk(element)
        del image
    yield closing + "\n"


_PNG_DATA = re.compile(r"data:image/png;base64,([A-Za-z0-9+/=]+)")


def shrink_doclang_images(
    source: Path,
    target: Path,
    *,
    min_bytes: int = 200_000,
    max_side: int = 1400,
    quality: int = 80,
    webp: bool = False,
    drop_page_images: bool = False,
) -> dict:
    """Rewrite a DocLang file, turning large page PNGs into small JPEGs.

    Used for files produced before page scans were stored as JPEG.
    """

    converted = 0
    kept = 0
    dropped = 0
    before = Path(source).stat().st_size
    with Path(source).open("r", encoding="utf-8") as reader, Path(target).open("w", encoding="utf-8") as writer:
        for line in reader:
            if drop_page_images and line.lstrip().startswith("<picture") and 'data:image/' in line:
                full_page = '<location value="0" /><location value="0" />' in line
                payload = re.search(r"base64,([A-Za-z0-9+/=]+)", line)
                if full_page and payload is not None and len(payload.group(1)) >= 100_000:
                    dropped += 1
                    continue
            if "data:image/png;base64," not in line:
                writer.write(line)
                continue

            def replace(match: re.Match) -> str:
                nonlocal converted, kept
                payload = match.group(1)
                if len(payload) < min_bytes:
                    kept += 1
                    return match.group(0)
                try:
                    with Image.open(io.BytesIO(base64.b64decode(payload))) as opened:
                        prepared = opened.convert("RGB")
                except (OSError, ValueError):
                    kept += 1
                    return match.group(0)
                prepared.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                buffer = io.BytesIO()
                if webp:
                    prepared.save(buffer, format="WEBP", quality=quality, method=4)
                    converted += 1
                    return "data:image/webp;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
                prepared.save(buffer, format="JPEG", quality=quality, optimize=True)
                converted += 1
                return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")

            writer.write(_PNG_DATA.sub(replace, line))
    return {
        "converted": converted,
        "kept": kept,
        "dropped": dropped,
        "before": before,
        "after": Path(target).stat().st_size,
    }


@contextmanager
def _huge_text_parser() -> Iterable[None]:
    """Lift libxml2's 10 MB text-node limit while validating our own output.

    Page scans are embedded as a single ``data:`` URI, which easily exceeds the
    default buffer limit; ``doclang`` builds its parser without ``huge_tree``.
    Entity and DTD protection stays enabled, so this only raises the size cap.
    """

    from lxml import etree

    from doclang import utils as doclang_utils

    original = doclang_utils._safe_xml_parser

    def parser() -> etree.XMLParser:
        return etree.XMLParser(
            resolve_entities=False,
            no_network=True,
            load_dtd=False,
            dtd_validation=False,
            huge_tree=True,
        )

    doclang_utils._safe_xml_parser = parser
    try:
        yield
    finally:
        doclang_utils._safe_xml_parser = original


class _NodeSchematron:
    """Saxon Schematron validator that feeds the document as a node, not a file.

    ``doclang`` writes the document to a ``NamedTemporaryFile(delete=True)`` and
    hands that path to Saxon. Windows refuses to reopen a file that another handle
    still holds, so every validation there failed with an I/O error. Parsing the
    same bytes into an ``XdmNode`` avoids the shared file entirely.
    """

    def validate(self, xml_path, *, schema_path, allow_empty_namespace: bool = False):
        from doclang.backends import _svrl, saxonche as backend
        from doclang.utils import _ensure_namespace, _parse_doclang_document
        from lxml import etree
        from saxonche import PySaxonProcessor

        with open(xml_path, "rb") as stream:
            document = _parse_doclang_document(stream)
        if allow_empty_namespace:
            document = _ensure_namespace(document)
        root = document.getroot() if hasattr(document, "getroot") else document
        xml = etree.tostring(root, encoding="unicode")

        with PySaxonProcessor(license=False) as processor:
            node = processor.parse_xml(xml_text=xml)
            stylesheet = backend._transpile_schematron_to_xslt(schema_path)
            executable = processor.new_xslt30_processor().compile_stylesheet(
                stylesheet_text=stylesheet
            )
            result = executable.transform_to_string(xdm_node=node)
        if not result:
            return []
        return _svrl._svrl_failed_asserts_to_violations(etree.fromstring(result.encode("utf-8")))


def validate_doclang(xml: str) -> None:
    """Validate DocLang XML with the full XSD and Schematron rules."""

    from doclang import ValidationError, validate

    handle, path = tempfile.mkstemp(suffix=".dclg")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(xml)
        try:
            with _huge_text_parser():
                validate(path, schematron=_NodeSchematron())
        except ValidationError as error:
            raise DocLangValidationError(str(error)) from error
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _etext(element) -> str:
    parts = [element.text or ""]
    for child in list(element):
        parts.append(_render_inline_et(child))
        parts.append(child.tail or "")
    return "".join(parts)


def _render_inline_et(node) -> str:
    from html import escape as html_escape

    name = _local(node.tag)
    content = _etext(node)
    if name == "italic":
        return f"<em>{content}</em>"
    if name == "bold":
        return f"<strong>{content}</strong>"
    if name == "code":
        return f"<code>{content}</code>"
    return html_escape(content)


def _etext_escaped(element) -> str:
    from html import escape as html_escape

    parts = [html_escape(element.text or "")]
    for child in list(element):
        parts.append(_render_inline_et(child))
        parts.append(html_escape(child.tail or ""))
    return "".join(parts)


_LIST_HEADER_ELEMENTS = {
    "location",
    "label",
    "thread",
    "xref",
    "href",
    "layer",
    "caption",
    "description",
    "summary",
    "custom",
}


def _render_list(element) -> str:
    from html import escape as html_escape

    tag = "ol" if element.get("class") == "ordered" else "ul"
    items: list[tuple[str, list[str]]] = []
    text: list[str] = []
    nested: list[str] = []

    def flush() -> None:
        value = "".join(text).strip()
        if value or nested:
            items.append((value, list(nested)))
        text.clear()
        nested.clear()

    for child in list(element):
        name = _local(child.tag)
        if name == "ldiv":
            flush()
            continue
        if name == "list":
            nested.append(_render_list(child))
            continue
        if name in _LIST_HEADER_ELEMENTS:
            continue
        text.append(_etext(child))
        if child.tail:
            text.append(html_escape(child.tail))
    flush()
    body = "".join(f"<li>{value}{''.join(children)}</li>" for value, children in items)
    return f"<{tag}>{body}</{tag}>"


def doclang_to_html(xml: str, *, include_page_furniture: bool = False) -> str:
    """Render DocLang XML as semantic, reflowable HTML for re-export."""

    from html import escape as html_escape

    root = ET.fromstring(xml)
    parts: list[str] = []

    def render(element) -> None:
        name = _local(element.tag)
        if name == "page_break":
            parts.append('<hr class="page-break">')
            return
        if name == "heading":
            level = max(1, min(6, int(element.get("level", "1"))))
            parts.append(f"<h{level}>{_etext_escaped(element)}</h{level}>")
            return
        if name == "text":
            parts.append(f"<p>{_etext_escaped(element)}</p>")
            return
        if name == "list":
            parts.append(_render_list(element))
            return
        if name in {"page_header", "page_footer"}:
            if include_page_furniture:
                parts.append(f'<p class="{name}">{_etext_escaped(element)}</p>')
            return
        if name == "table":
            rows: list[list[str]] = []
            row: list[str] = []
            cell: list[str] = []

            def flush_cell() -> None:
                if cell:
                    row.append("".join(cell).strip())
                    cell.clear()

            def flush_row() -> None:
                flush_cell()
                if row:
                    rows.append(list(row))
                    row.clear()

            for child in list(element):
                cname = _local(child.tag)
                if cname in {"ched", "fcel"}:
                    flush_cell()
                    if child.tail:
                        cell.append(child.tail)
                elif cname == "nl":
                    flush_row()
                elif cname == "text":
                    cell.append(_etext_escaped(child))
                    if child.tail:
                        cell.append(child.tail)
            flush_row()
            body = "".join(
                "<tr>" + "".join(f"<td>{html_escape(value)}</td>" for value in row) + "</tr>"
                for row in rows
            )
            parts.append(f"<table>{body}</table>")
            return
        if name == "picture":
            source = element.find(_q("src"))
            if source is not None:
                parts.append(f'<img src="{html_escape(source.get("uri", ""))}" alt="">')
            return
        if name == "formula":
            parts.append(f"<p><code>{_etext_escaped(element)}</code></p>")
            return
        for child in list(element):
            render(child)

    render(root)
    return "\n".join(part for part in parts if part)



def _inline_html(element) -> str:
    from html import escape as html_escape

    parts = [html_escape(element.text or "")]
    for child in list(element):
        name = _local(child.tag)
        content = _inline_html(child)
        if name == "italic":
            parts.append(f"<i>{content}</i>")
        elif name == "bold":
            parts.append(f"<b>{content}</b>")
        elif name == "code":
            parts.append(f"<code>{content}</code>")
        elif name == "src":
            parts.append("")
        else:
            parts.append(content)
        parts.append(html_escape(child.tail or ""))
    return "".join(parts)


def _location_bbox(element) -> list[float]:
    values = []
    for child in list(element):
        if _local(child.tag) == "location":
            try:
                values.append(float(child.get("value", "0")))
            except ValueError:
                values.append(0.0)
    return values[:4] if len(values) == 4 else []


def _list_html(element) -> str:
    from html import escape as html_escape

    tag = "ol" if element.get("class") == "ordered" else "ul"
    items: list[tuple[str, list[str]]] = []
    text: list[str] = []
    nested: list[str] = []

    def flush() -> None:
        value = "".join(text).strip()
        if value or nested:
            items.append((value, list(nested)))
        text.clear()
        nested.clear()

    for child in list(element):
        name = _local(child.tag)
        if name == "ldiv":
            flush()
            continue
        if name == "list":
            nested.append(_list_html(child))
            continue
        if name in _LIST_HEADER_ELEMENTS:
            continue
        text.append(_inline_html(child))
        if child.tail:
            text.append(html_escape(child.tail))
    flush()
    body = "".join(f"<li>{value}{''.join(children)}</li>" for value, children in items)
    return f"<{tag}>{body}</{tag}>"


def _table_html(element) -> str:
    rows: list[list[str]] = []
    row: list[str] = []
    cell: list[str] = []
    for child in list(element):
        name = _local(child.tag)
        if name in {"ched", "fcel", "ecel", "rhed", "corn", "srow", "lcel", "ucel", "xcel"}:
            if cell:
                row.append("".join(cell).strip())
                cell.clear()
            if child.tail:
                cell.append(child.tail)
        elif name == "nl":
            if cell:
                row.append("".join(cell).strip())
                cell.clear()
            if row:
                rows.append(list(row))
                row.clear()
        elif name == "text":
            cell.append(_inline_html(child))
            if child.tail:
                cell.append(child.tail)
    if cell:
        row.append("".join(cell).strip())
    if row:
        rows.append(list(row))
    return "<table>" + "".join(
        "<tr>" + "".join(f"<td>{value}</td>" for value in values) + "</tr>" for values in rows
    ) + "</table>"


def doclang_to_export(xml: str, name: str):
    """Build an ExportDocument from DocLang XML, preserving images and structure."""

    from .export import DocumentMetadata, ExportDocument

    root = ET.fromstring(xml)
    width = 1200.0
    height = 1700.0
    head = root.find(_q("head"))
    if head is not None:
        resolution = head.find(_q("default_resolution"))
        if resolution is not None:
            try:
                width = float(resolution.get("width", width))
                height = float(resolution.get("height", height))
            except ValueError:
                pass
    pages: list[tuple[object, list]] = []
    blocks: list = []
    order = 0

    def flush_page() -> None:
        nonlocal blocks, order
        if blocks:
            pages.append((None, blocks))
        blocks = []
        order = 0

    def add(label: str, html: str, bbox: list[float], **extra) -> None:
        nonlocal order
        block = type("DocLangBlock", (), {})()
        block.label = label
        block.html = html
        block.reading_order = order
        block.bbox = bbox or [0.0, 0.0, 0.0, 0.0]
        block.polygon = [[block.bbox[0], block.bbox[1]], [block.bbox[2], block.bbox[1]], [block.bbox[2], block.bbox[3]], [block.bbox[0], block.bbox[3]]]
        block.skipped = False
        block.error = False
        block.page_width = int(width)
        block.page_height = int(height)
        for key, value in extra.items():
            setattr(block, key, value)
        blocks.append(block)
        order += 1

    for element in list(root):
        name_tag = _local(element.tag)
        if name_tag in {"head"}:
            continue
        if name_tag == "page_break":
            flush_page()
            continue
        bbox = _location_bbox(element)
        if name_tag == "heading":
            level = max(1, min(6, int(element.get("level", "1"))))
            add("SectionHeader", f"<h{level}>{_inline_html(element)}</h{level}>", bbox)
        elif name_tag == "text":
            add("Text", f"<p>{_inline_html(element)}</p>", bbox)
        elif name_tag == "list":
            add("ListGroup", _list_html(element), bbox)
        elif name_tag == "table":
            add("Table", _table_html(element), bbox)
        elif name_tag == "picture":
            source = element.find(_q("src"))
            uri = source.get("uri", "") if source is not None else ""
            if uri:
                add("Picture", f'<img src="{uri}">', bbox, image_src=uri, crop=None)
        elif name_tag == "formula":
            add("Equation", f"<p>{_inline_html(element)}</p>", bbox)
        elif name_tag == "page_header":
            add("PageHeader", f"<p>{_inline_html(element)}</p>", bbox)
        elif name_tag == "page_footer":
            add("PageFooter", f"<p>{_inline_html(element)}</p>", bbox)
    flush_page()
    if not pages:
        pages = [(None, [])]
    metadata = DocumentMetadata(title=Path(name).stem)
    values = _metadata_from_head(head)
    if values:
        metadata = replace(metadata, **values)
    return ExportDocument(name=name, pages=pages, layout=False, metadata=metadata, cover=None)

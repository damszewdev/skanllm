from __future__ import annotations

import base64
import contextlib
import io
import json
import mmap
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, replace
from html import escape
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Iterable
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup, NavigableString
from PIL import Image, ImageDraw

from .markdown import blocks_to_markdown, normalize_list_html, normalize_list_markers
from .image_ops import quantize_two_bit

IMAGE_LABELS = {"picture", "figure", "diagram", "image", "header_image", "footer_image"}
PANDOC_FORMATS = {"docx", "odt", "epub"}
EXPORT_FORMATS = {"markdown", "html", "doclang", "pdf", *PANDOC_FORMATS}


class ExportError(RuntimeError):
    pass


@dataclass(frozen=True)
class DocumentMetadata:
    kind: str = ""
    title: str = ""
    author: str = ""
    publisher: str = ""
    year: str = ""
    identifier: str = ""
    language: str = "pl"
    cover: str = ""

    def fields(self) -> dict[str, str]:
        return {
            "type": self.kind,
            "title": self.title,
            "author": self.author,
            "publisher": self.publisher,
            "date": self.year,
            "identifier": self.identifier,
            "lang": self.language,
        }


@dataclass
class ExportDocument:
    name: str
    pages: list[tuple[Image.Image | None, list]]
    markdown_pages: list[str] | None = None
    layout: bool = True
    toc_entries: list["TocEntry"] | None = None
    pdf_toc: list["TocEntry"] | None = None
    metadata: DocumentMetadata | None = None
    cover: Image.Image | None = None
    cover_path: Path | None = None
    page_images: list[Path] | None = None
    source: Path | None = None
    source_dpi: int = 192
    raw_text_pages: list[str] | None = None


class LazyExportDocument:
    """Reference to a finished session document, loaded only when actually needed."""

    is_deferred = True

    def __init__(self, loader: Callable[[], ExportDocument], name: str, metadata: DocumentMetadata | None = None):
        object.__setattr__(self, "_loader", loader)
        object.__setattr__(self, "_resolved", None)
        object.__setattr__(self, "_overrides", {"metadata": metadata} if metadata is not None else {})
        object.__setattr__(self, "name", name)

    def resolve(self) -> ExportDocument:
        resolved = object.__getattribute__(self, "_resolved")
        if resolved is None:
            resolved = object.__getattribute__(self, "_loader")()
            name = object.__getattribute__(self, "name")
            if resolved.name != name:
                resolved.name = name
            for key, value in object.__getattribute__(self, "_overrides").items():
                setattr(resolved, key, value)
            object.__setattr__(self, "_resolved", resolved)
        return resolved

    def release(self) -> None:
        object.__setattr__(self, "_resolved", None)

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)
        overrides = object.__getattribute__(self, "_overrides")
        if name in overrides:
            return overrides[name]
        return getattr(self.resolve(), name)

    def __setattr__(self, name: str, value) -> None:
        if name in {"_loader", "_resolved", "_overrides", "name"} or name.startswith("_"):
            object.__setattr__(self, name, value)
            return
        resolved = object.__getattribute__(self, "_resolved")
        if resolved is None and name == "metadata":
            object.__getattribute__(self, "_overrides")[name] = value
            return
        if resolved is not None:
            setattr(resolved, name, value)
        else:
            setattr(self.resolve(), name, value)


@dataclass(frozen=True)
class TocEntry:
    level: int
    text: str
    anchor: str
    page: int | None = None


_IMAGE_PLACEHOLDER_LINE = re.compile(r"^\s*\*\[Obraz[^\]]*\]\*\s*$", re.MULTILINE)


def _raw_page_text(text: str) -> str:
    return _IMAGE_PLACEHOLDER_LINE.sub("", str(text or "")).strip()


def document_raw_text_pages(document: ExportDocument) -> list[str]:
    """Raw OCR text per page, captured before any fix or AI edit."""

    if document.markdown_pages is not None:
        return [_raw_page_text(page) for page in document.markdown_pages]
    return [_raw_page_text(blocks_to_markdown(blocks)) for _, blocks in document.pages]


def safe_stem(name: str) -> str:
    stem = Path(name).stem or "dokument"
    stem = re.sub(r"[^\w.-]+", "_", stem, flags=re.UNICODE).strip("._")
    return stem or "dokument"


def metadata_values(metadata: DocumentMetadata | None) -> dict[str, str]:
    if metadata is None:
        return {}
    return {key: value.strip() for key, value in metadata.fields().items() if value and value.strip()}


def metadata_frontmatter(metadata: DocumentMetadata | None) -> str:
    values = metadata_values(metadata)
    if not values:
        return ""
    lines = ["---"]
    lines.extend(f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in values.items())
    lines.extend(["---", ""])
    return "\n".join(lines)


def _merge_metadata(preferred: DocumentMetadata | None, fallback: DocumentMetadata | None) -> DocumentMetadata | None:
    """Keep generated values when the user left their field empty."""

    if preferred is None or fallback is None:
        return preferred or fallback
    values = {}
    for name in ("kind", "title", "author", "publisher", "year", "identifier", "language", "cover"):
        chosen = str(getattr(preferred, name, "") or "").strip()
        values[name] = chosen or str(getattr(fallback, name, "") or "").strip()
    return DocumentMetadata(**values)


def _metadata_from_documents(documents: list[ExportDocument]) -> DocumentMetadata | None:
    return next((document.metadata for document in documents if document.metadata is not None), None)


def _meta_content(soup, name: str) -> str:
    tag = soup.find("meta", attrs={"name": name})
    return str(tag.get("content", "")).strip() if tag else ""


def _image_from_data_uri(value: str) -> Image.Image | None:
    match = re.match(r"data:image/[^;]+;base64,(.+)", value, flags=re.DOTALL)
    if match is None:
        return None
    try:
        return Image.open(io.BytesIO(base64.b64decode(match.group(1)))).convert("RGB")
    except Exception:
        return None


def import_html_document(name: str, content: bytes | str) -> ExportDocument:
    text = content.decode("utf-8", errors="replace") if isinstance(content, bytes) else str(content)
    soup = BeautifulSoup(text, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    language = str(soup.html.get("lang", "pl")) if soup.html else "pl"
    metadata = DocumentMetadata(
        kind=_meta_content(soup, "document-type"),
        title=title or Path(name).stem,
        author=_meta_content(soup, "author"),
        publisher=_meta_content(soup, "dcterms.publisher"),
        year=_meta_content(soup, "dcterms.issued"),
        identifier=_meta_content(soup, "identifier"),
        language=language or "pl",
    )
    sections = soup.find_all("section", class_=lambda value: value and "ocr-page" in value)
    pages = []
    for section in sections or [soup.body or soup]:
        articles = section.find_all("article", class_=lambda value: value and "ocr-block" in value)
        has_toc = section.find("nav", class_="skanllm-toc") is not None
        if not articles and not has_toc:
            continue
        blocks = []
        page_width = 0.0
        page_height = 0.0
        if has_toc:
            blocks.append(SimpleNamespace(
                label="TOCPlaceholder",
                html="",
                reading_order=0,
                bbox=[0.0, 0.0, 0.0, 0.0],
                polygon=[],
                skipped=False,
                error=False,
                page_width=0,
                page_height=0,
                imported=True,
            ))
        for order, article in enumerate(articles, start=1 if has_toc else 0):
            label = str(article.get("data-label", "Text") or "Text")
            bbox_value = str(article.get("data-bbox", "") or "")
            try:
                bbox = [float(item) for item in bbox_value.split()[:4]]
            except ValueError:
                bbox = []
            if len(bbox) != 4:
                bbox = [0.0, 0.0, 0.0, 0.0]
            block = SimpleNamespace(
                label=label,
                html="".join(str(child) for child in article.contents).strip(),
                reading_order=order,
                bbox=bbox,
                polygon=[[bbox[0], bbox[1]], [bbox[2], bbox[1]], [bbox[2], bbox[3]], [bbox[0], bbox[3]]],
                skipped=False,
                error=False,
                page_width=0,
                page_height=0,
                imported=True,
            )
            if label.lower().rstrip("+") in IMAGE_LABELS:
                image_tag = article.find("img")
                if image_tag is not None:
                    source = str(image_tag.get("src", "") or "")
                    if re.match(r"^data:image/(?:png|jpe?g|webp|gif);base64,[A-Za-z0-9+/=]+$", source):
                        block.image_src = source
                    crop = _image_from_data_uri(source)
                    if crop is not None:
                        block.crop = crop
                width = re.search(r"width:\s*([\d.]+)%", str(article.get("style", "")))
                if width:
                    block.width_percent = float(width.group(1))
            blocks.append(block)
            page_width = max(page_width, bbox[2])
            page_height = max(page_height, bbox[3])
        for block in blocks:
            block.page_width = int(page_width or 1200)
            block.page_height = int(page_height or 1700)
        pages.append((None, blocks))
    if not pages:
        body = soup.body or soup
        html = "".join(str(child) for child in body.contents).strip()
        pages = [(None, [SimpleNamespace(
            label="Text",
            html=html,
            reading_order=0,
            bbox=[0.0, 0.0, 1200.0, 1700.0],
            polygon=[[0.0, 0.0], [1200.0, 0.0], [1200.0, 1700.0], [0.0, 1700.0]],
            skipped=False,
            error=False,
            page_width=1200,
            page_height=1700,
            imported=True,
        )])]
    pdf_toc = None
    script = soup.find("script", id="skanllm-pdf-toc")
    if script is not None and script.string:
        try:
            from .toc import PdfTocEntry, assign_anchors

            data = json.loads(script.string)
            entries = [
                PdfTocEntry(level=int(item.get("level", 1)), title=str(item.get("title", "")).strip(), page=item.get("page"))
                for item in data
                if isinstance(item, dict) and str(item.get("title", "")).strip()
            ]
            pdf_toc = assign_anchors(entries) or None
        except (ValueError, TypeError, json.JSONDecodeError):
            pdf_toc = None
    return ExportDocument(name=name, pages=pages, layout=False, metadata=metadata, pdf_toc=pdf_toc)


def _pandoc_metadata_args(metadata: DocumentMetadata | None) -> list[str]:
    return [f"--metadata={key}:{value}" for key, value in metadata_values(metadata).items()]


def _sanitize_html(value: str) -> str:
    soup = BeautifulSoup(normalize_list_html(normalize_list_markers(value)), "html.parser")
    for tag in soup(["script", "style", "iframe", "object", "embed", "link", "meta", "form", "input", "button", "img", "video", "audio", "source"]):
        tag.decompose()
    for tag in soup.find_all("math"):
        latex = tag.get_text(" ", strip=True)
        tag.replace_with(NavigableString(f"\\({latex}\\)"))
    allowed = {"colspan", "rowspan", "align", "valign", "dir", "lang", "id", "href"}
    for tag in soup.find_all(True):
        for attribute in list(tag.attrs):
            name = attribute.lower()
            if name.startswith("on") or name not in allowed:
                del tag.attrs[attribute]
            elif name == "id" and not re.fullmatch(r"[A-Za-z][\w:-]*", str(tag[attribute])):
                del tag.attrs[attribute]
            elif name == "href":
                value = str(tag[attribute]).strip()
                if value and not re.match(r"^(?:https?:|mailto:|#|/|\.{0,2}/)", value, re.IGNORECASE):
                    del tag.attrs[attribute]
    return str(soup)


def _crop_block(image: Image.Image, polygon: list[list[float]]) -> Image.Image | None:
    xs = [point[0] for point in polygon]
    ys = [point[1] for point in polygon]
    padding = 4
    x0 = max(0, int(min(xs)) - padding)
    y0 = max(0, int(min(ys)) - padding)
    x1 = min(image.width, int(max(xs)) + padding)
    y1 = min(image.height, int(max(ys)) + padding)
    if x1 <= x0 or y1 <= y0:
        return None
    crop = image.crop((x0, y0, x1, y1)).convert("RGBA")
    mask = Image.new("L", crop.size, 0)
    points = [(float(x) - x0, float(y) - y0) for x, y in polygon]
    ImageDraw.Draw(mask).polygon(points, fill=255)
    crop.putalpha(mask)
    return crop


def page_bitmap(document: ExportDocument, page_index: int) -> Image.Image | None:
    """Return a page bitmap, loading it from disk only when needed."""

    pages = getattr(document, "pages", None) or []
    if 0 <= page_index < len(pages):
        image = pages[page_index][0]
        if image is not None:
            return image
    paths = getattr(document, "page_images", None) or []
    if 0 <= page_index < len(paths) and paths[page_index]:
        try:
            with Image.open(Path(paths[page_index])) as opened:
                return opened.convert("RGB")
        except OSError:
            pass
    source = getattr(document, "source", None)
    if source is not None:
        try:
            from .djvu import load_pages

            rendered = load_pages(
                Path(source),
                int(getattr(document, "source_dpi", 192) or 192),
                page_range=[page_index],
            )
            return rendered[0] if rendered else None
        except Exception:
            return None
    return None


def _image_data(crop: Image.Image | bytes, *, two_bit_images: bool = False) -> str:
    if isinstance(crop, (bytes, bytearray)):
        if not two_bit_images:
            return "data:image/png;base64," + base64.b64encode(bytes(crop)).decode("ascii")
        try:
            crop = Image.open(io.BytesIO(bytes(crop)))
        except Exception:
            return "data:image/png;base64," + base64.b64encode(bytes(crop)).decode("ascii")
    if two_bit_images:
        crop = quantize_two_bit(crop, output=True)
    buffer = io.BytesIO()
    crop.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


_PNG_DATA_URI = re.compile(r"data:image/png;base64,([A-Za-z0-9+/=]+)")


def _html_images_to_webp(html: str) -> str:
    matches = list(_PNG_DATA_URI.finditer(html))
    if not matches:
        return html
    executable = shutil.which("caesiumclt") or shutil.which("caesiumctl")
    if not executable:
        raise ExportError("Nie znaleziono caesiumclt. Zainstaluj CaesiumCLT lub wyłącz WebP w ustawieniach.")
    with tempfile.TemporaryDirectory(prefix="skanllm-webp-") as directory:
        root = Path(directory)
        source = root / "source"
        output = root / "output"
        source.mkdir()
        output.mkdir()
        files = []
        for index, match in enumerate(matches, start=1):
            target = source / f"image-{index:04d}.png"
            target.write_bytes(base64.b64decode(match.group(1)))
            files.append(target)
        result = subprocess.run(
            [
                executable,
                "-q",
                "85",
                "--format",
                "webp",
                "-O",
                "all",
                "-Q",
                "2",
                "-o",
                str(output),
                *[str(path) for path in files],
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            details = (result.stderr or result.stdout).strip()
            raise ExportError(f"CaesiumCLT nie utworzył WebP: {details}")
        parts = []
        position = 0
        for index, match in enumerate(matches, start=1):
            target = output / f"image-{index:04d}.webp"
            if not target.is_file():
                raise ExportError(f"CaesiumCLT nie utworzył pliku {target.name}.")
            parts.append(html[position : match.start()])
            parts.append("data:image/webp;base64," + base64.b64encode(target.read_bytes()).decode("ascii"))
            position = match.end()
        parts.append(html[position:])
    return "".join(parts)


def _block_bbox(block) -> list[float]:
    bbox = getattr(block, "bbox", None)
    if bbox is not None:
        return [float(value) for value in bbox]
    xs = [point[0] for point in block.polygon]
    ys = [point[1] for point in block.polygon]
    return [min(xs), min(ys), max(xs), max(ys)]


def _render_block(
    block,
    image: Image.Image | None,
    page_number: int,
    block_number: int,
    *,
    include_images: bool = True,
    reflow: bool = False,
    two_bit_images: bool = False,
) -> str:
    label = str(getattr(block, "label", "Text"))
    key = label.lower().rstrip("+")
    if getattr(block, "error", False):
        return '<div class="ocr-error">Błąd rozpoznawania tego bloku.</div>'
    if key in IMAGE_LABELS:
        if not include_images:
            return ""
        crop = getattr(block, "crop", None)
        if crop is None and image is not None:
            crop = _crop_block(image, block.polygon)
        if crop is None:
            return ""
        width = getattr(block, "width_percent", None)
        if width is None and image is not None:
            x0, _, x1, _ = _block_bbox(block)
            width = (x1 - x0) / image.width * 100
        width = max(1.0, min(100.0, float(width))) if width else None
        width_attr = f' width="{width:.2f}%"' if width is not None else ""
        style_attr = f' style="width:{width:.2f}%;max-width:100%;height:auto"' if reflow and width is not None else ""
        description = str(getattr(block, "description", "") or "").strip()
        alt = escape(description or f"Obraz {page_number}.{block_number}")
        source_uri = str(getattr(block, "image_src", "") or "")
        if two_bit_images and source_uri.startswith("data:image/") and "," in source_uri:
            try:
                decoded = Image.open(io.BytesIO(base64.b64decode(source_uri.split(",", 1)[1])))
                source_uri = _image_data(decoded, two_bit_images=True)
            except Exception:
                source_uri = ""
        if not re.match(r"^data:image/(?:png|jpe?g|webp|gif);base64,[A-Za-z0-9+/=]+$", source_uri):
            crop_source = quantize_two_bit(crop, output=True) if two_bit_images else crop
            source_uri = _image_data(crop_source, two_bit_images=False)
        source = f'<img src="{source_uri}" alt="{alt}"{width_attr}{style_attr}>'
        if description:
            return f"<figure>{source}<figcaption>{escape(description)}</figcaption></figure>"
        return source
    if getattr(block, "skipped", False):
        return ""
    html = str(getattr(block, "html", "")).strip()
    text = str(getattr(block, "text", "")).strip()
    if not html and not text:
        return ""
    if key in {"equation", "formula"}:
        latex = BeautifulSoup(html or text, "html.parser").get_text(" ", strip=True).strip()
        if not latex:
            return ""
        if latex.startswith("$$") and latex.endswith("$$") and len(latex) > 4:
            latex = latex[2:-2].strip()
        elif latex.startswith("$") and latex.endswith("$") and len(latex) > 2:
            latex = latex[1:-1].strip()
        return f'<div class="equation">$$\n{escape(latex)}\n$$</div>'
    if not html:
        html = _sanitize_html(text)
    return _sanitize_html(html)


HTML_CSS = """
:root { color-scheme: light; font-family: ui-serif, Georgia, serif; color: #20251f; background: #e8e5dc; }
body { margin: 0; padding: 24px; }
h1.document-title { margin: 32px 0 16px; font-size: 28px; }
.document-meta { max-width: 1100px; margin: -8px auto 28px; color: #555; font-size: 16px; }
.skanllm-toc { max-width: 1100px; margin: 0 auto 28px; padding: 20px 24px; background: white; box-shadow: 0 2px 12px #0002; }
.skanllm-toc h1 { margin: 0 0 12px; font-size: 24px; }
.skanllm-toc ul { list-style: none; margin: 0; padding: 0; }
.skanllm-toc ul ul { margin-left: 18px; }
.skanllm-toc li { margin: 6px 0; }
.skanllm-toc .toc-line { display: flex; justify-content: space-between; gap: 16px; }
.skanllm-toc .toc-page { color: #666; white-space: nowrap; }
.cover-page { max-width: 1100px; margin: 0 auto 28px; background: white; box-shadow: 0 2px 12px #0002; break-after: page; }
.cover-page img { display: block; width: 100%; height: auto; }
.ocr-page { position: relative; width: min(100%, 1100px); margin: 0 auto 28px; background: white; box-shadow: 0 2px 12px #0002; overflow: hidden; }
.ocr-page.reflow { position: static; overflow: visible; box-shadow: none; }
.ocr-block { position: absolute; overflow: visible; font-size: 12px; line-height: 1.35; }
.reflow .ocr-block { position: static; margin-bottom: 12px; font-size: 16px; }
.ocr-block img { display: block; width: 100%; height: 100%; object-fit: contain; }
.reflow .ocr-block img { width: auto; max-width: 100%; height: auto; }
.ocr-block table { width: 100%; border-collapse: collapse; }
.ocr-block th, .ocr-block td { border: 1px solid #777; padding: 3px; vertical-align: top; }
.ocr-block h1, .ocr-block h2, .ocr-block h3, .ocr-block h4, .ocr-block h5, .ocr-block h6 { margin: 0 0 6px; font-size: 1.25em; }
.ocr-block p { margin: 0 0 6px; }
.ocr-block figure { margin: 0; }
.ocr-block figcaption { margin-top: 6px; font-size: 0.9em; color: #555; }
.equation { white-space: pre-wrap; font-family: ui-serif, Georgia, serif; }
.ocr-error { color: #9b342b; font-weight: 600; }
@media print { body { padding: 0; background: white; } .ocr-page { width: 100%; margin: 0; box-shadow: none; break-after: page; } }
"""


def _markdown_pages_html(pages: list[str]) -> str:
    source = "\n\n".join(
        f"::: {{.ocr-page .reflow}}\n\n::: {{.ocr-block}}\n\n{page}\n\n:::\n\n:::"
        for page in pages
    )
    try:
        return _pandoc_markdown_html(source)
    except ExportError:
        return "\n".join(
            f'<section class="ocr-page reflow" data-page="{number}"><div class="ocr-block"><pre>{escape(page)}</pre></div></section>'
            for number, page in enumerate(pages, start=1)
        )


def _toc_html(entries: list[TocEntry], *, include_pages: bool = True) -> str:
    tree: list[tuple[TocEntry, list]] = []
    stack: list[tuple[int, list]] = [(0, tree)]
    for entry in entries:
        level = max(1, min(6, entry.level))
        while len(stack) > 1 and stack[-1][0] >= level:
            stack.pop()
        children: list[tuple[TocEntry, list]] = []
        stack[-1][1].append((entry, children))
        stack.append((level, children))

    def render(items: list[tuple[TocEntry, list]]) -> str:
        output = []
        for entry, children in items:
            page = f'<span class="toc-page">str. {entry.page}</span>' if include_pages and entry.page is not None else ""
            nested = render(children) if children else ""
            output.append(
                f'<li><div class="toc-line"><a href="#{escape(entry.anchor, quote=True)}">'
                f"{escape(entry.text)}</a>{page}</div>{nested}</li>"
            )
        return "<ul>" + "".join(output) + "</ul>"

    return '<nav class="skanllm-toc" aria-label="Spis treści"><h1>Spis treści</h1>' + render(tree) + "</nav>"


def render_html(
    title: str,
    documents: Iterable[ExportDocument],
    *,
    layout: bool = True,
    webp_images: bool = False,
    two_bit_images: bool = False,
    include_images: bool = True,
    toc_pages: bool = True,
    toc: bool = True,
) -> str:
    documents = list(documents)
    metadata = _metadata_from_documents(documents)
    values = metadata_values(metadata)
    document_title = values.get("title", title)
    language = values.get("lang", "pl")
    meta_tags = [
        f'<meta name="{name}" content="{escape(value, quote=True)}">'
        for name, value in (
            ("author", values.get("author", "")),
            ("dcterms.publisher", values.get("publisher", "")),
            ("dcterms.issued", values.get("date", "")),
            ("identifier", values.get("identifier", "")),
            ("document-type", values.get("type", "")),
        )
        if value
    ]
    parts = [
        "<!doctype html>",
        f'<html lang="{escape(language, quote=True)}"><head><meta charset="utf-8">',
        *meta_tags,
        f"<title>{escape(document_title)}</title><style>{HTML_CSS}</style>",
    ]
    pdf_toc = next((getattr(item, "pdf_toc", None) for item in documents if getattr(item, "pdf_toc", None)), None)
    if pdf_toc:
        payload = [{"level": entry.level, "title": entry.text, "page": entry.page} for entry in pdf_toc]
        parts.append(
            '<script type="application/json" id="skanllm-pdf-toc">'
            + json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
            + "</script>"
        )
    parts.append("</head><body>")
    for document_index, document in enumerate(documents):
        heading = values.get("title", "") if document_index == 0 and values.get("title") else document.name
        parts.append(f'<h1 class="document-title">{escape(heading)}</h1>')
        if document_index == 0:
            details = " · ".join(
                values[key]
                for key in ("author", "publisher", "date")
                if values.get(key)
            )
            if details:
                parts.append(f'<p class="document-meta">{escape(details)}</p>')
        has_toc_placeholder = any(
            str(getattr(block, "label", "")) == "TOCPlaceholder"
            for _, blocks in getattr(document, "pages", [])
            for block in blocks
        )
        if toc and document.toc_entries and not has_toc_placeholder:
            parts.append(_toc_html(document.toc_entries, include_pages=toc_pages))
        if document.markdown_pages is not None:
            parts.append(_markdown_pages_html(document.markdown_pages))
            continue
        lazy_pages = bool(getattr(document, "page_images", None) or getattr(document, "source", None))
        document_layout = layout and (document.layout or (include_images and lazy_pages))
        for page_number, (image, blocks) in enumerate(document.pages, start=1):
            if image is None and include_images and lazy_pages:
                image = page_bitmap(document, page_number - 1)
            page_class = "ocr-page" if document_layout else "ocr-page reflow"
            style = ""
            if document_layout and image is not None:
                style = f' style="aspect-ratio:{image.width}/{image.height}"'
            parts.append(f'<section class="{page_class}" data-page="{page_number}"{style}>')
            for block_number, block in enumerate(sorted(blocks, key=lambda item: item.reading_order), start=1):
                if str(getattr(block, "label", "")) == "TOCPlaceholder":
                    if toc and document.toc_entries:
                        parts.append(_toc_html(document.toc_entries, include_pages=toc_pages))
                    continue
                if str(getattr(block, "label", "")) == "TOCBlank":
                    continue
                content = _render_block(
                    block,
                    image,
                    page_number,
                    block_number,
                    include_images=include_images,
                    reflow=not document_layout,
                    two_bit_images=two_bit_images,
                )
                if not content:
                    continue
                x0, y0, x1, y1 = _block_bbox(block)
                attrs = [
                    f'class="ocr-block"',
                    f'data-label="{escape(str(block.label))}"',
                    f'data-bbox="{x0:.2f} {y0:.2f} {x1:.2f} {y1:.2f}"',
                ]
                if document_layout and image is not None:
                    left = x0 / image.width * 100
                    top = y0 / image.height * 100
                    width = (x1 - x0) / image.width * 100
                    height = (y1 - y0) / image.height * 100
                    attrs.append(f'style="left:{left:.4f}%;top:{top:.4f}%;width:{width:.4f}%;height:{height:.4f}%"')
                parts.append(f"<article {' '.join(attrs)}>{content}</article>")
            parts.append("</section>")
    parts.append("</body></html>")
    html = "\n".join(parts)
    return _html_images_to_webp(html) if webp_images and not two_bit_images else html


COVER_PAGE = ""
_COVER_MAX_BYTES = 40 * 1024 * 1024


def cover_from_source(source: str) -> Image.Image | None:
    """Load a cover picked by the user: ``file:/path`` or ``url:https://...``."""

    source = str(source or "").strip()
    if not source:
        return None
    try:
        if source.startswith("url:"):
            request = Request(source[4:].strip(), headers={"User-Agent": "skanllm"})
            with urlopen(request, timeout=20) as response:
                data = response.read(_COVER_MAX_BYTES)
        elif source.startswith("file:"):
            data = Path(source[5:].strip()).expanduser().read_bytes()
        else:
            return None
        if not data:
            return None
        with Image.open(io.BytesIO(data)) as image:
            return image.convert("RGB")
    except (OSError, ValueError) as error:
        raise ExportError(f"Nie udało się wczytać okładki: {error}") from error


def document_cover(metadata: DocumentMetadata | None, documents: Iterable["ExportDocument"]) -> Image.Image | None:
    """Cover precedence: user choice, first scanned page, then an imported page scan.

    A picture recognised by OCR inside the text is never used as a cover.
    """

    documents = list(documents)
    chosen = cover_from_source(str(getattr(metadata, "cover", "") or ""))
    if chosen is not None:
        return chosen
    for document in documents:
        pages = getattr(document, "pages", None) or []
        if pages and pages[0][0] is not None:
            return pages[0][0]
    for document in documents:
        cover = getattr(document, "cover", None)
        if cover is not None:
            return cover
        cover_path = getattr(document, "cover_path", None)
        if cover_path:
            try:
                with Image.open(Path(cover_path)) as opened:
                    return opened.convert("RGB")
            except OSError:
                pass
    return None


def _insert_cover_page(html: str, image: Image.Image | None, output_format: str, *, two_bit_cover: bool = False) -> str:
    """Put a user-picked cover in front of the document, before any text.

    EPUB already gets a real cover page from Pandoc's ``--epub-cover-image``, so
    adding it to the body there would show the cover twice.
    """

    if image is None or output_format == "epub":
        return html
    prepared = image.convert("RGB")
    prepared.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    if two_bit_cover:
        quantize_two_bit(prepared, output=True).save(buffer, format="PNG")
        mime = "png"
    else:
        prepared.save(buffer, format="JPEG", quality=85, optimize=True)
        mime = "jpeg"
    payload = base64.b64encode(buffer.getvalue()).decode("ascii")
    section = (
        '<section class="cover-page"><img alt="Cover" '
        f'src="data:image/{mime};base64,{payload}"></section>'
    )
    return html.replace("<body>", f"<body>\n{section}", 1)


def _write_cover(image: Image.Image, root: Path, *, two_bit_cover: bool = False) -> Path:
    """Compress the cover with caesiumCLT when available, else Pillow."""

    prepared = image.convert("RGB")
    prepared.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
    source = root / "cover-source.png"
    target = root / "cover.jpg"
    prepared.save(source, format="PNG")
    if two_bit_cover:
        png_target = root / "cover.png"
        quantize_two_bit(prepared, output=True).save(png_target, format="PNG")
        source.unlink(missing_ok=True)
        return png_target
    executable = shutil.which("caesiumclt") or shutil.which("caesiumctl")
    if executable:
        result = subprocess.run(
            [executable, "-q", "82", "--format", "jpeg", "--long-edge", "1600", "--no-upscale", "-o", str(root), str(source)],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            for name in ("cover-source.jpg", "cover-source.jpeg"):
                produced = root / name
                if produced.is_file():
                    produced.replace(target)
                    source.unlink(missing_ok=True)
                    return target
    prepared.save(target, format="JPEG", quality=85, optimize=True)
    source.unlink(missing_ok=True)
    return target


def _write_html(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def _pandoc() -> tuple[str, Path | None]:
    executable = shutil.which("pandoc")
    if not executable:
        raise ExportError("Nie znaleziono pandoc. Zainstaluj go lub użyj AppImage z dołączonym Pandoc.")
    path = Path(executable)
    app_dir = path.parent.parent
    working_dir = app_dir if (app_dir / "share/haskell-pandoc").is_dir() else None
    return str(path), working_dir


def _pandoc_markdown_html(source: str) -> str:
    executable, working_dir = _pandoc()
    try:
        result = subprocess.run(
            [executable, "--from=markdown+pipe_tables+tex_math_dollars+raw_html", "--to=html5"],
            input=source,
            capture_output=True,
            text=True,
            cwd=working_dir,
            timeout=120,
        )
    except subprocess.TimeoutExpired as error:
        raise ExportError("Pandoc przekroczył limit czasu dla Markdownu.") from error
    if result.returncode != 0:
        details = (result.stderr or result.stdout).strip()
        raise ExportError(f"Pandoc nie przekonwertował Markdownu: {details}")
    return result.stdout


def _split_html_for_pandoc(path: Path, directory: Path, chunk_pages: int) -> list[Path]:
    if chunk_pages < 1 or path.stat().st_size == 0:
        return [path]
    with path.open("rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as content:
        pages = list(re.finditer(rb'<section class="ocr-page\b.*?</section>', content, flags=re.DOTALL))
        if len(pages) <= chunk_pages:
            return [path]
        head = re.search(rb"<head>.*?</head>", content, flags=re.DOTALL)
        head = head.group(0) if head else b"<head></head>"
        preamble = content[: pages[0].start()]
        chunks = []
        for offset in range(0, len(pages), chunk_pages):
            body = b"".join(content[match.start() : match.end()] for match in pages[offset : offset + chunk_pages])
            target = directory / f"chunk-{offset // chunk_pages + 1:04d}.html"
            if offset == 0 and preamble.rstrip():
                target.write_bytes(preamble + body + b"</body></html>")
            else:
                target.write_bytes(b"<!doctype html><html>" + head + b"<body>" + body + b"</body></html>")
            chunks.append(target)
        return chunks


_IMAGE_DATA_URI = re.compile(
    rb'src="data:image/(?P<kind>png|jpe?g|webp|gif|bmp|tiff?);base64,(?P<data>[^"]+)"',
    flags=re.IGNORECASE,
)
_LAYOUT_ATTRIBUTES = re.compile(
    rb"""\s(?:style|data-label|data-bbox|class)=(?:"[^"]*"|'[^']*')""",
    flags=re.IGNORECASE,
)
_TOC_NAV = re.compile(rb'<nav class="skanllm-toc"[^>]*>.*?</nav>', flags=re.DOTALL)


_HEADING_ELEMENT = re.compile(rb"<h([1-6])([^>]*)>(.*?)</h\1>", flags=re.DOTALL | re.IGNORECASE)
_HEADING_ID = re.compile(rb'id="([^"]+)"')


def _align_heading_levels(content: bytes, levels: dict[str, int]) -> bytes:
    """Give every TOC anchor the level from the generated table of contents."""

    if not levels:
        return content

    def replace(match: re.Match[bytes]) -> bytes:
        current = int(match.group(1))
        identifier = _HEADING_ID.search(match.group(2))
        level = levels.get(identifier.group(1).decode("utf-8")) if identifier else None
        if level is None or level == current:
            return match.group(0)
        level_bytes = str(level).encode("ascii")
        return b"<h" + level_bytes + match.group(2) + b">" + match.group(3) + b"</h" + level_bytes + b">"

    return _HEADING_ELEMENT.sub(replace, content)


def _prepare_pandoc_html(
    content: bytes,
    root: Path,
    image_index: int,
    *,
    keep_toc: bool = False,
    heading_levels: dict[str, int] | None = None,
) -> tuple[bytes, int]:
    media = root / "media"
    media.mkdir(exist_ok=True)
    extensions = {"png": "png", "jpg": "jpg", "jpeg": "jpg", "webp": "webp", "gif": "gif", "bmp": "bmp", "tif": "tiff", "tiff": "tiff"}

    def replace_image(match: re.Match[bytes]) -> bytes:
        nonlocal image_index
        extension = extensions[match.group("kind").decode("ascii").lower()]
        target = media / f"image-{image_index:04d}.{extension}"
        target.write_bytes(base64.b64decode(match.group("data")))
        relative = target.relative_to(root).as_posix()
        image_index += 1
        return f'src="{relative}"'.encode("utf-8")

    content = _IMAGE_DATA_URI.sub(replace_image, content)
    if not keep_toc:
        content = _TOC_NAV.sub(b"", content)
    content = re.sub(rb'<section class="ocr-page[^"]*"[^>]*>|</section>', b"", content, flags=re.IGNORECASE)
    content = normalize_list_markers(content.decode("utf-8")).encode("utf-8")
    content = _align_heading_levels(content, heading_levels or {})
    return _LAYOUT_ATTRIBUTES.sub(b"", content), image_index


def convert_html(
    html_paths: list[Path],
    output_path: Path,
    output_format: str,
    *,
    chunk_pages: int = 50,
    toc: bool = False,
    toc_depth: int = 6,
    metadata: DocumentMetadata | None = None,
    cover_image: Image.Image | None = None,
    heading_levels: dict[str, int] | None = None,
    two_bit_cover: bool = False,
) -> Path:
    if output_format not in PANDOC_FORMATS:
        raise ValueError(f"Nieobsługiwany format Pandoca: {output_format}")
    if not html_paths:
        raise ExportError("Brak plików wejściowych do eksportu.")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    executable, working_dir = _pandoc()
    with tempfile.TemporaryDirectory(prefix=".skanllm-pandoc-", dir=output_path.parent) as directory:
        root = Path(directory)
        temporary = root / output_path.name
        cover_path = None
        if output_format == "epub" and cover_image is not None:
            prepared = cover_image
            if prepared.mode in {"RGBA", "LA"}:
                background = Image.new("RGB", prepared.size, "white")
                background.paste(prepared, mask=prepared.getchannel("A"))
                prepared = background
            cover_path = _write_cover(prepared, root, two_bit_cover=two_bit_cover)
        raw_inputs = [
            chunk
            for path in html_paths
            for chunk in _split_html_for_pandoc(path, root, chunk_pages)
        ]
        inputs = []
        image_index = 1
        for index, raw_input in enumerate(raw_inputs, start=1):
            content, image_index = _prepare_pandoc_html(
                raw_input.read_bytes(),
                root,
                image_index,
                keep_toc=output_format == "odt",
                heading_levels=heading_levels,
            )
            target = root / f"input-{index:04d}.html"
            target.write_bytes(content)
            inputs.append(target)
        command = [
            executable,
            "--from=html+tex_math_dollars+tex_math_single_backslash",
            "--file-scope",
            f"--resource-path={root}",
            f"--to={output_format}",
            "--output",
            str(temporary),
            *_pandoc_metadata_args(metadata),
            *(["--epub-cover-image", str(cover_path)] if cover_path is not None else []),
            *(["--toc", f"--toc-depth={toc_depth}"] if toc and output_format != "odt" else []),
            *[str(path) for path in inputs],
        ]
        try:
            result = subprocess.run(command, capture_output=True, text=True, cwd=working_dir, timeout=600)
        except subprocess.TimeoutExpired as error:
            raise ExportError(f"Pandoc przekroczył limit czasu dla {output_format.upper()}.") from error
        if result.returncode != 0:
            details = (result.stderr or result.stdout).strip()
            raise ExportError(f"Pandoc nie utworzył pliku {output_format.upper()}: {details}")
        temporary.replace(output_path)
    return output_path


DOCLANG_PAGE_IMAGE_LIMIT = 1000


def _write_doclang(
    document: ExportDocument,
    output_dir: Path,
    stem: str,
    *,
    webp_images: bool = False,
    two_bit_images: bool = False,
    two_bit_cover: bool = False,
) -> Path:
    from .doclang import DOCLANG_STREAM_PAGES, export_to_doclang, iter_doclang_chunks, validate_doclang
    from .doclang_rules import normalize_doclang

    target = output_dir / f"{stem}.dclg"
    pages = len(getattr(document, "pages", None) or []) or len(getattr(document, "markdown_pages", None) or [])
    include_page_images = pages <= DOCLANG_PAGE_IMAGE_LIMIT
    if pages > DOCLANG_STREAM_PAGES:
        with target.open("w", encoding="utf-8") as stream:
            for chunk in iter_doclang_chunks(
                document,
                page_webp=webp_images,
                include_page_images=include_page_images,
                two_bit_images=two_bit_images,
                two_bit_cover=two_bit_cover,
            ):
                stream.write(chunk)
        return target
    xml = normalize_doclang(
        export_to_doclang(
            document,
            page_webp=webp_images,
            include_page_images=include_page_images,
            two_bit_images=two_bit_images,
            two_bit_cover=two_bit_cover,
        )
    )
    validate_doclang(xml)
    target.write_text(xml, encoding="utf-8")
    return target


def export_document(
    document: ExportDocument,
    output_dir: Path,
    output_format: str,
    *,
    stem: str | None = None,
    chunk_pages: int = 50,
    webp_images: bool = False,
    two_bit_images: bool = False,
    two_bit_cover: bool = False,
    include_images: bool = True,
    keep_ocr_formats: bool = True,
    toc: bool = True,
    progress=None,
) -> Path:
    if output_format not in EXPORT_FORMATS or output_format == "markdown":
        raise ValueError(f"Nieobsługiwany format: {output_format}")
    output_dir.mkdir(parents=True, exist_ok=True)
    output_stem = stem if stem is not None else safe_stem(document.name)
    if not output_stem or Path(output_stem).name != output_stem:
        raise ValueError("Nieprawidłowa nazwa pliku wyjściowego.")
    if output_format == "pdf":
        from .pdf_layer import build_pdf_layer

        return build_pdf_layer([document], output_dir / f"{output_stem}.pdf", progress=progress)
    from .flow import document_toc

    if output_format == "doclang":
        return _write_doclang(
            document,
            output_dir,
            output_stem,
            webp_images=webp_images,
            two_bit_images=two_bit_images,
            two_bit_cover=two_bit_cover,
        )

    entries = document_toc(document)
    has_toc_block = any(
        str(getattr(block, "label", "")) == "TOCPlaceholder"
        for _, blocks in getattr(document, "pages", [])
        for block in blocks
    )
    with_toc = toc and bool(entries) and (output_format == "epub" or not has_toc_block)
    toc_depth = max((entry.level for entry in entries), default=6)
    keep_ocr = keep_ocr_formats or output_format == "html"
    with contextlib.ExitStack() as stack:
        if keep_ocr:
            html_path = output_dir / f"{output_stem}.html"
        else:
            temporary = stack.enter_context(tempfile.TemporaryDirectory(prefix="skanllm-html-"))
            html_path = Path(temporary) / f"{output_stem}.html"
        return _export_with_html(
            document,
            output_dir,
            output_format,
            output_stem,
            html_path,
            entries,
            toc=with_toc,
            toc_depth=toc_depth,
            webp_images=webp_images,
            two_bit_images=two_bit_images,
            two_bit_cover=two_bit_cover,
            include_images=include_images,
            keep_ocr=keep_ocr,
            chunk_pages=chunk_pages,
        )


def _export_with_html(
    document: ExportDocument,
    output_dir: Path,
    output_format: str,
    output_stem: str,
    html_path: Path,
    entries,
    *,
    toc: bool,
    toc_depth: int,
    webp_images: bool,
    two_bit_images: bool,
    two_bit_cover: bool,
    include_images: bool,
    keep_ocr: bool,
    chunk_pages: int,
) -> Path:
    chosen_cover = cover_from_source(str(getattr(document.metadata, "cover", "") or ""))
    _write_html(
        html_path,
        _insert_cover_page(
            render_html(
                document.name,
                [document],
                webp_images=webp_images,
                two_bit_images=two_bit_images,
                include_images=include_images,
                toc_pages=output_format != "odt",
                toc=toc,
            ),
            chosen_cover,
            output_format,
            two_bit_cover=two_bit_cover,
        ),
    )
    if output_format == "html":
        if keep_ocr:
            _write_doclang(
                document,
                output_dir,
                output_stem,
                webp_images=webp_images,
                two_bit_images=two_bit_images,
                two_bit_cover=two_bit_cover,
            )
        return html_path
    output_path = output_dir / f"{output_stem}.{output_format}"
    cover_image = document_cover(document.metadata, [document])
    result = convert_html(
        [html_path],
        output_path,
        output_format,
        chunk_pages=chunk_pages,
        toc=toc,
        toc_depth=toc_depth,
        metadata=document.metadata,
        cover_image=cover_image,
        heading_levels={entry.anchor: entry.level for entry in entries if entry.anchor},
        two_bit_cover=two_bit_cover,
    )
    if keep_ocr:
        _write_doclang(
            document,
            output_dir,
            output_stem,
            webp_images=webp_images,
            two_bit_images=two_bit_images,
            two_bit_cover=two_bit_cover,
        )
    return result


def export_documents(
    documents: list[ExportDocument],
    output_dir: Path,
    output_format: str,
    name: str = "document",
    *,
    chunk_pages: int = 50,
    webp_images: bool = False,
    two_bit_images: bool = False,
    two_bit_cover: bool = False,
    include_images: bool = True,
    keep_ocr_formats: bool = True,
    metadata: DocumentMetadata | None = None,
    toc: bool = True,
    progress=None,
) -> Path:
    if output_format not in EXPORT_FORMATS or output_format == "markdown":
        raise ValueError(f"Nieobsługiwany format: {output_format}")
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = safe_stem(name)
    if metadata is not None:
        documents = [
            replace(document, metadata=_merge_metadata(metadata, document.metadata))
            for document in documents
        ]
    if output_format == "pdf":
        from .pdf_layer import build_pdf_layer

        return build_pdf_layer(documents, output_dir / f"{stem}.pdf", progress=progress)
    from .flow import document_toc

    if output_format == "doclang":
        pages = [page for document in documents for page in document.pages]
        markdown_pages = [page for document in documents for page in (document.markdown_pages or [])]
        combined = ExportDocument(
            name,
            pages,
            markdown_pages=markdown_pages or None,
            metadata=_metadata_from_documents(documents),
            page_images=[path for document in documents for path in (document.page_images or [])] or None,
        )
        return _write_doclang(
            combined,
            output_dir,
            stem,
            webp_images=webp_images,
            two_bit_images=two_bit_images,
            two_bit_cover=two_bit_cover,
        )

    toc_entries = [document_toc(document) for document in documents]
    has_toc_block = any(
        str(getattr(block, "label", "")) == "TOCPlaceholder"
        for document in documents
        for _, blocks in getattr(document, "pages", [])
        for block in blocks
    )
    toc_depth = max((entry.level for entries in toc_entries for entry in entries), default=6)
    keep_ocr = keep_ocr_formats or output_format == "html"
    temporary_dir = None
    if keep_ocr:
        html_path = output_dir / f"{stem}.html"
    else:
        temporary_dir = tempfile.TemporaryDirectory(prefix="skanllm-html-")
        html_path = Path(temporary_dir.name) / f"{stem}.html"

    cover_image = cover_from_source(str(getattr(metadata, "cover", "") or "")) if metadata is not None else None
    _write_html(
        html_path,
        _insert_cover_page(
            render_html(
                name,
                documents,
                webp_images=webp_images,
                two_bit_images=two_bit_images,
                include_images=include_images,
                toc_pages=output_format != "odt",
                toc=toc,
            ),
            cover_image,
            output_format,
            two_bit_cover=two_bit_cover,
        ),
    )
    if output_format == "html":
        if keep_ocr:
            pages = [page for document in documents for page in document.pages]
            markdown_pages = [page for document in documents for page in (document.markdown_pages or [])]
            _write_doclang(
                ExportDocument(name, pages, markdown_pages=markdown_pages or None, metadata=_metadata_from_documents(documents)),
                output_dir,
                stem,
                webp_images=webp_images,
                two_bit_images=two_bit_images,
                two_bit_cover=two_bit_cover,
            )
        return html_path
    output_path = output_dir / f"{stem}.{output_format}"
    if cover_image is None:
        cover_image = document_cover(_metadata_from_documents(documents), documents)
    result = convert_html(
        [html_path],
        output_path,
        output_format,
        chunk_pages=chunk_pages,
        toc=toc and any(toc_entries) and (output_format == "epub" or not has_toc_block),
        toc_depth=toc_depth,
        metadata=_metadata_from_documents(documents),
        cover_image=cover_image,
        two_bit_cover=two_bit_cover,
    )
    if keep_ocr:
        pages = [page for document in documents for page in document.pages]
        markdown_pages = [page for document in documents for page in (document.markdown_pages or [])]
        _write_doclang(
            ExportDocument(name, pages, markdown_pages=markdown_pages or None, metadata=_metadata_from_documents(documents)),
            output_dir,
            stem,
            webp_images=webp_images,
            two_bit_images=two_bit_images,
            two_bit_cover=two_bit_cover,
        )
    if temporary_dir is not None:
        temporary_dir.cleanup()
    return result


def merge_html_files(html_paths: list[Path], output_path: Path, title: str, language: str = "pl") -> Path:
    bodies = []
    for path in html_paths:
        soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")
        body = soup.body
        bodies.append("".join(str(child) for child in body.contents) if body else "")
    content = "\n".join(
        [
            "<!doctype html>",
            f'<html lang="{escape(language or "pl")}"><head><meta charset="utf-8">',
            f"<title>{escape(title)}</title><style>{HTML_CSS}</style></head><body>",
            f'<h1 class="document-title">{escape(title)}</h1>',
            *bodies,
            "</body></html>",
        ]
    )
    _write_html(output_path, content)
    return output_path

"""Repair and inspection tools for OCR output.

Universal helpers that operate on already-recognised documents, independent of
the OCR model that produced them:

``validate``  DocLang XSD + Schematron check
``export``    DocLang -> HTML/EPUB/DOCX/ODT
``toc``       rebuild the table of contents of an HTML/`.dclg` document
``stats``     headings, pages and TOC entries of a document
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from skanllm_core.doclang import doclang_to_html, validate_doclang
from skanllm_core.export import PANDOC_FORMATS, export_document, import_html_document, safe_stem
from skanllm_core.flow import document_toc, fix_document_flow


def _load(path: Path):
    """Return an ``ExportDocument`` for a .dclg or .html artifact."""

    if path.suffix.lower() == ".dclg":
        from skanllm_core.doclang import doclang_to_export

        return doclang_to_export(path.read_text(encoding="utf-8"), path.name)
    if path.suffix.lower() in {".html", ".htm"}:
        return import_html_document(path.name, path.read_bytes())
    raise SystemExit(f"Nieobsługiwany plik: {path.suffix or path.name}")


def _cmd_validate(args: argparse.Namespace) -> int:
    xml = args.input.read_text(encoding="utf-8")
    validate_doclang(xml)
    print(f"OK: {args.input}")
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    if args.format not in PANDOC_FORMATS and args.format != "html":
        raise SystemExit(f"Nieobsługiwany format: {args.format}")
    document = _load(args.input)
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    if args.format == "html":
        target = output / f"{safe_stem(args.input.stem)}.html"
        target.write_text(doclang_to_html(args.input.read_text(encoding="utf-8")), encoding="utf-8")
    else:
        target = export_document(document, output, args.format, stem=safe_stem(args.input.stem))
    print(f"Zapisano: {target}")
    return 0


def _cmd_toc(args: argparse.Namespace) -> int:
    document = _load(args.input)
    fix_document_flow(document)
    entries = document_toc(document)
    output = args.output or args.input.with_name(f"{args.input.stem}-toc.html")
    from skanllm_core.export import render_html

    output.write_text(render_html(args.input.stem, [document]), encoding="utf-8")
    print(f"Zapisano: {output} ({len(entries)} pozycji spisu)")
    return 0


def _cmd_stats(args: argparse.Namespace) -> int:
    document = _load(args.input)
    entries = document_toc(document)
    pages = len(document.pages or [])
    payload = {
        "file": str(args.input),
        "pages": pages,
        "headings": len(entries),
        "levels": sorted({entry.level for entry in entries}),
        "first": [{"level": entry.level, "page": entry.page, "text": entry.text} for entry in entries[: args.limit]],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="skanllm-scripts", description="Naprawa i diagnostyka wyników OCR.")
    commands = parser.add_subparsers(dest="command", required=True)

    validate = commands.add_parser("validate", help="sprawdź .dclg przez XSD i Schematron")
    validate.add_argument("input", type=Path)
    validate.set_defaults(func=_cmd_validate)

    export = commands.add_parser("export", help="wyeksportuj .dclg do HTML/EPUB/DOCX/ODT")
    export.add_argument("input", type=Path)
    export.add_argument("-o", "--output", type=Path, default=Path("output"))
    export.add_argument("--format", choices=["html", *sorted(PANDOC_FORMATS)], default="html")
    export.set_defaults(func=_cmd_export)

    toc = commands.add_parser("toc", help="przebuduj spis treści dokumentu HTML/.dclg")
    toc.add_argument("input", type=Path)
    toc.add_argument("-o", "--output", type=Path, default=None)
    toc.set_defaults(func=_cmd_toc)

    stats = commands.add_parser("stats", help="policz strony, nagłówki i pozycje spisu")
    stats.add_argument("input", type=Path)
    stats.add_argument("--limit", type=int, default=10)
    stats.set_defaults(func=_cmd_stats)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

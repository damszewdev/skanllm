"""Recover OCR results from live sessions and archived checkpoints.

Nothing here deletes or rewrites session data: it only reads checkpoints left
by OCR runs and publishes ordinary documents next to them.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .export import ExportDocument, safe_stem
from .session import MANIFEST, OcrSession


@dataclass(frozen=True)
class Artifact:
    """One recognised file recovered from a checkpoint."""

    root: Path
    index: int
    name: str
    pages: int
    complete: bool
    html: Path | None
    blocks: Path | None
    markdown: Path | None

    @property
    def age(self) -> str:
        return self.root.name


def _artifact(session: OcrSession, root: Path, entry: dict) -> Artifact | None:
    def existing(key: str) -> Path | None:
        value = str(entry.get(key) or "")
        if not value:
            return None
        path = root / value
        return path if path.is_file() else None

    html = existing("html")
    blocks = existing("blocks")
    markdown = existing("markdown")
    if html is None and blocks is None and markdown is None:
        return None
    return Artifact(
        root=root,
        index=int(entry.get("index", 0) or 0),
        name=str(entry.get("name", "") or f"dokument-{entry.get('index', 0)}"),
        pages=int(entry.get("pages", 0) or 0),
        complete=bool(entry.get("complete")),
        html=html,
        blocks=blocks,
        markdown=markdown,
    )


def scan(output_dir: Path) -> list[Artifact]:
    """List every recoverable file, newest checkpoint first."""

    output_dir = Path(output_dir).expanduser()
    sessions: list[OcrSession] = []
    if (output_dir / MANIFEST).is_file():
        direct = OcrSession.open_archive(output_dir)
        if direct is not None:
            sessions.append(direct)
    else:
        live = OcrSession.find(output_dir)
        if live is not None:
            sessions.append(live)
        for path in OcrSession.archives(output_dir):
            archived = OcrSession.open_archive(path)
            if archived is not None:
                sessions.append(archived)
    artifacts: list[Artifact] = []
    for session in sessions:
        root = session.root
        for entry in session.files:
            item = _artifact(session, root, entry)
            if item is not None:
                artifacts.append(item)
    return artifacts


def build_document(artifact: Artifact) -> ExportDocument:
    """Rebuild an export document from the checkpoint files alone."""

    session = OcrSession.open_archive(artifact.root)
    if session is None:
        raise ValueError(f"Nie mogę otworzyć checkpointu: {artifact.root}")
    markdown_pages = session.load_markdown(artifact.index)
    cover_path = session.cover_path(artifact.index)
    if markdown_pages:
        return ExportDocument(artifact.name, [], markdown_pages=markdown_pages, cover_path=cover_path)
    pages = session.load_blocks(artifact.index)
    return ExportDocument(artifact.name, [(None, blocks) for blocks in pages], layout=False, cover_path=cover_path)


def restore(artifacts: list[Artifact], output_dir: Path, output_format: str = "html") -> list[Path]:
    """Write recovered documents without touching the checkpoints."""

    from .export import export_document

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    used: set[str] = set()
    restored: list[Path] = []
    for artifact in artifacts:
        base = safe_stem(artifact.name)
        stem = base
        serial = 2
        while stem.casefold() in used:
            stem = f"{base}-{serial}"
            serial += 1
        used.add(stem.casefold())
        if output_format == "html" and artifact.html is not None:
            target = output_dir / f"{stem}.html"
            target.write_bytes(artifact.html.read_bytes())
            restored.append(target)
            continue
        document = build_document(artifact)
        restored.append(export_document(document, output_dir, output_format, stem=stem))
    return restored


def summary(artifacts: list[Artifact]) -> dict:
    return {
        "files": len(artifacts),
        "pages": sum(item.pages for item in artifacts),
        "checkpoints": len({item.root for item in artifacts}),
    }

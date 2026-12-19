"""Single source of truth for every folder and file the pipeline writes.

Modules ask here for locations instead of joining their own strings, so moving a
folder (``redaction/``, ``export/``) or renaming a checkpoint directory is a
one-line change plus the docs.
"""

from __future__ import annotations

from pathlib import Path

# Hidden working folders kept next to the results.
PAGES_DIR = ".skanllm-pages"
SESSION_DIR = ".skanllm-session"
ARCHIVE_DIR = ".skanllm-archive"
LOG_DIR = ".skanllm-logs"
WORKFLOW_DIR = ".skanllm-workflow"
SOURCES_DIR = ".skanllm-sources"

# Visible folders the user opens after a run.
CLEAN_DIR = "clean OCR"
MISSED_DIR = "missed pages"
REDACTION_DIR = "redaction"
EXPORT_DIR = "export"

_EXPORT_SUFFIXES = {"markdown": ".md", "html": ".html", "doclang": ".dclg", "pdf": ".pdf"}


def export_suffix(output_format: str) -> str:
    return _EXPORT_SUFFIXES.get(output_format, f".{output_format}")


def clean_root(output_dir: Path | str) -> Path:
    return Path(output_dir) / CLEAN_DIR


def clean_html(output_dir: Path | str, stem: str) -> Path:
    """Raw OCR HTML, written before any fix or AI editing runs."""

    return clean_root(output_dir) / f"{stem}.html"


def export_root(output_dir: Path | str) -> Path:
    return Path(output_dir) / EXPORT_DIR


def export_target(output_dir: Path | str, relative: Path | str, output_format: str) -> Path:
    """Final artifact for ``relative`` (a path inside the output folder)."""

    relative = Path(relative)
    return export_root(output_dir) / relative.with_suffix(export_suffix(output_format))


def missed_root(output_dir: Path | str) -> Path:
    return Path(output_dir) / MISSED_DIR


def redaction_root(output_dir: Path | str) -> Path:
    return Path(output_dir) / REDACTION_DIR


def redaction_file(output_dir: Path | str, stem: str, suffix: str = ".html") -> Path:
    return redaction_root(output_dir) / f"{stem}{suffix}"


def pages_root(output_dir: Path | str) -> Path:
    return Path(output_dir) / PAGES_DIR


def page_images(output_dir: Path | str | None, fallback: Path | str, index: int, stem: str) -> Path:
    base = Path(output_dir) if output_dir is not None else Path(fallback)
    return base / PAGES_DIR / f"{index:04d}-{stem}"


def session_root(output_dir: Path | str) -> Path:
    return Path(output_dir) / SESSION_DIR


def archive_root(output_dir: Path | str) -> Path:
    return Path(output_dir) / ARCHIVE_DIR


def log_root(output_dir: Path | str) -> Path:
    return Path(output_dir) / LOG_DIR


def workflow_root(output_dir: Path | str) -> Path:
    return Path(output_dir) / WORKFLOW_DIR


def sources_root(output_dir: Path | str) -> Path:
    return Path(output_dir) / SOURCES_DIR

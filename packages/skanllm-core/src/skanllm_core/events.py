"""Progress event names and fields shared by the pipeline and the frontends.

The pipeline emits plain dicts because they cross Qt signals and NDJSON, but the
names and required fields live here. A test checks that producers only emit
declared names and that the desktop renders every progress event, so a renamed
field cannot silently stop updating the UI.
"""

from __future__ import annotations

from typing import Any

START = "start"
FILE_START = "file-start"
FILE_LOADING = "file-loading"
FILE_PAGES = "file-pages"
FILE_DONE = "file-done"
FILE_ERROR = "file-error"
FILE_REPAIR = "file-repair"
PAGE_PROGRESS = "page-progress"
PDF_PROGRESS = "pdf-progress"
MODEL_STAGE = "model-stage"
MODEL_WARNING = "model-warning"
FLOW_STAGE = "flow-stage"
FLOW_PROGRESS = "flow-progress"
FLOW_WARNING = "flow-warning"
FLOW_DONE = "flow-done"
EDIT_START = "edit-start"
EDIT_DOCUMENT = "edit-document"
OUTPUT_STAGE = "output-stage"
OCR_DONE = "ocr-done"
WORKFLOW_STAGE = "workflow-stage"
MISSED_PAGES = "missed-pages"
MISSED_REPAIRED = "missed-repaired"
PAUSED = "paused"

REQUIRED: dict[str, tuple[str, ...]] = {
    START: ("total",),
    FILE_START: ("index", "name"),
    FILE_LOADING: ("index", "name"),
    FILE_PAGES: ("index", "name", "pages"),
    FILE_DONE: ("index", "name"),
    FILE_ERROR: ("index", "name", "error"),
    FILE_REPAIR: ("index", "name", "current", "total"),
    PAGE_PROGRESS: ("index", "name", "processed_pages", "total_pages"),
    PDF_PROGRESS: ("name", "current", "total"),
    MODEL_STAGE: ("stage",),
    MODEL_WARNING: ("message",),
    FLOW_STAGE: ("stage",),
    FLOW_PROGRESS: ("stage", "current", "total"),
    FLOW_WARNING: ("message",),
    FLOW_DONE: ("repeated_removed", "blocks_merged", "pages_reordered", "headings"),
    EDIT_START: ("documents", "pages"),
    EDIT_DOCUMENT: ("index", "total", "name", "pages"),
    OUTPUT_STAGE: ("stage",),
    OCR_DONE: ("documents",),
    WORKFLOW_STAGE: ("stage",),
    MISSED_PAGES: ("index", "name", "round", "rounds", "total"),
    MISSED_REPAIRED: ("index", "name", "repaired", "remaining"),
    PAUSED: ("message",),
}

EVENT_TYPES = frozenset(REQUIRED)

# Rendered by the desktop progress handler; terminal events travel in results.
PROGRESS_EVENTS = frozenset(
    {
        START,
        FILE_START,
        FILE_LOADING,
        FILE_PAGES,
        FILE_DONE,
        FILE_ERROR,
        FILE_REPAIR,
        PAGE_PROGRESS,
        PDF_PROGRESS,
        MODEL_STAGE,
        MODEL_WARNING,
        FLOW_STAGE,
        FLOW_PROGRESS,
        FLOW_WARNING,
        FLOW_DONE,
        EDIT_START,
        EDIT_DOCUMENT,
        OUTPUT_STAGE,
        WORKFLOW_STAGE,
    }
)


def validate(event: dict[str, Any]) -> dict[str, Any]:
    """Raise when an event has an undeclared type or misses a required field."""

    kind = event.get("type")
    if kind not in EVENT_TYPES:
        raise ValueError(f"unknown progress event: {kind!r}")
    missing = [field for field in REQUIRED[kind] if field not in event]
    if missing:
        raise ValueError(f"{kind} is missing {', '.join(missing)}")
    return event

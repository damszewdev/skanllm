"""User-facing pipeline errors with stable codes and translated messages.

Callers can branch on ``error.code`` instead of matching Polish text, and the
wording lives in ``locales/*.json`` under ``errors.<code>``. Passing an explicit
message still wins, which keeps third-party error text intact.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .i18n import Translator, system_language

INVALID_FILENAME = "invalid_filename"
INVALID_FILENAME_NAME = "invalid_filename_name"
UNSUPPORTED_FILE_TYPE = "unsupported_file_type"
EMPTY_FILE = "empty_file"
UNSUPPORTED_FORMAT = "unsupported_format"
UNSUPPORTED_ENGINE = "unsupported_engine"
UNSUPPORTED_READY_FILE = "unsupported_ready_file"
OCR_SERVER_DOWN = "ocr_server_down"
OCR_MODEL_MISSING = "ocr_model_missing"
LIGHTON_SERVER_DOWN = "lighton_server_down"
CHANDRA_SERVER_DOWN = "chandra_server_down"
PDF_LAYER_UNAVAILABLE = "pdf_layer_unavailable"
PDF_LAYER_SOURCE_MISSING = "pdf_layer_source_missing"
OCR_EMPTY_PAGES = "ocr_empty_pages"
OCR_RESTARTED_EMPTY = "ocr_restarted_empty"
OCR_NO_IMAGES_AFTER_RESTART = "ocr_no_images_after_restart"
OCR_RESTART_LIMIT = "ocr_restart_limit"
OCR_RESTART_FAILED = "ocr_restart_failed"
EDITOR_LOCAL_ONLY = "editor_local_only"
SERVER_LOCAL_ONLY = "server_local_only"
SERVER_PORT_INVALID = "server_port_invalid"
SERVER_START_FAILED = "server_start_failed"
SERVER_STOP_FAILED = "server_stop_failed"
CANCELLED = "cancelled"
PAUSED = "paused"
PAUSED_REPAIR = "paused_repair"
WORKFLOW_CANCELLED = "workflow_cancelled"

CODES = (
    INVALID_FILENAME,
    INVALID_FILENAME_NAME,
    UNSUPPORTED_FILE_TYPE,
    EMPTY_FILE,
    UNSUPPORTED_FORMAT,
    UNSUPPORTED_ENGINE,
    UNSUPPORTED_READY_FILE,
    OCR_SERVER_DOWN,
    OCR_MODEL_MISSING,
    LIGHTON_SERVER_DOWN,
    CHANDRA_SERVER_DOWN,
    PDF_LAYER_UNAVAILABLE,
    PDF_LAYER_SOURCE_MISSING,
    OCR_EMPTY_PAGES,
    OCR_RESTARTED_EMPTY,
    OCR_NO_IMAGES_AFTER_RESTART,
    OCR_RESTART_LIMIT,
    OCR_RESTART_FAILED,
    EDITOR_LOCAL_ONLY,
    SERVER_LOCAL_ONLY,
    SERVER_PORT_INVALID,
    SERVER_START_FAILED,
    SERVER_STOP_FAILED,
    CANCELLED,
    PAUSED,
    PAUSED_REPAIR,
    WORKFLOW_CANCELLED,
)


def translate(code: str, params: Mapping[str, Any] | None = None, *, language: str | None = None) -> str:
    """Resolve ``errors.<code>`` in the given or system language."""

    text = Translator(language or system_language())(f"errors.{code}", **dict(params or {}))
    return code if text == f"errors.{code}" else text


class PipelineError(RuntimeError):
    """A failure the user can act on, carrying a stable code and its parameters."""

    code = "pipeline"

    def __init__(
        self,
        message: str = "",
        *,
        code: str | None = None,
        params: Mapping[str, Any] | None = None,
    ):
        self.params = dict(params or {})
        self.code = code or self.code
        self.message = message or translate(self.code, self.params)
        super().__init__(self.message)


class OcrUnavailable(PipelineError):
    """The OCR server stopped answering, so empty pages must not be saved."""

    code = "ocr_unavailable"


class PipelineCancelled(PipelineError):
    """Raised when the user closes the app during OCR."""

    code = CANCELLED


class PipelinePaused(PipelineError):
    """Raised after the current batch when the user pauses the queue."""

    code = PAUSED

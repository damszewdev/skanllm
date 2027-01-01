"""Explicit OCR → edit → export stage sequence shared by the CLI and desktop.

The stage functions are the unit of change: a new step is one function here plus
one progress event in :mod:`skanllm_core.events`. ``run`` wires them in order and
owns the parts both frontends need: workflow checkpoints, pause/resume, cancel
and the final result. Frontends keep only their own concerns (Qt signals, CLI
skip/overwrite and index writing).
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import workflow
from .config import RunConfig
from .errors import CANCELLED, PipelineCancelled, PipelineError, PipelinePaused
from .export import DocumentMetadata, ExportDocument, safe_stem
from .flow import FlowPaused
from .pipeline import (
    _import_ready,
    _ocr_uploads,
    edit_documents,
    export_bundle,
    managed_local_server,
    write_redaction,
)

Progress = Callable[[dict], None]
Check = Callable[[], bool]

OCR = "ocr"
IMPORT = "import"
EDIT = "edit"
EXPORT = "export"

# The canonical order. ``IMPORT`` replaces ``OCR`` when the inputs are ready
# DocLang/HTML files instead of scans.
STAGES = (OCR, EDIT, EXPORT)


@dataclass
class RunState:
    """Everything that travels from one stage to the next."""

    config: RunConfig
    documents: list[ExportDocument] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    paths_out: list[Path] = field(default_factory=list)
    missed_pages: list[str] = field(default_factory=list)
    stage: str = OCR

    def result(self) -> dict:
        return {
            "ok": not self.errors,
            "stage": "done",
            "documents": len(self.documents),
            "paths": [str(path) for path in self.paths_out],
            "errors": self.errors,
            "missed_pages": self.missed_pages,
        }


class RunPaused(Exception):
    """The user paused between stages; ``state`` keeps the work done so far."""

    def __init__(self, state: RunState, stage: str):
        super().__init__(stage)
        self.state = state
        self.stage = stage


def ocr_stage(
    state: RunState,
    uploads: list[tuple[str, bytes | Path]],
    *,
    progress: Progress | None = None,
    should_stop: Check | None = None,
    should_pause: Check | None = None,
    manage_server: bool = False,
) -> dict:
    """Recognize the uploaded scans and collect the raw documents.

    ``manage_server`` starts and later unloads the local model, which the
    desktop wants; the CLI leaves a server the user started alone.
    """

    config = state.config.replace(auto_edit=False, auto_export=False)
    server = managed_local_server(config, progress=progress) if manage_server else nullcontext()
    with server:
        payload = _ocr_uploads(
            config,
            uploads,
            retain_exports=state.documents.extend,
            progress=progress,
            should_stop=should_stop,
            should_pause=should_pause,
        )
    state.errors.extend(payload.get("errors", []))
    state.missed_pages = list(payload.get("missed_pages") or [])
    if payload.get("paused"):
        raise RunPaused(state, OCR)
    return payload


def import_stage(
    state: RunState,
    paths: list[Path],
    *,
    progress: Progress | None = None,
) -> dict:
    """Load ready DocLang/HTML files instead of running OCR."""

    payload = _import_ready(
        paths,
        state.config.replace(auto_edit=False, auto_export=False),
        retain_exports=state.documents.extend,
        progress=progress,
    )
    state.errors.extend(payload.get("errors", []))
    return payload


def _export_options(config: RunConfig, progress: Progress | None = None) -> dict:
    return {
        "chunk_pages": config.pandoc_chunk_pages,
        "webp_images": config.webp_images,
        "two_bit_images": config.two_bit_images,
        "two_bit_cover": config.two_bit_cover,
        "include_images": config.grounding,
        "keep_ocr_formats": config.keep_ocr_formats,
        "metadata": config.metadata,
        "toc": bool((config.fixes or {}).get("toc", True)),
        "progress": progress,
    }


def redaction_stage(state: RunState, *, progress: Progress | None = None) -> None:
    """Publish edited OCR to ``redaction/`` before the final export starts."""

    config = state.config
    if config.output_dir is None or not state.documents:
        return
    options = _export_options(config, progress)
    if not config.batch:
        write_redaction(state.documents, config.output_dir, config.filename, **options)
        return
    used: set[str] = set()
    for document in state.documents:
        stem = _unique_stem(safe_stem(document.name), used)
        write_redaction([document], config.output_dir, stem, **options)


def edit_stage(
    state: RunState,
    *,
    progress: Progress | None = None,
    should_pause: Check | None = None,
    publish: bool = True,
) -> None:
    """Run script fixes and the optional AI editor over the documents."""

    if not state.documents:
        return
    if state.config.fix_flow:
        edit_documents(state.documents, state.config, progress=progress, should_pause=should_pause)
    if publish:
        redaction_stage(state, progress=progress)


def export_stage(
    state: RunState,
    *,
    progress: Progress | None = None,
    should_pause: Check | None = None,
    publish_redaction: bool = True,
) -> None:
    """Write the final format to ``export/`` and the edited OCR to ``redaction/``."""

    config = state.config
    if config.output_dir is None:
        raise PipelineError("Brak folderu wynikowego.")
    if not state.documents:
        return
    if publish_redaction:
        redaction_stage(state, progress=progress)
    if progress:
        progress({"type": "output-stage", "stage": "Eksportuję wynik", "stage_key": "progress.exporting"})
    options = dict(_export_options(config, progress), publish_redaction=False)
    if not config.batch:
        state.paths_out = [
            export_bundle(state.documents, config.output_dir, config.output_format, config.filename, **options)
        ]
        return
    used: set[str] = set()
    for document in state.documents:
        if should_pause is not None and should_pause():
            raise RunPaused(state, EXPORT)
        stem = _unique_stem(safe_stem(document.name), used)
        state.paths_out.append(
            export_bundle([document], config.output_dir, config.output_format, stem, **options)
        )
        release = getattr(document, "release", None)
        if callable(release):
            release()


def run(
    config: RunConfig,
    *,
    uploads: list[tuple[str, bytes | Path]] | None = None,
    ready_paths: list[Path] | None = None,
    resume: bool = False,
    progress: Progress | None = None,
    should_stop: Check | None = None,
    should_pause: Check | None = None,
    manage_server: bool = False,
) -> RunState:
    """Run every stage from the current one, checkpointing between them."""

    state = RunState(config=config.replace(full_workflow=True))
    if state.config.output_dir is not None:
        state.config.output_dir.mkdir(parents=True, exist_ok=True)
    if resume:
        _restore(state, progress)

    _check_stop(should_stop)
    if state.stage == OCR:
        try:
            if ready_paths:
                import_stage(state, ready_paths, progress=progress)
            else:
                ocr_stage(
                    state,
                    list(uploads or []),
                    progress=progress,
                    should_stop=should_stop,
                    should_pause=should_pause,
                    manage_server=manage_server,
                )
        except RunPaused as paused:
            _checkpoint(state, paused.stage, progress)
            raise
        _check_stop(should_stop)
        state.stage = EDIT if state.documents else OCR
        _checkpoint(state, EDIT, progress)

    if _pause_requested(should_pause):
        _checkpoint(state, state.stage, progress)
        raise RunPaused(state, state.stage)

    if state.stage == EDIT:

        def interrupt() -> bool:
            _check_stop(should_stop)
            return should_pause is not None and should_pause()

        try:
            edit_stage(state, progress=progress, should_pause=interrupt, publish=False)
        except (FlowPaused, PipelinePaused):
            # The pre-edit checkpoint still holds the raw OCR documents, so a
            # resumed run edits them once instead of re-applying fixes.
            raise RunPaused(state, EDIT) from None
        state.stage = EXPORT
        _checkpoint(state, EXPORT, progress)

    redaction_stage(state, progress=progress)

    if _pause_requested(should_pause):
        _checkpoint(state, state.stage, progress)
        raise RunPaused(state, state.stage)

    if not state.documents:
        raise PipelineError("Nie ma dokumentów do redakcji.")

    _check_stop(should_stop)
    try:
        export_stage(state, progress=progress, should_pause=should_pause, publish_redaction=False)
    except RunPaused:
        _checkpoint(state, EXPORT, progress)
        raise

    if state.config.output_dir is not None:
        workflow.clear(state.config.output_dir)
    return state


def _pause_requested(should_pause: Check | None) -> bool:
    return should_pause is not None and should_pause()


def _check_stop(should_stop: Check | None) -> None:
    if should_stop is not None and should_stop():
        raise PipelineCancelled(code=CANCELLED)


def _restore(state: RunState, progress: Progress | None) -> None:
    """Pick up a crashed or paused run from ``.skanllm-workflow``."""

    if state.config.output_dir is None:
        return
    loaded = workflow.load(state.config.output_dir)
    if loaded is None:
        return
    manifest, documents = loaded
    state.documents = documents
    stage = str(manifest.get("stage") or EDIT)
    state.stage = stage if stage in STAGES else EDIT
    changes = {
        "output_format": str(manifest.get("format") or state.config.output_format),
        "filename": str(manifest.get("filename") or state.config.filename),
        "batch": bool(manifest.get("batch", state.config.batch)),
    }
    metadata = manifest.get("metadata")
    if isinstance(metadata, dict):
        changes["metadata"] = DocumentMetadata(**metadata)
    state.config = state.config.replace(**changes)
    if progress:
        progress(
            {
                "type": "workflow-stage",
                "stage": "Wznawiam pełny przebieg",
                "stage_key": "progress.workflow_resume",
                "detail": state.stage,
            }
        )


def _checkpoint(state: RunState, stage: str, progress: Progress | None) -> None:
    if not state.documents or state.config.output_dir is None:
        return
    if progress:
        progress({"type": "flow-stage", "stage": "Zapisuję checkpoint", "stage_key": "progress.checkpoint"})
    workflow.save(
        state.config.output_dir,
        state.documents,
        stage=stage,
        output_format=state.config.output_format,
        filename=state.config.filename,
        batch=state.config.batch,
        metadata=state.config.metadata,
    )


def _unique_stem(base: str, used: set[str]) -> str:
    stem = base
    serial = 2
    while stem.casefold() in used:
        stem = f"{base}-{serial}"
        serial += 1
    used.add(stem.casefold())
    return stem

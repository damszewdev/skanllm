"""One configuration object for an OCR → edit → export run.

Frontends (CLI arguments, desktop settings) build a :class:`RunConfig` once and
pass it down, instead of re-mapping a dozen keyword arguments at every call
site. Adding an option means one field here plus one label, not edits in five
places.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from .editors import DEFAULT_EDITOR_MODEL
from .engines import NAMES as ENGINE_NAMES
from .errors import UNSUPPORTED_ENGINE, UNSUPPORTED_FORMAT, PipelineError
from .export import EXPORT_FORMATS, DocumentMetadata
from .ocr import SURYA_MODEL
from .server import DEFAULT_URL


@dataclass(frozen=True)
class RunConfig:
    output_format: str = "markdown"
    output_dir: Path | None = None
    filename: str = "document"
    engine: str = "surya"
    model: str = SURYA_MODEL
    ocr_url: str = DEFAULT_URL
    parallel: int = 4
    dpi: int = 192
    batch: bool = False
    pandoc_chunk_pages: int = 50
    webp_images: bool = True
    two_bit_input: bool = False
    two_bit_images: bool = False
    two_bit_cover: bool = False
    grounding: bool = True
    fix_flow: bool = False
    flow_qwen: bool = False
    flow_model: str = DEFAULT_EDITOR_MODEL
    flow_thinking: bool = False
    auto_unload: bool = False
    keep_ocr_formats: bool = True
    fixes: dict[str, bool] | None = None
    metadata: DocumentMetadata | None = None
    resume: bool = False
    full_workflow: bool = False
    repair_empty: bool = True
    force_missed_ocr: bool = False
    fallback_ocr: bool = False
    fallback_engine_2: str = "chandra"
    fallback_engine_3: str = "pleias"
    auto_edit: bool = True
    auto_export: bool = True

    def __post_init__(self) -> None:
        if self.output_format not in EXPORT_FORMATS:
            raise PipelineError(code=UNSUPPORTED_FORMAT, params={"format": self.output_format})
        if self.engine not in ENGINE_NAMES:
            raise PipelineError(code=UNSUPPORTED_ENGINE, params={"engine": self.engine})
        for name in ("fallback_engine_2", "fallback_engine_3"):
            value = getattr(self, name)
            if value and value not in ENGINE_NAMES:
                raise PipelineError(code=UNSUPPORTED_ENGINE, params={"engine": value})

    def replace(self, **changes) -> "RunConfig":
        return replace(self, **changes)

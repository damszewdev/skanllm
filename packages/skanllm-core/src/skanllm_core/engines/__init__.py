"""Registry of OCR engine adapters; each adapter declares its capabilities.

``engines`` is the single place a frontend asks what an engine needs and how to
manage its models. The pipeline asks an adapter to preflight a run, to open its
runtime and to recognize files, so adding an engine is a new module here plus a
registry entry.
"""

from __future__ import annotations

from ..errors import UNSUPPORTED_ENGINE, PipelineError
from .base import EngineAdapter, FileContext, PageContext, PageResult, Runtime
from .chandra import ChandraEngine
from .chrome_lens import ChromeLensEngine
from .lighton import LightOnEngine
from .myna import MynaEngine
from .ocria import OcriaEngine
from .paddle import PaddleEngine
from .pleias import PleiasEngine, PleiasExtendedEngine
from .surya import SuryaEngine

_ADAPTERS: tuple[EngineAdapter, ...] = (
    SuryaEngine(),
    LightOnEngine(),
    ChandraEngine(),
    ChromeLensEngine(),
    OcriaEngine(),
    PaddleEngine(),
    PleiasEngine(),
    PleiasExtendedEngine(),
    MynaEngine(),
)
_BY_KEY = {adapter.key: adapter for adapter in _ADAPTERS}

NAMES = tuple(_BY_KEY)
OCR_ENGINES = NAMES


def all() -> tuple[EngineAdapter, ...]:
    return _ADAPTERS


def get(name: str) -> EngineAdapter:
    try:
        return _BY_KEY[name]
    except KeyError:
        raise PipelineError(code=UNSUPPORTED_ENGINE, params={"engine": name}) from None


def default_model(engine: str) -> str:
    return get(engine).default_model


__all__ = [
    "EngineAdapter",
    "FileContext",
    "PageContext",
    "PageResult",
    "OCR_ENGINES",
    "NAMES",
    "Runtime",
    "all",
    "default_model",
    "get",
]

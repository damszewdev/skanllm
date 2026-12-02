"""Instrukcje redaktora AI dla skanLLM.

Publiczne API to funkcje ``build_*_prompt`` z :mod:`skanllm_redactor.prompts`.
Tekst reguł systemowych mieszka w :data:`skanllm_redactor.rules.SYSTEM_RULES`.
"""

from .prompts import (
    build_dialogue_prompt,
    build_heading_prompt,
    build_image_break_prompt,
    build_list_prompt,
    build_merge_prompt,
    build_metadata_prompt,
    build_reorder_prompt,
)
from .rules import (
    DOCUMENT_LANGUAGE_NOTE,
    PROMPT_VERSION,
    SCHEMAS,
    SYSTEM_RULES,
    TASK_RULES,
    schema_block,
    system_prompt,
)

__version__ = PROMPT_VERSION

__all__ = [
    "DOCUMENT_LANGUAGE_NOTE",
    "PROMPT_VERSION",
    "SCHEMAS",
    "SYSTEM_RULES",
    "TASK_RULES",
    "__version__",
    "build_dialogue_prompt",
    "build_heading_prompt",
    "build_image_break_prompt",
    "build_list_prompt",
    "build_merge_prompt",
    "build_metadata_prompt",
    "build_reorder_prompt",
    "schema_block",
    "system_prompt",
]

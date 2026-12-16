"""Editor model adapters: capabilities, sampling settings and model management."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.request import urlopen

EDITOR_MODEL_DIR = Path.home() / ".local" / "share" / "skanllm" / "models"


@dataclass(frozen=True)
class EditorModel:
    key: str
    reference: str
    label: str
    ctx_size: int = 8192
    temperature: float = 0.2
    top_p: float | None = 0.8
    top_k: int | None = None
    repetition_penalty: float | None = None
    draft_url: str = ""
    draft_filename: str = ""
    spec_type: str = ""

    @property
    def has_draft(self) -> bool:
        return bool(self.draft_url and self.draft_filename)

    def status(self, installed_models: dict | None = None) -> dict:
        if installed_models is None:
            from ..server import list_models

            installed_models = list_models()
        info = installed_models.get(self.reference)
        return {"installed": info is not None, "size": info["size"] if info else "—"}

    def install(self, progress=None) -> None:
        from ..server import pull_model

        pull_model(self.reference, progress)

    def remove(self) -> None:
        from ..server import remove_model

        remove_model(self.reference)

    def ensure_draft(self, progress=None) -> Path | None:
        """Download the optional speculative draft model and return its local path."""

        if not self.has_draft:
            return None
        target = EDITOR_MODEL_DIR / self.draft_filename
        if target.is_file() and target.stat().st_size > 0:
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".part")
        if progress:
            progress({"type": "model-stage", "stage": f"Pobieram model draft: {self.label}"})
        try:
            with urlopen(self.draft_url, timeout=120) as response, temporary.open("wb") as stream:
                total = int(response.headers.get("Content-Length", 0) or 0)
                received = 0
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    stream.write(chunk)
                    received += len(chunk)
                    if progress and total:
                        progress(
                            {
                                "type": "model-stage",
                                "stage": f"Pobieram model draft: {self.label} ({received * 100 // total}%)",
                            }
                        )
            temporary.replace(target)
            return target
        except Exception as error:
            temporary.unlink(missing_ok=True)
            if progress:
                progress(
                    {
                        "type": "flow-warning",
                        "message": f"Nie udało się pobrać modelu draft: {error}. Używam modelu bez draftu.",
                    }
                )
            return None


EDITOR_MODELS = {
    "lfm3-1.7b": EditorModel(
        "lfm3-1.7b",
        "hf://LiquidAI/LFM3-1.7B-GGUF:Q4_K_M",
        "LFM3 1.7B Q4_K_M",
        ctx_size=8192,
        temperature=0.1,
        top_p=None,
        top_k=50,
        repetition_penalty=1.1,
    ),
    "nanbeige-4.3-3b": EditorModel(
        "nanbeige-4.3-3b",
        "hf://prithivMLmods/Nanbeige4.3-3B-GGUF:Q4_K_M",
        "Nanbeige 4.3 3B Q4_K_M",
        ctx_size=16384,
        temperature=0.2,
        top_p=0.8,
        draft_url="https://huggingface.co/prithivMLmods/Nanbeige4.3-3B-GGUF/resolve/main/Nanbeige4.3-3B-dflash2.Q8_0.gguf",
        draft_filename="nanbeige-dflash2.Q8_0.gguf",
        spec_type="draft-dflash",
    ),
}
DEFAULT_EDITOR_MODEL = "lfm3-1.7b"


def editor_model(key: str | None) -> EditorModel:
    return EDITOR_MODELS.get(key or "", EDITOR_MODELS[DEFAULT_EDITOR_MODEL])

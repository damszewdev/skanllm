"""Crash-safe OCR session: raw HTML written while pages are recognised.

The export pipeline keeps a hidden ``.skanllm-session`` directory in the output
folder. After every OCR chunk and every finished file it rewrites a plain HTML
rendering of the raw OCR (no fix flow, no export), plus a small manifest. A
normal run removes the directory; a crash leaves it behind so the desktop app
can offer to restore the raw pages without running OCR again.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

SESSION_DIR = ".skanllm-session"
MANIFEST = "session.json"

_TEMP = ".tmp"


def raw_html(document, *, name: str | None = None) -> str:
    """Render one raw OCR document as importable HTML (no corrections)."""

    from .export import render_html

    return render_html(name or document.name, [document], webp_images=False, include_images=True)


class OcrSession:
    def __init__(self, output_dir: Path, *, source: str = "", engine: str = "", dpi: int = 0):
        self.output_dir = Path(output_dir)
        self.root = self.output_dir / SESSION_DIR
        self.source = source
        self.engine = engine
        self.dpi = dpi
        self.files: list[dict] = []

    @classmethod
    def find(cls, output_dir: Path) -> "OcrSession | None":
        root = Path(output_dir) / SESSION_DIR
        try:
            data = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("finished"):
            return None
        session = cls(root.parent, source=str(data.get("source", "")), engine=str(data.get("engine", "")), dpi=int(data.get("dpi", 0) or 0))
        session.files = [item for item in data.get("files", []) if isinstance(item, dict)]
        if not session.html_paths():
            return None
        return session

    def start(self) -> None:
        self.stop()
        self.root.mkdir(parents=True, exist_ok=True)
        self._write()

    def save(self, index: int, name: str, html: str, *, pages: int, complete: bool) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        filename = f"ocr-{index:04d}.html"
        target = self.root / filename
        temporary = target.with_name(target.name + _TEMP)
        temporary.write_text(html, encoding="utf-8")
        temporary.replace(target)
        entry = {
            "index": index,
            "name": name,
            "html": filename,
            "pages": int(pages),
            "complete": bool(complete),
        }
        self.files = [item for item in self.files if item.get("index") != index] + [entry]
        self.files.sort(key=lambda item: int(item.get("index", 0)))
        self._write()
        return target

    def html_paths(self) -> list[Path]:
        paths = []
        for item in self.files:
            path = self.root / str(item.get("html", ""))
            if path.is_file() and item.get("pages", 0):
                paths.append(path)
        return paths

    def summary(self) -> dict:
        complete = sum(1 for item in self.files if item.get("complete"))
        pages = sum(int(item.get("pages", 0)) for item in self.files)
        return {"files": len(self.files), "complete": complete, "pages": pages}

    def finish(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)
        self.files = []

    def stop(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def _write(self) -> None:
        payload = {
            "version": 1,
            "finished": False,
            "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": self.source,
            "engine": self.engine,
            "dpi": self.dpi,
            "files": self.files,
        }
        target = self.root / MANIFEST
        temporary = target.with_name(target.name + _TEMP)
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(target)

"""Runtime hook: dodaje katalogi bundla do PATH (macOS).

`skanllm_core.export` szuka pandoca i caesiumclt przez `shutil.which()`,
a to przegląda wyłącznie PATH. W .app binarki leżą w `Contents/Resources/bin`,
więc bez tego hooka byłyby niewidoczne.
"""

import os
import sys
from pathlib import Path


def _prepend(directory: Path | None) -> None:
    if directory is None or not directory.is_dir():
        return
    text = str(directory)
    current = os.environ.get("PATH", "")
    existing = current.split(os.pathsep) if current else []
    if text in existing:
        return
    os.environ["PATH"] = text + (os.pathsep + current if current else "")


def _candidates():
    if not getattr(sys, "frozen", False):
        return
    yield Path(sys.executable).resolve().parent
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        root = Path(meipass).resolve()
        yield root / "bin"
        if root.name == "Frameworks":
            contents = root.parent
            yield contents / "Resources" / "bin"
            yield root / "_internal" / "bin"


for directory in _candidates():
    _prepend(directory)

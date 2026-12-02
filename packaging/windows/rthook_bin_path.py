"""Runtime hook: dodaje katalog bundla do PATH.

`skanllm_core.export` szuka pandoca i caesiumclt przez `shutil.which()`,
a to przegląda wyłącznie PATH. Na Windows katalog exe nie jest w PATH
automatycznie, więc bez tego hooka dołączone binarki byłyby niewidoczne.

PyInstaller 6 w trybie onedir trzyma pliki z `datas` w `_internal/`
(`sys._MEIPASS`), a nie obok `skanllm.exe` — dlatego dodajemy oba katalogi.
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
    if text.casefold() in {item.casefold() for item in existing if item}:
        return
    os.environ["PATH"] = text + (os.pathsep + current if current else "")


if getattr(sys, "frozen", False):
    _prepend(Path(sys.executable).resolve().parent)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        _prepend(Path(meipass).resolve())

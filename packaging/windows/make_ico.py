#!/usr/bin/env python3
"""Tworzy ikonę .ico dla exe z PNG-ek desktop/icons (wymaga Pillow).

Użycie:
    python packaging/windows/make_ico.py
    python packaging/windows/make_ico.py desktop/icons/icon-512.png packaging/windows/skanllm.ico
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
CANDIDATES = (
    ROOT / "desktop" / "icons" / "icon-512.png",
    ROOT / "desktop" / "icons" / "icon-256.png",
    ROOT / "packaging" / "windows" / "icon.png",
    ROOT / "assets" / "icon.png",
)


def locate(explicit: str | None) -> Path:
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise SystemExit(f"Brak pliku ikony: {path}")
        return path
    for candidate in CANDIDATES:
        if candidate.is_file():
            return candidate
    raise SystemExit("Nie znaleziono PNG z ikoną (desktop/icons/icon-512.png).")


def main(argv: list[str]) -> int:
    source = locate(argv[1] if len(argv) > 1 else None)
    target = Path(argv[2]) if len(argv) > 2 else Path(__file__).with_name("skanllm.ico")
    with Image.open(source) as image:
        image.convert("RGBA").save(target, format="ICO", sizes=SIZES)
    print(f"{target} ({target.stat().st_size} B) z {source}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

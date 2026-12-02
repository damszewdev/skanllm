#!/usr/bin/env python3
"""Wypisuje wersję projektu na stdout.

Kolejność źródeł: `__version__` w `packages/*/src/*/__init__.py` (najpierw
pakiet aplikacji), potem `[project] version` z `pyproject.toml`, na końcu
`__version__` w `src/*/__init__.py`. Działa więc przed i po refaktorze.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATTERN = re.compile(r'(?m)^(?:version|__version__)\s*=\s*"([^"]+)"')


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def package_inits() -> list[Path]:
    found = sorted((ROOT / "packages").glob("*/src/*/__init__.py"))
    found.sort(key=lambda path: 0 if "app" in path.parts else 1)
    legacy = sorted((ROOT / "src").glob("*/__init__.py")) if (ROOT / "src").is_dir() else []
    return [*found, *legacy]


def version() -> str:
    for path in package_inits():
        match = PATTERN.search(_read(path))
        if match:
            return match.group(1)
    match = PATTERN.search(_read(ROOT / "pyproject.toml"))
    return match.group(1) if match else "0.0.0"


if __name__ == "__main__":
    sys.stdout.write(version() + "\n")

#!/usr/bin/env python3
"""Pobiera binarki dokładane do bundla Windows: pandoc i caesiumclt.

Piny (wersja + SHA256) są zaszyte tutaj, żeby workflow i build lokalny
używały dokładnie tych samych plików. Użycie:

    python packaging/windows/fetch_tools.py build-tools
"""

from __future__ import annotations

import hashlib
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

PANDOC_VERSION = "3.14"
PANDOC_URL = (
    "https://github.com/jgm/pandoc/releases/download/"
    f"{PANDOC_VERSION}/pandoc-{PANDOC_VERSION}-windows-x86_64.zip"
)
PANDOC_SHA256 = "0144b96e8c7b023fd382ec5ef5bdc475e873f1019d6fa72502492df2c9a94a3b"
PANDOC_FILES = {
    f"pandoc-{PANDOC_VERSION}/pandoc.exe": "pandoc.exe",
    f"pandoc-{PANDOC_VERSION}/COPYING.rtf": "licenses/pandoc/COPYING.rtf",
    f"pandoc-{PANDOC_VERSION}/COPYRIGHT.txt": "licenses/pandoc/COPYRIGHT.txt",
}

CAESIUM_VERSION = "1.5.0"
CAESIUM_ARCH = "x86_64-pc-windows-msvc"
CAESIUM_URL = (
    "https://github.com/Lymphatus/caesium-clt/releases/download/"
    f"v{CAESIUM_VERSION}/caesiumclt-v{CAESIUM_VERSION}-{CAESIUM_ARCH}.zip"
)
CAESIUM_SHA256 = "4d8469be5d2c0ff07a08cc48a166f6130837c4cbd4cd77fa04cb9f25fd76b790"
CAESIUM_ROOT = f"caesiumclt-v{CAESIUM_VERSION}-{CAESIUM_ARCH}"
CAESIUM_FILES = {
    f"{CAESIUM_ROOT}/caesiumclt.exe": "caesiumclt.exe",
    f"{CAESIUM_ROOT}/LICENSE.md": "licenses/caesiumclt/LICENSE.md",
}


def download(url: str, target: Path) -> bytes:
    print(f"pobieram {url}")
    with urllib.request.urlopen(url, timeout=300) as response:
        payload = response.read()
    target.write_bytes(payload)
    return payload


def verify(payload: bytes, expected: str, label: str) -> None:
    actual = hashlib.sha256(payload).hexdigest()
    if actual != expected:
        raise SystemExit(f"{label}: SHA256 {actual} != {expected}")
    print(f"  SHA256 OK ({label})")


def extract(archive: Path, mapping: dict[str, str], dest: Path) -> None:
    with zipfile.ZipFile(archive) as zf:
        names = set(zf.namelist())
        for member, relative in mapping.items():
            if member not in names:
                raise SystemExit(f"{archive.name}: brak {member}")
            target = dest / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member) as source, target.open("wb") as handle:
                shutil.copyfileobj(source, handle)
            print(f"  {target} ({target.stat().st_size} B)")


def main(argv: list[str]) -> int:
    dest = Path(argv[1] if len(argv) > 1 else "build-tools").resolve()
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="skanllm-tools-") as tmp:
        tmpdir = Path(tmp)
        pandoc = tmpdir / "pandoc.zip"
        verify(download(PANDOC_URL, pandoc), PANDOC_SHA256, "pandoc")
        extract(pandoc, PANDOC_FILES, dest)
        caesium = tmpdir / "caesiumclt.zip"
        verify(download(CAESIUM_URL, caesium), CAESIUM_SHA256, "caesiumclt")
        extract(caesium, CAESIUM_FILES, dest)
    print(f"gotowe: {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

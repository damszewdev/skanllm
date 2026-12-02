#!/usr/bin/env python3
"""Pobiera binarki dokładane do bundla macOS (arm64): pandoc i caesiumclt.

Piny (wersja + SHA256) są zaszyte tutaj, żeby workflow i build lokalny
używały dokładnie tych samych plików. Obsługiwany jest wyłącznie arm64
(Apple Silicon) — buildy Intel/x86_64 nie są częścią planu.

Użycie:
    python packaging/macos/fetch_tools.py build-tools
"""

from __future__ import annotations

import hashlib
import platform
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

PANDOC_VERSION = "3.14"
PANDOC_URL = (
    "https://github.com/jgm/pandoc/releases/download/"
    f"{PANDOC_VERSION}/pandoc-{PANDOC_VERSION}-arm64-macOS.zip"
)
PANDOC_SHA256 = "58d6593884fec9d4424b641b92503c316d9c36decb2891ff8d73ae74dd3b6304"
PANDOC_ROOT = f"pandoc-{PANDOC_VERSION}-arm64"
PANDOC_FILES = {
    f"{PANDOC_ROOT}/bin/pandoc": "bin/pandoc",
}
# Oficjalny zip macOS nie zawiera tekstu licencji — dociągamy go z tagu repo.
PANDOC_LICENSE_URLS = {
    "COPYRIGHT": "https://raw.githubusercontent.com/jgm/pandoc/3.14/COPYRIGHT",
    "COPYING.md": "https://raw.githubusercontent.com/jgm/pandoc/3.14/COPYING.md",
}
PANDOC_LICENSE_SHA256 = {
    "COPYRIGHT": "842e33ef01625e93f85bebb8bac83aa570186b7aa77a09971257cc29f8f60740",
    "COPYING.md": "3ebfbf9235b049d384cdba5a66a1a3434bb544391e720b76faa8e1b3ee61a4e5",
}

CAESIUM_VERSION = "1.5.0"
CAESIUM_ARCH = "aarch64-apple-darwin"
CAESIUM_URL = (
    "https://github.com/Lymphatus/caesium-clt/releases/download/"
    f"v{CAESIUM_VERSION}/caesiumclt-v{CAESIUM_VERSION}-{CAESIUM_ARCH}.tar.gz"
)
CAESIUM_SHA256 = "9fc192ee1f7190d238ff8bf684ce502ceb652040544ee4a1b4bd10a6bf1b783e"
CAESIUM_ROOT = f"caesiumclt-v{CAESIUM_VERSION}-{CAESIUM_ARCH}"
CAESIUM_FILES = {
    f"{CAESIUM_ROOT}/caesiumclt": "bin/caesiumclt",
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


def extract_zip(archive: Path, mapping: dict[str, str], dest: Path) -> None:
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


def extract_tar(archive: Path, mapping: dict[str, str], dest: Path) -> None:
    wanted = set(mapping)
    written = set()
    with tarfile.open(archive) as tf:
        for member in tf.getmembers():
            if member.name not in wanted or not member.isfile():
                continue
            relative = mapping[member.name]
            target = dest / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            source = tf.extractfile(member)
            if source is None:
                raise SystemExit(f"{archive.name}: nie mogę odczytać {member.name}")
            with source, target.open("wb") as handle:
                shutil.copyfileobj(source, handle)
            target.chmod(0o755)
            written.add(member.name)
            print(f"  {target} ({target.stat().st_size} B)")
    for missing in wanted - written:
        raise SystemExit(f"{archive.name}: brak {missing}")


def main(argv: list[str]) -> int:
    machine = platform.machine()
    if machine not in {"arm64", "aarch64"}:
        raise SystemExit(
            f"Ten skrypt obsługuje tylko arm64 (Apple Silicon), wykryto {machine}. "
            "Buildy x86_64 nie są przygotowane."
        )
    dest = Path(argv[1] if len(argv) > 1 else "build-tools").resolve()
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="skanllm-tools-") as tmp:
        tmpdir = Path(tmp)
        pandoc = tmpdir / "pandoc.zip"
        verify(download(PANDOC_URL, pandoc), PANDOC_SHA256, "pandoc")
        extract_zip(pandoc, PANDOC_FILES, dest)
        (dest / "bin" / "pandoc").chmod(0o755)
        for name, url in PANDOC_LICENSE_URLS.items():
            target = dest / "licenses" / "pandoc" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            verify(download(url, target), PANDOC_LICENSE_SHA256[name], name)
        caesium = tmpdir / "caesiumclt.tar.gz"
        verify(download(CAESIUM_URL, caesium), CAESIUM_SHA256, "caesiumclt")
        extract_tar(caesium, CAESIUM_FILES, dest)
    print(f"gotowe: {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

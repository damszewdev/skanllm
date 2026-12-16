#!/usr/bin/env python3
"""Regenerate the OCR proof-of-work samples (one file per supported input format).

Every fixture contains EXPECTED_TEXT rendered in large black type on white.
The committed fixtures are tiny, so tests do not need Pillow fonts or DjVuLibre.
Run this script only when changing the sample text or adding an input format.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
EXPECTED_TEXT = (HERE / "expected.txt").read_text(encoding="utf-8").strip()
FONT_CANDIDATES = (
    "/usr/share/fonts/liberation-sans-fonts/LiberationSans-Bold.ttf",
    "/usr/share/fonts/google-noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)


def _font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in FONT_CANDIDATES:
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size)
    raise SystemExit("No bold sans font found; pass a font path in the script.")


def render_sample() -> Image.Image:
    image = Image.new("RGB", (1200, 300), "white")
    draw = ImageDraw.Draw(image)
    font = _font(72)
    box = draw.textbbox((0, 0), EXPECTED_TEXT, font=font)
    width, height = box[2] - box[0], box[3] - box[1]
    draw.text(((image.width - width) // 2 - box[0], (image.height - height) // 2 - box[1]), EXPECTED_TEXT, fill="black", font=font)
    return image


def main() -> None:
    image = render_sample()
    for suffix in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff", ".bmp"):
        target = HERE / f"proof{suffix}"
        if suffix in {".jpg", ".jpeg"}:
            image.save(target, format="JPEG", quality=95)
        elif suffix == ".webp":
            image.save(target, format="WEBP", quality=95)
        elif suffix == ".bmp":
            image.convert("L").save(target, format="BMP")
        elif suffix in {".tif", ".tiff"}:
            image.save(target, format="TIFF", compression="tiff_lzw")
        else:
            image.save(target)
    image.save(HERE / "proof.pdf", "PDF", resolution=200)
    cjb2 = shutil.which("cjb2")
    if not cjb2:
        raise SystemExit("cjb2 (djvulibre) is required to regenerate proof.djvu")
    with tempfile.TemporaryDirectory() as directory:
        pbm = Path(directory) / "proof.pbm"
        gray = image.convert("L")
        mono = gray.point(lambda value: 255 if value > 160 else 0, mode="1")
        mono.save(pbm)
        target = HERE / "proof.djvu"
        subprocess.run([cjb2, str(pbm), str(target)], check=True)
    shutil.copyfile(HERE / "proof.djvu", HERE / "proof.djv")


if __name__ == "__main__":
    main()

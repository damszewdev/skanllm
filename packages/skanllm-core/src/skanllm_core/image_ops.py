"""Small image transformations shared by OCR input and export output."""

from __future__ import annotations

from PIL import Image, ImageOps


def quantize_two_bit(image: Image.Image, *, output: bool = False) -> Image.Image:
    """Reduce an image to 4 grayscale levels (2 bits per pixel).

    ``output=True`` keeps the 4-color palette so a PNG encodes as 2-bit;
    ``output=False`` returns RGB because OCR engines expect a color bitmap.
    """

    gray = ImageOps.autocontrast(image.convert("L"), cutoff=1)
    quantized = gray.quantize(
        colors=4,
        method=Image.Quantize.MEDIANCUT,
        dither=Image.Dither.NONE,
    )
    return quantized if output else quantized.convert("RGB")

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

root = Path(__file__).resolve().parent
output = root.parent / "desktop" / "icons"
output.mkdir(parents=True, exist_ok=True)
font_path = Path("/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf")

for size in (32, 128, 256, 512):
    scale = 4
    canvas = Image.new("RGBA", (size * scale, size * scale), "#f3f0e7")
    draw = ImageDraw.Draw(canvas)
    font_size = int(size * scale * 0.42)
    font = ImageFont.truetype(str(font_path), font_size) if font_path.exists() else ImageFont.load_default(size=font_size)
    margin = int(size * scale * 0.08)
    draw.rounded_rectangle(
        (margin, margin, size * scale - margin, size * scale - margin),
        radius=int(size * scale * 0.12),
        fill="#fbfaf6",
        outline="#285c43",
        width=max(2, int(size * scale * 0.025)),
    )
    bbox = draw.textbbox((0, 0), "S", font=font)
    x = (size * scale - (bbox[2] - bbox[0])) / 2 - bbox[0]
    y = size * scale * 0.08 - bbox[1]
    draw.text((x, y), "S", font=font, fill="#20251f")
    line_x = int(size * scale * 0.30)
    line_width = int(size * scale * 0.40)
    for offset in (0.62, 0.72, 0.82):
        y = int(size * scale * offset)
        draw.line((line_x, y, line_x + line_width, y), fill="#cfcfc3", width=max(2, int(size * scale * 0.018)))
    canvas.resize((size, size), Image.Resampling.LANCZOS).save(output / f"icon-{size}.png")

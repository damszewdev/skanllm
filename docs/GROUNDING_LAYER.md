# Grounding layer for OCR models without native image grounding

Surya and LightOnOCR have native grounding. PaddleOCR already converts layout
`image`/`chart` regions to `Picture` blocks with crops. The remaining local
models return layout information as JSON next to Markdown (or via LiteParse),
so a small model-independent layer can turn those regions into normal
`LayoutBlock("Picture", crop=...)` blocks for the existing exporter.

## Implemented building block

`skanllm_core.grounding` contains the shared, side-effect-free half of the layer:

- `IllustrationRegion` — canonical bbox in `0..1` page coordinates (`x0, y0,
  x1, y1`), label, description, confidence and source.
- Extractors per model family:
  - `regions_from_pleias_json()` — reads Pleias `json.elements` (`type` in
    `image`/`figure`/`illustration`/`picture`; bboxes are `0..1000`).
  - `regions_from_liteparse()` — reads LiteParse `figure` blocks (PDF-point
    bbox with `page.width/height`) or extracted-image placements from
    `ParseResult.images` (OCRia-nano).
  - `regions_from_paddle_regions()` — reads Paddle layout-region dicts with
    pixel bboxes (useful when Paddle JSON is replayed outside the adapter).
- `crop_illustrations(image, regions)` — clamps/validates regions, filters tiny
  regions, crops with padding and returns ordinary `Picture` blocks (`crop`,
  `bbox`, `polygon`, `width_percent`, `page_width/height`, description) that
  `render_html` / `export_document` already handle.

The layer intentionally does not guess text: it only extracts image regions
from structured JSON and crops the original page bitmap.

## How adapters should feed it

1. **Pleias-OCR / Pleias-OCR-Extended** — `predict_image()` returns both
   `markdown` and `json` (`elements` with `type`, `bbox` 0..1000 and reading
   order; image/signature/barcode regions are inserted in reading order). The
   adapter currently keeps only `markdown` in `_read_page()`. When
   `config.grounding` is enabled, keep the page image and its JSON result,
   call `regions_from_pleias_json(result)`, then `crop_illustrations(image,
   regions)`. Because the JSON also contains every text element in reading
   order, the adapter can emit a `(image, blocks)` page (text blocks + cropped
   pictures) instead of `markdown_pages`; when no illustration region exists,
   keep the existing Markdown-only path so text rendering is unchanged.
2. **OCRia-nano / LiteParse** — construct `LiteParse(..., extract_blocks=True,
   extract_images=True)` and keep the `ParseResult`. `ParsedPage.blocks` has
   `kind="figure"` and a PDF-coordinate bbox in reading order; `images` also
   carries embedded image bboxes when needed. Feed the result to
   `regions_from_liteparse()` and crop the rendered page. Figure blocks can
   replace their Markdown placeholder with a `Picture` block in the same order.
3. **Chrome Lens** — `detailed_blocks` only contains text paragraphs with
   center/size geometry, no figure boxes. It should stay without grounding;
   an optional visual fallback (connected components / ink-density regions
   with min-area and column guards) can be added later behind a separate flag,
   never as a silent default.
4. **PaddleOCR** — already creates `Picture` blocks and crops in
   `paddle.process_page`; the extractor is only needed if the layout JSON is
   processed in a replay/benchmark pass. This layer can also be used to make
   the `supports_grounding` flag match the actual behavior.

## Placement and export contract

- For engines that already build pages (`pages=[(image, blocks)]`, e.g.
  OCRia after switching from Markdown-only, or Pleias when JSON elements are
  emitted): insert `Picture` blocks at the JSON element / block index so
  reading order is preserved. The existing `LayoutBlock` contract handles
  HTML, DOCX/ODT/EPUB via Pandoc and DocLang without changes.
- For Markdown-only pages: keep `markdown_pages` for text and attach the
  cropped blocks in the adapter's page reconstruction path; do not parse
  captions or invent descriptions. `Picture` blocks use the JSON label as
  metadata (e.g. `signature`, `barcode`, `qr_code`) and default to no
  description unless the model actually printed text (e.g. a figure caption).
- Coordinates are normalised once in the layer, so future model JSON formats
  only need a small extractor returning `IllustrationRegion` values.

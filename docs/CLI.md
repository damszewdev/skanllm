# skanLLM CLI

The command line exposes the same stages as the desktop app:

1. OCR (or import a ready HTML/DocLang file),
2. optional script fixes and AI editing,
3. export to Markdown, HTML, DocLang, DOCX, ODT or EPUB.

You can stop after OCR (`--no-export`), edit an existing `.dclg`/`.html` later, and export it again without repeating OCR.

## Installation and AppImage

From source:

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[desktop]'
.venv/bin/skanllm --help
```

In the AppImage from 0.4.39 the `skanllm` command is exposed directly:

```bash
./skanllm-0.4.40-x86_64.AppImage --help
./skanllm-0.4.40-x86_64.AppImage doctor
./skanllm-0.4.40-x86_64.AppImage ocr document.pdf --engine paddle
```

Older AppImages use the module entry point:

```bash
./skanllm-0.4.38-x86_64.AppImage python3 -m skanllm_app --help
```

Running the AppImage without arguments opens the desktop interface. It can also launch bundled tools, for example `./skanllm-*.AppImage pandoc --version`.

## Typical workflows

### One file, full workflow

```bash
skanllm serve --detach
skanllm ocr skan.pdf -o wynik --format epub \
  --title "Tytuł" --author "Autor" --year 1936
```

This runs Surya, script fixes, AI editing (LFM3 1.7B by default) and writes EPUB, edited HTML/DocLang and Markdown files.

### OCR only, edit and export later

```bash
skanllm ocr skan.pdf -o wynik --no-export
skanllm edit wynik/skan.dclg -o final --format docx
```

`--no-export` stops after OCR/editing and writes only the canonical `.dclg`.

### No AI editing, or no fixes at all

```bash
skanllm ocr skan.pdf --engine paddle --no-edit       # script fixes only
skanllm ocr skan.pdf --engine paddle --no-fix --no-edit  # raw OCR
```

### A folder

```bash
skanllm ocr ./skany -o wynik --format html
```

By default a folder produces one document per input file, an `index.md`, and a merged document named after the folder. Use `--no-batch` for one combined document instead:

```bash
skanllm ocr ./skany -o wynik --no-batch --name calosc
```

### Ready HTML/DocLang without OCR

```bash
skanllm ready book.html -o out --format docx
skanllm edit book.dclg --editor nanbeige-4.3-3b --format epub
skanllm export book.dclg -o final --format html
```

`ready` and `edit` run fixes and optionally the AI editor. `export` only converts the document.

## Commands

### `skanllm ocr`

```text
skanllm ocr INPUT [-o DIR] [--engine ENGINE] [--format FORMAT] [options]
```

`INPUT` is a PDF, DjVu, image or a folder. Supported images: PNG, JPG/JPEG, GIF, WEBP, TIFF/TIF, BMP.

Main options:

| Option | Meaning |
| --- | --- |
| `--engine surya, lighton, chrome-lens, ocria, paddle` | OCR engine; default `surya`. |
| `--model MODEL` | Model reference; defaults to the selected engine. For LightOnOCR it must match the running server. |
| `--url URL` | OCR/editor server; default `http://127.0.0.1:8080/v1` or `SURYA_INFERENCE_URL`. |
| `--dpi N` | PDF/DjVu render resolution; default 192. |
| `--parallel N` | Parallel requests or chunk size; default 4. |
| `--format markdown, html, doclang, docx, odt, epub` | Final format; default `markdown`. |
| `-o, --output DIR` | Output directory; default `output`. |
| `--name NAME` | Name of the combined document. |
| `--grounding/--no-grounding` | Keep/crop illustrations and send the grounding prompt where supported. |
| `--repair-empty/--no-repair-empty` | Retry empty Surya pages. |
| `--recursive/--no-recursive` | Search folders recursively; default on. |
| `--batch/--no-batch` | One document per file or one combined document. Default: per file for a folder. |
| `--overwrite` | Re-run files whose output already exists. |
| `--resume` | Resume an interrupted session from the output directory. |
| `--no-export` | Stop after OCR/editing and write only `.dclg`. |
| `--webp-images/--no-webp-images` | Convert cropped images to WebP. |
| `--doclang/--no-doclang` | Write the edited `.dclg` to `redaction/` (default on). The edited HTML in `redaction/` is always written. `--keep-ocr-formats` is an alias. |
| `--pandoc-chunk-pages N` | Page chunk size for Pandoc exports. |
| `--verbose` / `--quiet` | Show page progress / suppress progress messages. |

Metadata:

```bash
--kind book --title "..." --author "..." --publisher "..." \
--year 1936 --identifier "ISBN..." --language pl --cover cover.jpg
```

`--cover` accepts a path, `file:/path`, or `url:https://...`. `--language system` uses the system language.

Fixes and editing:

| Option | Meaning |
| --- | --- |
| `--fix/--no-fix` | All post-OCR fixes; default on. |
| `--edit/--no-edit` | AI editor on top of script fixes; default on. |
| `--editor lfm3-1.7b, nanbeige-4.3-3b` | Editor model; default LFM3 1.7B. |
| `--thinking/--no-thinking` | Editor thinking mode; default off. |

Large documents are edited in chunks of 300 pages, so an 800-page book runs the editor in three chunks instead of being skipped. `SKANLLM_LLM_MAX_PAGES` changes the chunk size and `SKANLLM_LLM_MAX_PAGES=0` disables LLM fixes entirely, leaving only the script fixes.

Every script/LLM correction can be switched independently. The flags follow the internal names, with `--no-` to disable:

```text
--strip-tokens --page-furniture --generate-metadata --numbered-runs
--dialogue-lists --merge-lines --reorder-blocks --toc
--llm-order --llm-image-breaks --llm-list-levels --llm-merge
--llm-headings --llm-metadata
```

Examples:

```bash
# local PaddleOCR, no AI, EPUB
skanllm ocr gazeta.pdf --engine paddle --no-edit --format epub

# cloud Chrome Lens, geometry kept, one request per page
skanllm ocr strona.png --engine chrome-lens --no-fix --no-edit

# local OCRia-nano
skanllm ocr dokument.pdf --engine ocria --no-edit

# LightOnOCR server
skanllm serve --detach --model 'hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M'
skanllm ocr dokument.pdf --engine lighton --no-edit

# selective fixes
skanllm ocr dokument.pdf --no-llm-order --no-toc --merge-lines
```

### `skanllm ready`

```text
skanllm ready INPUT... [-o DIR] [--format FORMAT] [--name NAME] [options]
```

Loads one or more `.html`, `.htm` or `.dclg` files as one document, runs fixes/AI editing, and exports. It accepts the same metadata, fix, editor and output options as `ocr`, except OCR-specific options.

### `skanllm edit`

Same as `ready`: load ready HTML/DocLang, run fixes/AI editing, export. Use `--no-edit` for script fixes only, `--no-fix` to skip all fixes, and `--no-export` to write only `.dclg`.

```bash
skanllm edit book.dclg -o out --no-edit --format markdown
skanllm edit book.dclg --no-export
```

### `skanllm export`

```text
skanllm export INPUT... [-o DIR] [--format FORMAT] [--name NAME] [options]
```

Converts ready HTML/DocLang files without OCR, fixes or AI editing.

```bash
skanllm export book.dclg -o final --format epub
skanllm export book.html -o final --format docx
```

### `skanllm serve`

Starts the Surya or LightOnOCR server through Ramalama.

```bash
skanllm serve --detach
skanllm serve --detach --model 'hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M'
skanllm serve --port 8080 --backend auto --ngl auto
```

Options: `--detach`, `--port`, `--model`, `--mtp/--no-mtp`, `--ctx-size`, `--parallel`, `--backend auto|vulkan|rocm`, `--ngl`, `--pull always|missing|never|newer`, `--model-draft`, `--spec-type`.

### `skanllm stop`

Stops the Ramalama container used by skanLLM.

```bash
skanllm stop
```

### `skanllm models`

```bash
skanllm models list
skanllm models list --json
skanllm models install surya
skanllm models install lighton
skanllm models install paddle
skanllm models install ocria --accept-license
skanllm models install lfm3-1.7b
skanllm models install nanbeige-4.3-3b
skanllm models remove lighton
```

Names: `surya`, `lighton`, `ocria`, `paddle`, `lfm3-1.7b`, `nanbeige-4.3-3b`, or a full model reference. OCRia-nano requires the explicit `--accept-license` flag because it uses LlamaIndex's own licence.

### `skanllm doctor`

Prints the state of Ramalama, Podman/Docker, the Surya server, Chrome Lens, OCRia-nano, PaddleOCR and the ONNX Runtime version.

```bash
skanllm doctor
```

Returns `0` when Ramalama and Podman/Docker are present; a missing OCR server is reported but is not fatal for local PaddleOCR or Chrome Lens.

### `skanllm recover`

Inspects or restores checkpoints left after a crash or a paused run.

```bash
skanllm recover --list
skanllm recover -o recovered
skanllm recover -o recovered --format epub
```

Formats: `html`, `doclang`, `docx`, `odt`, `epub`.

### `skanllm shrink`

Rewrites an old PNG-heavy `.dclg` with smaller page images.

```bash
skanllm shrink book.dclg
skanllm shrink book.dclg --webp
skanllm shrink book.dclg --drop-page-images
```

### `skanllm doclang`

Converts a `.dclg` directly to HTML or a Pandoc format.

```bash
skanllm doclang book.dclg -o out --format html
skanllm doclang book.dclg -o out --format epub --chunk-pages 50
```

### `skanllm desktop`

Opens the native Qt interface.

```bash
skanllm desktop
```

## Engines and required services

| Engine | Requirements | Notes |
| --- | --- | --- |
| `surya` | Ramalama server from `skanllm serve` | Default; layout and illustration crops. |
| `lighton` | `skanllm serve --model '<LightOnOCR reference>'` | Text-only; use the same model in `ocr --model`. |
| `chrome-lens` | `chrome-lens-py`; network | Cloud; images go to Google. No server. |
| `ocria` | OCRia-nano runtime and models | LiteParse on CPU; install with `models install ocria --accept-license`. |
| `paddle` | PaddleOCR models and ONNX Runtime | Layout + detector + recogniser on CPU; no server and no cloud. |

Install PaddleOCR models with:

```bash
skanllm models install paddle
```

Outside the AppImage, ONNX Runtime must be available. Install it for your distribution or point `SKANLLM_ONNXRUNTIME_LIB` at `libonnxruntime.so`.

## Output files and sessions

A single-file run writes:

- `export/skan.md`, `export/skan.html`, `export/skan.docx` — the selected final format,
- `redaction/skan.html` — the edited OCR HTML,
- `redaction/skan.dclg` — the edited canonical source for re-export (with `--doclang`, the default; use `--no-doclang` to skip it),
- `clean OCR/skan.html` — the raw output of the selected OCR engine, before fixes and AI editing,
- `.skanllm-session/` or `.skanllm-archive/<date>/` with blocks, raw pages and `events.jsonl`,
- `.skanllm-logs/skanllm-errors.log` when a worker fails.

A folder run also writes `export/index.md` and a merged document named after the folder in `export/`. Existing outputs are skipped unless `--overwrite` or `--resume` is used.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Success. |
| `1` | OCR/export errors; check the printed message and `.skanllm-logs/`. |
| `2` | Invalid command-line arguments. |
| `130` | Interrupted with Ctrl+C. |

## Troubleshooting

- **`Serwer OCR nie odpowiada`** — run `skanllm serve --detach` for Surya, or start LightOnOCR with the matching `--model`.
- **PaddleOCR: `Modele PaddleOCR nie są pobrane`** — run `skanllm models install paddle`.
- **PaddleOCR: `Brak biblioteki ONNX Runtime`** — use the AppImage or set `SKANLLM_ONNXRUNTIME_LIB`.
- **Chrome Lens** — the engine sends page images to Google; do not use it for documents that must stay local.
- **OCRia-nano** — download requires `--accept-license`; commercial use may need a separate LlamaIndex licence.
- **DOCX/ODT/EPUB** — Pandoc must be installed; the AppImage bundles it.
- **No CLI command in an old AppImage** — use `python3 -m skanllm_app` or upgrade to the current release.

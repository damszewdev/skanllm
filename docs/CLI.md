# skanLLM CLI

The CLI exposes the same stages as the desktop app: OCR (or import ready HTML/DocLang) → script fixes + optional AI editing → export to Markdown, HTML, DOCX, ODT, EPUB or DocLang. See the [README](README.md) for the workflow diagram and engines.

## Install

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[pdf]'               # minimal backend CLI (pdf optional)
.venv/bin/skanllm --help
```

The desktop frontends live in separate repositories:

```bash
# Qt frontend (damszewdev/skanllm-qt)
.venv/bin/pip install -e '../skanllm-qt'
.venv/bin/skanllm-qt

# NativeShell frontend (damszewdev/skanLLM-nsh)
cd ../skanLLM-nsh && nsh check && nsh test && nsh run
```

In the AppImage the `skanllm` backend CLI and `skanllm-qt` UI are exposed directly under any filename or symlink; no arguments opens the Qt UI, arguments run the backend CLI:

```bash
./skanllm-0.5.14-x86_64.AppImage --help
./skanllm-0.5.14-x86_64.AppImage ocr document.pdf --engine paddle
./skanllm-0.5.14-x86_64.AppImage ocr document.pdf --format pdf --events
```

Inside the AppImage `skanllm-qt` opens the Qt UI without arguments and runs the backend CLI with arguments. The NativeShell frontend is in [`damszewdev/skanLLM-nsh`](https://github.com/damszewdev/skanLLM-nsh) (`nsh run`, `nsh test`, `sh scripts/package.sh`); its desktop name stays `skanLLM`.

## Typical workflows

```bash
# one file: Surya + fixes + AI editor (LFM3 1.7B) + EPUB
skanllm serve --detach
skanllm ocr skan.pdf -o wynik --format epub --title "Tytuł" --author "Autor" --year 1936

# OCR/editing only, later edit/export without repeating OCR
skanllm ocr skan.pdf -o wynik --no-export
skanllm edit wynik/skan.dclg -o final --format docx

# local engine, no AI editor or no fixes
skanllm ocr skan.pdf --engine paddle --no-edit
skanllm ocr skan.pdf --engine paddle --no-fix --no-edit

# folder: per-file documents + index.md + combined document; --no-batch for one document
skanllm ocr ./skany -o wynik --format html

# ready HTML/DocLang without OCR
skanllm ready book.html -o out --format docx
skanllm edit book.dclg --editor nanbeige-4.3-3b --format epub
skanllm export book.dclg -o final --format html
```

## Commands

| Command | Purpose |
| --- | --- |
| `ocr INPUT` | OCR a PDF, DjVu, image or folder, then fix/edit/export. |
| `ready INPUT...` | Load `.html`/`.htm`/`.dclg` files as one document, fix/edit/export. |
| `edit INPUT...` | Same as `ready`; supports `--no-edit`, `--no-fix`, `--no-export`. |
| `export INPUT...` | Convert ready HTML/DocLang without OCR, fixes or AI editing. |
| `serve` | Start the Surya, LightOnOCR or Chandra server through Ramalama. |
| `stop` | Stop the Ramalama container used by skanLLM. |
| `models list/install/remove` | Inspect, download and delete OCR/editor models. |
| `doctor` | Check Ramalama, Podman/Docker, server, engines and ONNX Runtime. |
| `recover` | List or restore checkpoints from `.skanllm-session/` / archive. |
| `shrink` | Rewrite an old PNG-heavy `.dclg` with smaller page images. |
| `doclang` | Convert `.dclg` to HTML or a Pandoc format. |
| `run INPUT...` | Multi-input frontend/agent workflow: `--stage full/ocr/edit/export`, `--ready`, `--events` NDJSON + final `result` JSON, `--pause-file`, retained result for re-export. |
| `info --json` | Backend version, engines/editors metadata, languages, hardware profile and first-run recommendation. |
| `files collect PATH... --json` | Recursively collect supported inputs, natural-sorted, with auto filename. |
| `files stat PATH --json` | Check whether a path exists and is a file/directory. |
| `metadata inspect FILE --json` | Read metadata from a ready HTML/DocLang file. |
| `session inspect/archive/discard PATH --json` | Inspect, archive or discard an OCR session/archive. |
| `workflow inspect/clear DIR --json` | Inspect or clear a full-workflow checkpoint. |

The Qt frontend is the separate `skanllm-qt` command in [`damszewdev/skanllm-qt`](https://github.com/damszewdev/skanllm-qt); the NativeShell frontend is [`damszewdev/skanLLM-nsh`](https://github.com/damszewdev/skanLLM-nsh) (full Qt-layout port for GPUI and Linux GTK).

## Frontend/agent API (`skanllm run`)

`skanllm run` accepts one or more inputs (files/folders, or `--ready` HTML/DocLang files) and is the structured backend used by the NativeShell frontend:

```bash
# full OCR/import → AI edit → export with NDJSON events and final result JSON
skanllm run scan.pdf scans/ -o result --format pdf --events --manage-server

# staged OCR/import, edit, then re-export from the retained result
skanllm run ready.dclg --ready --stage ocr --events -o result --name book
skanllm run --stage edit --events -o result --name book
skanllm run --stage export --events -o result --name book --format epub

# pause/resume a full workflow (pause file is checked between batches/stages)
skanllm run scan.pdf --stage full --events -o result --pause-file /tmp/pause.flag
skanllm run --stage full --resume --events -o result
```

With `--events`, progress events are printed as NDJSON and the final line is `{"type":"result",...}` with `ok`, `stage`, `documents`, `names`, `paths`, `errors`, `markdown` (full stage) or `paused`.

## `skanllm ocr` options

`INPUT` is a PDF, DjVu, image (PNG, JPG/JPEG, GIF, WEBP, TIFF/TIF, BMP) or folder.

| Option | Meaning |
| --- | --- |
| `--engine surya, lighton, chandra, chrome-lens, ocria, paddle, pleias, pleias-extended, myna` | OCR engine; default `surya`. |
| `--model MODEL` | Engine model reference; defaults to the selected engine. |
| `--url URL` | OCR/editor server; default `http://127.0.0.1:8080/v1` or `SURYA_INFERENCE_URL`. |
| `--dpi N` | PDF/DjVu render resolution; default 192. |
| `--parallel N` | Parallel requests, chunk size or ONNX threads; default 4. |
| `--format markdown, html, doclang, pdf, docx, odt, epub` | Final format; default `markdown`. `pdf` writes a searchable PDF with the raw OCR text layer. |
| `-o, --output DIR` | Output directory; default `output`. |
| `--name NAME` | Name of the combined document. |
| `--grounding/--no-grounding` | Keep/crop illustrations and send the grounding prompt where supported. |
| `--two-bit-input/--no-two-bit-input` | Quantize page images to 4 grayscale levels before OCR (default off). |
| `--two-bit-images/--no-two-bit-images` | Write output page images and illustrations as 2-bit PNG (default off). |
| `--two-bit-cover/--no-two-bit-cover` | Write the EPUB cover as 2-bit PNG (default off). |
| `--repair-empty/--no-repair-empty` | Retry empty Surya pages. |
| `--force-missed-ocr/--no-force-missed-ocr` | After OCR, retry pages left without content for up to 3 loops (default off). |
| `--fallback-ocr/--no-fallback-ocr` | If the current model still cannot recover missed pages, try the fallback models one page at a time (default off). |
| `--fallback-model-2 ENGINE` | Second-pass fallback OCR engine (default `chandra`). |
| `--fallback-model-3 ENGINE` | Third-pass fallback OCR engine (default `pleias`). |
| `--recursive/--no-recursive` | Search folders recursively; default on. |
| `--batch/--no-batch` | One document per file or one combined document; default per-file for a folder. |
| `--overwrite` | Re-run files whose output already exists. |
| `--resume` | Resume an interrupted session from the output directory. |
| `--no-export` | Stop after OCR/editing and write only `.dclg`. |
| `--webp-images/--no-webp-images` | Convert cropped images to WebP. |
| `--doclang/--no-doclang` | Write the extra edited `.dclg` to `redaction/` (default on; `--keep-ocr-formats` alias). Edited HTML in `redaction/` is always written. |
| `--pandoc-chunk-pages N` | Page chunk size for Pandoc exports. |
| `--manage-server/--no-manage-server` | Start and unload the local OCR model automatically (off by default in the CLI; the frontends enable it). |
| `--events` | Print progress as NDJSON lines for agents/frontends instead of human progress. |
| `--verbose` / `--quiet` | Show page progress / suppress progress messages. |

Metadata and cover:

```bash
--kind book --title "..." --author "..." --publisher "..." --year 1936 \
--identifier "ISBN..." --language pl --cover cover.jpg
```

`--cover` accepts a path, `file:/path` or `url:https://...`. `--language system` uses the system language.

Fixes and editing:

| Option | Meaning |
| --- | --- |
| `--fix/--no-fix` | All post-OCR fixes; default on. |
| `--edit/--no-edit` | AI editor on top of script fixes; default on. |
| `--editor lfm3-1.7b, nanbeige-4.3-3b` | Editor model; default LFM3 1.7B. |
| `--thinking/--no-thinking` | Editor thinking mode; default off. |

Each script/LLM correction can be toggled independently with `--flag/--no-flag`: `--strip-tokens`, `--page-furniture`, `--generate-metadata`, `--numbered-runs`, `--dialogue-lists`, `--merge-lines`, `--reorder-blocks`, `--toc`, `--llm-order`, `--llm-image-breaks`, `--llm-list-levels`, `--llm-merge`, `--llm-headings`, `--llm-metadata`. Long books are edited in 300-page chunks; `SKANLLM_LLM_MAX_PAGES` changes the chunk size and `0` disables LLM fixes.

## Models and engines

```bash
skanllm models list
skanllm models list --json
skanllm models install paddle
skanllm models install ocria --accept-license
skanllm models install pleias
skanllm models install pleias-extended
skanllm models install myna
skanllm models install lfm3-1.7b
skanllm models install nanbeige-4.3-3b
skanllm models remove lighton
```

Names: `surya`, `lighton`, `chandra`, `ocria`, `paddle`, `pleias`, `pleias-extended`, `myna`, `lfm3-1.7b`, `nanbeige-4.3-3b`, or a full model reference (e.g. `hf://…`). OCRia-nano requires explicit `--accept-license` (LlamaIndex licence). Pleias bundles are pinned Hugging Face ONNX downloads (~110 MB and ~233 MB) and need no server. Myna OCR downloads its pinned `myna_ocr` wheel and Hugging Face model bundle (~70 MB) on demand and needs no server.

| Engine | `--engine` | Requirements | Notes |
| --- | --- | --- | --- |
| Surya 2.5 Q8_0 | `surya` | Ramalama server (`serve --detach`) | Default; layout + grounding. |
| LightOnOCR 3 Q4_K_M | `lighton` | `serve --model '<LightOnOCR reference>'` | Text/reflow or grounded blocks; use matching `--model`. |
| Chandra OCR 2 IQ4_NL | `chandra` | `serve --model '<Chandra reference>'` | Layout blocks, tables, math, grounding; MTP speculation; use matching `--model`. |
| Chrome Lens | `chrome-lens` | `chrome-lens-py` + network | Cloud; images go to Google; no server. |
| OCRia-nano | `ocria` | LiteParse runtime/models | CPU; `models install ocria --accept-license`. |
| PaddleOCR | `paddle` | PaddleOCR models + ONNX Runtime | CPU; layout + detector + recogniser; no server/cloud. |
| Pleias-OCR | `pleias` | Pleias bundle + ONNX Runtime | CPU ONNX/NumPy modular OCR; no server/cloud. |
| Pleias-OCR-Extended | `pleias-extended` | Extended bundle + ONNX Runtime | Adds lazy non-Latin handwriting readers and specialists. |
| Myna OCR 1.1.0 | `myna` | `myna_ocr` wheel + Myna models + ONNX Runtime | CPU ONNX document parser: text layer, layout, tables, math; no server/cloud. |

Outside the AppImage, ONNX Runtime must be available for PaddleOCR/Pleias/Myna; install it or point `SKANLLM_ONNXRUNTIME_LIB` at `libonnxruntime.so`.

PDF export needs the optional `ocrgraft` package: `pip install -e '.[pdf]'` on Python 3.11–3.14 (onnxruntime has no 3.15 wheel yet; the AppImage bundles it). Without `--batch` all session files are merged into one searchable PDF in source order; with `--batch` every image and every document gets its own searchable PDF. Ready HTML/DocLang imports cannot be used with `--format pdf` because they have no source scan.

## `skanllm serve` / `stop`

Starts the Surya, LightOnOCR or Chandra server through Ramalama. Options: `--detach`, `--port`, `--model`, `--mtp/--no-mtp`, `--ctx-size`, `--parallel`, `--backend auto|vulkan|rocm`, `--ngl`, `--pull always|missing|never|newer`, `--image`, `--model-draft`, `--spec-type`. Chandra defaults to `ghcr.io/ggml-org/llama.cpp:full-vulkan` (or `full-rocm`) because the IQ GGUF requires a newer llama.cpp than Ramalama 0.26 ships; `--image` overrides it.

```bash
skanllm serve --detach
skanllm serve --detach --model 'hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M'
skanllm serve --detach --model 'hf://prithivMLmods/chandra-ocr-2-IQ-GGUF:IQ4_NL'
skanllm stop
```

## Output and recovery

A single-file run writes `export/<name>.<format>` (or `index.md` inside a folder), `redaction/<name>.html`, optional `redaction/<name>.dclg`, `clean OCR/<name>.html`; `redaction/` is published right after editing and before the final export, so it is visible and survives a crash during export, and the hidden `.skanllm-session/` or `.skanllm-archive/<date>/` with blocks, raw pages and `events.jsonl`. Pages left without OCR content (or with failed OCR blocks rendered as `ocr-error`) are saved as JPEG previews in `missed pages/<name>-page-NNNN.jpg`; with `--force-missed-ocr` the pipeline retries those pages for up to 3 loops before editing/export and removes the folder when they are recovered; `--fallback-ocr` then tries the configured fallback models (by default Chandra on one page at a time, then Pleias) if pages are still missing. `.skanllm-logs/skanllm-errors.log` receives worker failures. A folder also writes `export/index.md` and a combined document. Existing outputs are skipped unless `--overwrite` or `--resume` is used.

`skanllm recover --list` shows checkpoints; `skanllm recover -o recovered [--format html|doclang|docx|odt|epub]` rebuilds documents. `skanllm shrink book.dclg [--webp] [--drop-page-images]` shrinks old embedded page images. `skanllm doclang book.dclg -o out --format epub` converts directly.

## Exit codes and troubleshooting

| Code | Meaning |
| --- | --- |
| `0` | Success. |
| `1` | OCR/export errors; check the printed message and `.skanllm-logs/`. |
| `2` | Invalid command-line arguments. |
| `130` | Interrupted with Ctrl+C. |

- **`Serwer OCR nie odpowiada`** — run `skanllm serve --detach` for Surya, or start LightOnOCR/Chandra with the matching `--model`.
- **Missing PaddleOCR/Pleias/Myna models** — run `skanllm models install paddle` / `pleias` / `pleias-extended` / `myna`, or set them up in Settings → Models.
- **`Brak biblioteki ONNX Runtime`** — use the AppImage or set `SKANLLM_ONNXRUNTIME_LIB`.
- **Chrome Lens** — sends page images to Google; do not use for confidential documents.
- **OCRia-nano** — download requires `--accept-license`; commercial use may need a separate LlamaIndex licence.
- **DOCX/ODT/EPUB** — Pandoc must be installed; the AppImage bundles it.

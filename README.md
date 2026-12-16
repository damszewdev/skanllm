# skanLLM

[![Build AppImage](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml/badge.svg)](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml)

Local OCR for scans and PDFs, with script fixes, an optional AI editor and export to Markdown, HTML, DOCX, ODT, EPUB or DocLang. Seven engines run on one CPU/GPU path, no cloud and no API keys unless you choose Chrome Lens. MIT licensed.

[Wersja polska](README.pl.md) · [CLI reference](docs/CLI.md) · [Architecture notes](PROJECT.md) · [Benchmark](bench/COMPARISON.md)

## How it works

```text
  PDF / DjVu / image / folder                    ready .html / .dclg
               │                                            │
               ▼                                            │
  ┌──────────────────────────────┐                          │
  │ OCR engine                   │  Surya, LightOnOCR,      │
  │ clean OCR/<name>.html        │  Chrome Lens, OCRia,     │
  └──────────────┬───────────────┘  PaddleOCR, Pleias       │
                 └──────────────────────────┬───────────────┘
                                            ▼
  ┌──────────────────────────────────────────────────────────────────┐
  │ Fix flow: script fixes + optional AI editor                      │
  │ checkpoints in .skanllm-workflow/, pause / resume                │
  └──────────────────────────────────┬───────────────────────────────┘
                                     ▼
  ┌──────────────────────────────────────────────────────────────────┐
  │ redaction/<name>.html  (+ .dclg when "Export DocLang" is on)     │
  │ export/<name>.md .html .docx .odt .epub  (chosen final format)   │
  └──────────────────────────────────────────────────────────────────┘
```

`clean OCR/` always keeps the raw engine output. `redaction/` gets the edited HTML and optional DocLang `.dclg`; `export/` gets the chosen final format. Hidden `.skanllm-session/`, `.skanllm-archive/` and `.skanllm-workflow/` hold raw pages, session logs and resumable checkpoints; `skanllm recover` rebuilds documents from them. Paused runs and crashes resume from the last saved page/stage. Large PDFs are processed page by page or in chunks.

## Quick start

Requirements: Python 3.11+, [Ramalama](https://ramalama.ai/) 0.26+ and Podman/Docker for Surya/LightOnOCR; a GPU is optional. For OCRia/PaddleOCR/Pleias only Python + ONNX Runtime (bundled in the AppImage) are needed.

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[desktop]'
.venv/bin/skanllm doctor
.venv/bin/skanllm serve --detach     # Surya through Ramalama; skip for local engines
.venv/bin/skanllm desktop
```

`serve` pulls Surya and starts `http://127.0.0.1:8080/v1`; `stop` shuts it down. The AppImage runs the same commands directly: `./skanllm-0.5.0-x86_64.AppImage ocr …` (no arguments opens the desktop UI). Source requirements: `pandoc` for DOCX/ODT/EPUB, `caesiumclt` for WebP, and `djvulibre` for DjVu.

## CLI

Full flags, exit codes and troubleshooting: [`docs/CLI.md`](docs/CLI.md).

```bash
skanllm ocr document.pdf                      # single file
skanllm ocr ./scans -o result                 # folder: per-file docs + index + combined
skanllm ocr document.pdf --format epub        # final format directly
skanllm ocr document.pdf --engine paddle --no-edit --no-fix
skanllm ocr document.pdf --engine chrome-lens --no-export
skanllm ready output/book.html -o out --format docx
skanllm edit output/book.dclg --editor nanbeige-4.3-3b
skanllm export output/book.dclg --format epub
skanllm models list
skanllm models install paddle
skanllm models install pleias
skanllm models install pleias-extended
skanllm models install ocria --accept-license
```

Input formats: PDF, DjVu, PNG, JPG/JPEG, GIF, WEBP, TIFF/TIF, BMP. A folder produces one file per input, `export/index.md` and a combined document named after the folder; `--no-batch` makes one combined document. Existing results are skipped unless `--overwrite` is passed. `--no-export` stops after OCR/editing with `.dclg` only; `ready`, `edit` and `export` work from HTML/DocLang without OCR.

## Engines

| Engine | `--engine` | Server / network | Notes |
| --- | --- | --- | --- |
| **Surya 2.5 Q8_0** (default) | `surya` | Ramalama, local | Layout, table decoder, grounding crops |
| **LightOnOCR 3 Q4_K_M** | `lighton` | Ramalama, local | Text/reflow or grounded blocks; MTP speculation |
| **Chrome Lens** | `chrome-lens` | Cloud, images go to Google | Detailed paragraph geometry, no grounding |
| **OCRia-nano** | `ocria` | None, CPU | LiteParse runtime; install with `--accept-license` (~134 MB) |
| **PaddleOCR** | `paddle` | None, CPU ONNX | Layout + detection + recognition (~270 MB) |
| **Pleias-OCR** | `pleias` | None, CPU ONNX | 28M modular model (~110 MB) |
| **Pleias-OCR-Extended** | `pleias-extended` | None, CPU ONNX | 60M + lazy handwriting/specialist readers (~233 MB) |

Download and remove models in Settings → Models or with `skanllm models`. The AppImage bundles the ONNX Runtime C library; from source install ONNX Runtime or set `SKANLLM_ONNXRUNTIME_LIB=/path/to/libonnxruntime.so`. Default PDF render DPI is 192 (`--dpi`). Grounding is on by default where supported (Surya illustrations, LightOnOCR images). The AI editor uses **LFM3 1.7B** by default or **Nanbeige 4.3 3B**; long books are edited in 300-page chunks (`SKANLLM_LLM_MAX_PAGES`, `0` disables LLM fixes).

## Formats, editing and re-export

- `--fix/--no-fix` controls all script fixes; each fix has its own `--flag/--no-flag` (token cleanup, running headers, metadata, list/table merging, XY-cut order, TOC, LLM passes). `--edit/--no-edit` controls the AI editor; `--editor` picks the model.
- Every export also writes a validated DocLang `.dclg` in `redaction/` (switchable with `--doclang/--no-doclang`; edited HTML is always kept). Use `skanllm doclang`, `skanllm shrink` or `skanllm recover` for re-export and repair without repeating OCR.
- Desktop: one-click “Full workflow” runs OCR/import → fixes/editor → export with checkpoints, pause/resume and progress bars. Separate buttons remain for manual control. Settings store engine, fixes, editor model, output folder/format; metadata (title, author, publisher, year, ISBN/DOI, language, cover) is set per run. Desktop notifications fire on stage completion only.

## Development

```text
packages/skanllm-core/     engine/editor adapters, pipeline, runner, DocLang, export (skanllm_core)
packages/skanllm-app/      Qt desktop and CLI (skanllm_app)
packages/skanllm-redactor/ AI editor prompt rules (skanllm_redactor)
packages/skanllm-scripts/  validate, export, toc, stats tools (skanllm_scripts)
tests/                     unit tests
docs/                      CLI reference (English and Polish)
bench/                     OCR replay benchmark loop
```

Tests: `.venv/bin/python -m unittest discover -s tests -q`. Repair tools: `skanllm-scripts validate file.dclg`, `skanllm-scripts toc file.html`.

Releases ship the AppImage only: build with `scripts/build_appimage.sh` or the GitHub workflow `.github/workflows/appimage.yml`; output is `dist/skanllm-<version>-x86_64.AppImage`, carrying a GPG `.asc` signature. Verify it with `gpg --import skanllm-signing-key.asc` and `gpg --verify skanllm-<version>-x86_64.AppImage.asc skanllm-<version>-x86_64.AppImage`. The public key is [`packaging/appimage-signing-key.asc`](packaging/appimage-signing-key.asc). Download releases from [GitHub Releases](https://github.com/damszewdev/skanllm/releases).

## Licence

Code is MIT ([`LICENSE`](LICENSE)). Surya code is Apache 2.0 and its GGUF weights use a modified OpenRAIL-M licence; PP-DocLayoutV4/PP-OCRv6 are Apache 2.0; Pleias-OCR bundles are MIT; ONNX Runtime is MIT. OCR can make mistakes — review output before publishing.

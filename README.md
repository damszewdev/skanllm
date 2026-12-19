# skanLLM

[![Build AppImage](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml/badge.svg)](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml)

Local OCR for scans and PDFs, with script fixes, an optional AI editor and export to Markdown, HTML, searchable PDF, DOCX, ODT, EPUB or DocLang. Eight engines run on one CPU/GPU path, no cloud and no API keys unless you choose Chrome Lens. MIT licensed.

[Wersja polska](README.pl.md) · [CLI reference](docs/CLI.md) · [Architecture notes](PROJECT.md) · [UX rules](docs/UX.md) · [Benchmark](bench/COMPARISON.md)

## How it works

![skanLLM workflow](docs/workflow.png)

The repository ships three separate frontends/backends around one `skanllm_core` pipeline:

- **skanLLM** (`skanllm`) — minimal backend package for CLI and agents (no Qt dependency).
- **skanLLM-qt** (`skanllm-qt`) — the PySide6 desktop frontend.
- **skanLLM-nativeshell** (`packages/skanllm-nativeshell`) — the NativeShell (NSH) TSX frontend; its desktop entry keeps the display name **skanLLM**.

`clean OCR/` always keeps the raw engine output. `redaction/` gets the edited HTML and optional DocLang `.dclg`; `export/` gets the chosen final format. Hidden `.skanllm-session/`, `.skanllm-archive/` and `.skanllm-workflow/` hold raw pages, session logs and resumable checkpoints; `skanllm recover` rebuilds documents from them. Paused runs and crashes resume from the last saved page/stage. Large PDFs are processed page by page or in chunks.

## Quick start

Requirements: Python 3.11+, [Ramalama](https://ramalama.ai/) 0.26+ and Podman/Docker for Surya/LightOnOCR/Chandra; a GPU is optional. For OCRia/PaddleOCR/Pleias only Python + ONNX Runtime (bundled in the AppImage) are needed.

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[pdf]'               # backend CLI (Python 3.11–3.14 for PDF layer)
.venv/bin/pip install -e packages/skanllm-qt    # Qt frontend
.venv/bin/skanllm doctor
.venv/bin/skanllm serve --detach                # Surya through Ramalama; skip for local engines
.venv/bin/skanllm-qt                            # Qt desktop UI
```

`serve` pulls Surya and starts `http://127.0.0.1:8080/v1`; `stop` shuts it down. The AppImage runs the same commands directly: `./skanllm-0.5.3-x86_64.AppImage` opens the Qt UI, while `./skanllm-0.5.3-x86_64.AppImage ocr …` runs the backend CLI; inside the AppImage `skanllm` is the CLI and `skanllm-qt` opens the Qt UI. NativeShell frontend: `cd packages/skanllm-nativeshell && nsh check && nsh test && nsh run`. On first launch the Qt wizard detects CPU, RAM and GPU, recommends an OCR engine and AI editor model for that hardware, and lets you choose both. Source requirements: `pandoc` for DOCX/ODT/EPUB, `caesiumclt` for WebP, and `djvulibre` for DjVu. The `[pdf]` extra installs `ocrgraft` (Apache-2.0) for searchable PDF export; it currently needs Python 3.11–3.14 because `onnxruntime` has no 3.15 wheel yet, and is bundled in the AppImage.

## CLI

Full flags, exit codes and troubleshooting: [`docs/CLI.md`](docs/CLI.md).

```bash
skanllm ocr document.pdf                      # single file
skanllm ocr ./scans -o result                 # folder: per-file docs + index + combined
skanllm ocr document.pdf --format epub        # final format directly
skanllm ocr document.pdf --format pdf         # searchable PDF with OCR layer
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
skanllm-qt                                     # Qt desktop frontend
```

CLI calls changed with the split: `skanllm` is now the backend CLI only (`skanllm desktop` and `skanllm-desktop` were removed), `skanllm-qt` opens the Qt UI, and the NativeShell frontend is run with `nsh run` in `packages/skanllm-nativeshell` (or packaged as `skanLLM`). The backend also exposes `--events` (NDJSON progress for agents) and `--manage-server` (automatic local model start/stop).

Input formats: PDF, DjVu, PNG, JPG/JPEG, GIF, WEBP, TIFF/TIF, BMP. A folder produces one file per input, `export/index.md` and a combined document named after the folder; `--no-batch` makes one combined document. Existing results are skipped unless `--overwrite` is passed. `--no-export` stops after OCR/editing with `.dclg` only; `ready`, `edit` and `export` work from HTML/DocLang without OCR.

## Engines

| Engine | `--engine` | Server / network | Notes |
| --- | --- | --- | --- |
| **Surya 2.5 Q8_0** (default) | `surya` | Ramalama, local | Layout, table decoder, grounding crops |
| **LightOnOCR 3 Q4_K_M** | `lighton` | Ramalama, local | Text/reflow or grounded blocks; MTP speculation |
| **Chandra OCR 2 IQ4_NL** | `chandra` | Ramalama, local | Layout blocks, tables, math and 90+ languages; MTP speculation |
| **Chrome Lens** | `chrome-lens` | Cloud, images go to Google | Detailed paragraph geometry, no grounding |
| **OCRia-nano** | `ocria` | None, CPU | LiteParse runtime; install with `--accept-license` (~134 MB) |
| **PaddleOCR** | `paddle` | None, CPU ONNX | Layout + detection + recognition (~270 MB) |
| **Pleias-OCR** | `pleias` | None, CPU ONNX | 28M modular model (~110 MB) |
| **Pleias-OCR-Extended** | `pleias-extended` | None, CPU ONNX | 60M + lazy handwriting/specialist readers (~233 MB) |

Download and remove models in Settings → Models or with `skanllm models`. The AppImage bundles the ONNX Runtime C library; from source install ONNX Runtime or set `SKANLLM_ONNXRUNTIME_LIB=/path/to/libonnxruntime.so`. Default PDF render DPI is 192 (`--dpi`). Grounding is on by default where supported (Surya illustrations, LightOnOCR and Chandra images). The AI editor uses **LFM3 1.7B** by default or **Nanbeige 4.3 3B**; long books are edited in 300-page chunks (`SKANLLM_LLM_MAX_PAGES`, `0` disables LLM fixes).

## Formats, editing and re-export

- `--fix/--no-fix` controls all script fixes; each fix has its own `--flag/--no-flag` (token cleanup, running headers, metadata, list/table merging, XY-cut order, TOC, LLM passes). `--edit/--no-edit` controls the AI editor; `--editor` picks the model.
- Every export also writes a validated DocLang `.dclg` in `redaction/` (switchable with `--doclang/--no-doclang`; edited HTML is always kept). Use `skanllm doclang`, `skanllm shrink` or `skanllm recover` for re-export and repair without repeating OCR.
- `--format pdf` grafts the raw per-page OCR text back onto the original scans with `ocrgraft` (`fill=False`), so the invisible text layer matches the scan even after fixes/editing. Without `--batch`, all files in the session are merged into one searchable PDF; with `--batch`, every image and every document becomes its own searchable PDF. Source PDFs, DjVu and images are accepted; ready HTML/DocLang imports have no scan to graft onto.
- Desktop: one-click “Full workflow” runs OCR/import → fixes/editor → export with checkpoints, pause/resume and progress bars. Separate buttons remain for manual control. Settings store engine, fixes, editor model, output folder/format; metadata (title, author, publisher, year, ISBN/DOI, language, cover) is set per run. Desktop notifications fire on stage completion only.

## Development

```text
packages/skanllm-core/        shared OCR/edit/export library (skanllm_core)
packages/skanllm-cli/         minimal backend CLI for CLI/agents (skanllm_cli, command skanllm)
packages/skanllm-qt/          Qt desktop frontend (skanllm_qt, command skanllm-qt)
packages/skanllm-nativeshell/ NativeShell TSX frontend (nsh, display name skanLLM)
packages/skanllm-redactor/    AI editor prompt rules (skanllm_redactor)
packages/skanllm-scripts/     validate, export, toc, stats tools (skanllm_scripts)
tests/                        unit tests
docs/                         CLI reference (English and Polish)
bench/                        OCR replay benchmark loop
```

Tests: `.venv/bin/python -m unittest discover -s tests -q` and `cd packages/skanllm-nativeshell && nsh check && nsh test`. `tests/test_model_proof.py` checks every installed OCR engine against one sample file per supported input format (`tests/model_proof/`, expected text in `expected.txt`); engines without models/runtime are skipped, and Chrome Lens needs `SKANLLM_PROOF_CLOUD=1`. Repair tools: `skanllm-scripts validate file.dclg`, `skanllm-scripts toc file.html`.

Releases ship the AppImage only: build with `scripts/build_appimage.sh` or the GitHub workflow `.github/workflows/appimage.yml`; output is `dist/skanllm-<version>-x86_64.AppImage`, carrying a GPG `.asc` signature. Verify it with `gpg --import skanllm-signing-key.asc` and `gpg --verify skanllm-<version>-x86_64.AppImage.asc skanllm-<version>-x86_64.AppImage`. The public key is [`packaging/appimage-signing-key.asc`](packaging/appimage-signing-key.asc). Download releases from [GitHub Releases](https://github.com/damszewdev/skanllm/releases).

## Licence

Code is MIT ([`LICENSE`](LICENSE)). Surya code is Apache 2.0 and its GGUF weights use a modified OpenRAIL-M licence; Chandra OCR 2 weights use OpenRAIL-M; PP-DocLayoutV4/PP-OCRv6 are Apache 2.0; Pleias-OCR bundles are MIT; ocrgraft is Apache 2.0; ONNX Runtime is MIT. OCR can make mistakes — review output before publishing.

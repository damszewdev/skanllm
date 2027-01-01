# skanLLM backend

[![Build AppImage](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml/badge.svg)](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml)

Minimal backend for local OCR of scans and PDFs, with script fixes, an optional AI editor and export to Markdown, HTML, searchable PDF, DOCX, ODT, EPUB or DocLang. Nine engines run on one CPU/GPU path, no cloud and no API keys unless you choose Chrome Lens. MIT licensed.

This repository contains only the backend package and CLI (`skanllm`) for CLI users and agents. The two desktop frontends are separate repositories:

- **Qt frontend** — [`damszewdev/skanllm-qt`](https://github.com/damszewdev/skanllm-qt) (`skanllm-qt` command, PySide6 UI, desktop entry, AppImage packaging). The program-menu display name is **skanLLM**.
- **NativeShell frontend** — [`damszewdev/skanLLM-nsh`](https://github.com/damszewdev/skanLLM-nsh) (full Qt-layout NSH TSX port for GPUI and Linux GTK, display name **skanLLM**).

[Wersja polska](README.pl.md) · [CLI reference](docs/CLI.md) · [Architecture notes](PROJECT.md) · [Qt UX rules](https://github.com/damszewdev/skanllm-qt/blob/main/docs/UX.md) · [Benchmark](bench/COMPARISON.md)

## How it works

![skanLLM workflow](docs/workflow.png)

`clean OCR/` always keeps the raw engine output. `redaction/` gets the edited HTML and optional DocLang `.dclg`; `export/` gets the chosen final format. Hidden `.skanllm-session/`, `.skanllm-archive/` and `.skanllm-workflow/` hold raw pages, session logs and resumable checkpoints; `skanllm recover` rebuilds documents from them. Paused runs and crashes resume from the last saved page/stage. Large PDFs are processed page by page or in chunks.

## Quick start

Requirements: Python 3.11+, [Ramalama](https://ramalama.ai/) 0.26+ and Podman/Docker for Surya/LightOnOCR/Chandra; a GPU is optional. For OCRia/PaddleOCR/Pleias/Myna only Python + ONNX Runtime (bundled in the AppImage) are needed.

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[pdf]'               # backend CLI (Python 3.11–3.14 for PDF layer)
.venv/bin/skanllm doctor
.venv/bin/skanllm serve --detach                # Surya through Ramalama; skip for local engines
.venv/bin/skanllm ocr document.pdf --format pdf
```

`serve` pulls Surya and starts `http://127.0.0.1:8080/v1`; `stop` shuts it down. The backend package has no PySide6/Qt dependency and `skanllm` has no implicit GUI launch; `skanllm desktop` and `skanllm-desktop` were removed.

Install a desktop frontend separately:

```bash
# Qt frontend (sibling checkout of damszewdev/skanllm-qt)
.venv/bin/pip install -e '../skanllm-qt'
.venv/bin/skanllm-qt

# NativeShell frontend (sibling checkout of damszewdev/skanLLM-nsh)
cd ../skanLLM-nsh && nsh check && nsh test && nsh run
```

The AppImage bundles the backend CLI (`skanllm`) and the Qt frontend (`skanllm-qt`): `./skanllm-0.5.13-x86_64.AppImage` opens the Qt UI, while `./skanllm-0.5.13-x86_64.AppImage ocr …` runs the backend CLI. On first launch the Qt wizard detects CPU, RAM and GPU, recommends an OCR engine and AI editor model for that hardware, and lets you choose both. Source requirements: `pandoc` for DOCX/ODT/EPUB, `caesiumclt` for WebP, and `djvulibre` for DjVu. The `[pdf]` extra installs `ocrgraft` (Apache-2.0) for searchable PDF export; it currently needs Python 3.11–3.14 because `onnxruntime` has no 3.15 wheel yet, and is bundled in the AppImage.

## CLI

Full flags, exit codes and troubleshooting: [`docs/CLI.md`](docs/CLI.md).

```bash
skanllm ocr document.pdf                      # single file
skanllm ocr ./scans -o result                 # folder: per-file docs + index + combined
skanllm ocr document.pdf --format epub        # final format directly
skanllm ocr document.pdf --format pdf         # searchable PDF with OCR layer
skanllm ocr document.pdf --engine paddle --no-edit --no-fix
skanllm ocr document.pdf --engine chrome-lens --no-export
skanllm ocr document.pdf --events             # NDJSON progress for agents/frontends
skanllm ocr document.pdf --manage-server      # start/unload local OCR model automatically
skanllm run scans/ -o result --format pdf --events --manage-server
skanllm info --json                           # engines, editors, hardware recommendation
skanllm ready output/book.html -o out --format docx
skanllm edit output/book.dclg --editor nanbeige-4.3-3b
skanllm export output/book.dclg --format epub
skanllm models list
skanllm models install paddle
skanllm models install pleias
skanllm models install pleias-extended
skanllm models install myna
skanllm models install ocria --accept-license
```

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
| **Myna OCR 1.1.0** | `myna` | None, CPU ONNX | Compact document parser: text layer, layout, tables and math (~70 MB) |

Download and remove models with `skanllm models` or the frontend Model Manager. The AppImage bundles the ONNX Runtime C library; from source install ONNX Runtime or set `SKANLLM_ONNXRUNTIME_LIB=/path/to/libonnxruntime.so`. Myna downloads its `myna_ocr` wheel and pinned Hugging Face model bundle on demand. Default PDF render DPI is 192 (`--dpi`). Grounding is on by default where supported (Surya illustrations, LightOnOCR and Chandra images). The AI editor uses **LFM3 1.7B** by default or **Nanbeige 4.3 3B**; long books are edited in 300-page chunks (`SKANLLM_LLM_MAX_PAGES`, `0` disables LLM fixes).

## Formats, editing and re-export

- `--fix/--no-fix` controls all script fixes; each fix has its own `--flag/--no-flag` (token cleanup, running headers, metadata, list/table merging, XY-cut order, TOC, LLM passes). `--edit/--no-edit` controls the AI editor; `--editor` picks the model.
- Every export also writes a validated DocLang `.dclg` in `redaction/` (switchable with `--doclang/--no-doclang`; edited HTML is always kept). Use `skanllm doclang`, `skanllm shrink` or `skanllm recover` for re-export and repair without repeating OCR.
- `--format pdf` grafts the raw per-page OCR text back onto the original scans with `ocrgraft` (`fill=False`), so the invisible text layer matches the scan even after fixes/editing. Without `--batch`, all files in the session are merged into one searchable PDF; with `--batch`, every image and every document becomes its own searchable PDF. Source PDFs, DjVu and images are accepted; ready HTML/DocLang imports have no scan to graft onto.
- The Qt frontend provides a one-click “Full workflow” (OCR/import → fixes/editor → export) with checkpoints, pause/resume and progress bars, plus separate manual buttons, metadata fields and stage-completion notifications. See the [Qt repository](https://github.com/damszewdev/skanllm-qt).

## Development

```text
packages/skanllm-core/        shared OCR/edit/export library (skanllm_core)
packages/skanllm-cli/         minimal backend CLI for CLI/agents (skanllm_cli, command skanllm)
packages/skanllm-redactor/    AI editor prompt rules (skanllm_redactor)
packages/skanllm-scripts/     validate, export, toc, stats tools (skanllm_scripts)
tests/                        backend unit tests
docs/                         CLI reference (English and Polish)
bench/                        OCR replay benchmark loop
```

Tests: `.venv/bin/python -m unittest discover -s tests -q`. `tests/test_model_proof.py` checks every installed OCR engine against one sample file per supported input format (`tests/model_proof/`, expected text in `expected.txt`); engines without models/runtime are skipped, and Chrome Lens needs `SKANLLM_PROOF_CLOUD=1`. Repair tools: `skanllm-scripts validate file.dclg`, `skanllm-scripts toc file.html`. Frontend tests live in their repositories (`skanllm-qt`: `QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -q`; `skanLLM-nsh`: `nsh check && nsh test`).

## Releases

Releases ship the AppImage only. The release workflow lives in this repository (`.github/workflows/appimage.yml`): on a `v*` tag it checks out the matching `damszewdev/skanllm-qt` tag, builds the AppImage with the scripts from the Qt repository, runs the backend and Qt unit tests, signs the AppImage with GPG and uploads the `.AppImage`, `.asc` signature and checksum to [GitHub Releases](https://github.com/damszewdev/skanllm/releases). For a local build use `../skanllm-qt/scripts/build_appimage.sh` with `SKANLLM_BACKEND` pointing at this repository (or sibling checkout). Output is `dist/skanllm-<version>-x86_64.AppImage`. Verify it with `gpg --import skanllm-signing-key.asc` and `gpg --verify skanllm-<version>-x86_64.AppImage.asc skanllm-<version>-x86_64.AppImage`; the public key is in the [Qt repository](https://github.com/damszewdev/skanllm-qt/blob/main/packaging/appimage-signing-key.asc).

## Licence

Code is MIT ([`LICENSE`](LICENSE)). Surya code is Apache 2.0 and its GGUF weights use a modified OpenRAIL-M licence; Chandra OCR 2 weights use OpenRAIL-M; PP-DocLayoutV4/PP-OCRv6 are Apache 2.0; Pleias-OCR bundles are MIT; Myna OCR and its weights are Apache 2.0; ocrgraft is Apache 2.0; ONNX Runtime is MIT. OCR can make mistakes — review output before publishing.

# skanLLM

[![Build AppImage](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml/badge.svg)](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml)

Local OCR for scans and PDFs with Surya 2.5, LightOnOCR 3 or Chrome Lens. Everything runs on your machine by default, with no cloud and no API keys. Save the result as Markdown, HTML, DOCX, ODT or EPUB; a validated DocLang XML is always written next to it. MIT licensed, status: 0.4.x, actively maintained.

[Wersja polska](README.pl.md)

**Why this instead of cloud OCR:** documents never leave the machine, it runs on CPU as well (GPU only makes it faster), and after recognition scripts plus an AI redactor fix reading order, running heads, lists and the table of contents. On the 33-page benchmark corpus CER drops from 0.092 to 0.041 without re-running OCR; the comparison groups results by release and explains every error category — see [`bench/results/COMPARISON.md`](bench/results/COMPARISON.md).

## Quick start

Requirements: Python 3.11+, [Ramalama](https://ramalama.ai/) 0.26+, and Podman or Docker. A GPU (AMD, NVIDIA, Intel) is optional.

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[desktop]'
.venv/bin/skanllm doctor
.venv/bin/skanllm serve --detach
.venv/bin/skanllm desktop
```

Below we use the `skanllm` shortcut. In a fresh venv activate it (`source .venv/bin/activate`) or keep typing `.venv/bin/skanllm`. `serve` pulls the Surya model through Ramalama and starts a local server at `http://127.0.0.1:8080/v1`; `desktop` opens the native Qt interface. Stop the server with `skanllm stop`; `doctor` checks dependencies, the model and the connection.

## OCR from the terminal

```bash
skanllm ocr document.pdf                  # a single file
skanllm ocr ./scans -o result             # a folder, searched recursively
skanllm ocr document.pdf --format epub    # straight to EPUB
```

Supported inputs: PDF, DjVu, PNG, JPG, JPEG, GIF, WEBP, TIFF, TIF and BMP. DjVu pages are rendered with DjVuLibre (`ddjvu`); install the `djvulibre` package if it is missing. Files are ordered naturally (`page2.png` before `page10.png`). A folder produces one document per file, an `index.md`, and a merged document named after the folder (`scans.md` for a folder called `scans`); PDFs get `## Page N` headings. Existing results are skipped — use `--overwrite` to replace them.

## Crash recovery

While OCR runs, the output folder keeps raw, uncorrected HTML and blocks under `.skanllm-session/`, plus a JSONL event log. Every finished file also leaves its raw OCR HTML in `clean OCR/`, before the post-OCR fixes run. Loading a saved session archives the checkpoint as `.skanllm-session-<date>/` instead of deleting it, so blocks, raw pages and the event log stay on disk. The Progress panel has Pause/Resume: pause finishes the pages already sent to the model, saves the checkpoint and stops the queue; Resume continues from that checkpoint. It also has an After finishing selector (do nothing, quit the app, suspend or shut down the computer) and stage-completion desktop notifications, which can be turned off in Settings; there is no notification per file. After a crash the next start offers to resume OCR from the last saved page or load the saved pages as ready OCR. A finished run no longer deletes its checkpoint: the whole session moves to `.skanllm-archive/<date>/` with blocks, raw pages and `events.jsonl`, and only an explicit Discard removes it. `skanllm recover --list` shows what can be restored, and `skanllm recover -o <folder>` rebuilds HTML, ODT, DOCX, EPUB or DocLang from any checkpoint; the desktop session tab opens archives the same way. Worker failures are appended to `.skanllm-logs/skanllm-errors.log`. If the OCR server dies mid-run, skanLLM now restarts it and retries the batch; when empty answers persist it stops instead of saving blank pages, so a resumed session redoes only the missing pages. Large documents (over 40 pages) keep downscaled page JPEGs in `.skanllm-pages/` so exports and re-exports can show the scans without loading whole PDFs into memory. DocLang above 80 pages is streamed page by page and skips the full validation pass, so a multi-thousand-page export no longer needs gigabytes of RAM. Page scans are embedded as downscaled JPEGs (PNG only for small crops) only for documents up to 1000 pages; larger ones keep text and figures, like the HTML export. `skanllm shrink <file.dclg>` rewrites older PNG-heavy files without re-running OCR, and `--drop-page-images` removes full-page scans entirely.

## Formats, DocLang and re-export

```bash
skanllm ocr document.pdf --format html   # html, docx, odt, epub
skanllm doclang output/book.dclg --format epub
```

Every export also writes a `.dclg` file: standalone XML with images embedded as `data:` URIs, checked against XSD and Schematron. It is the canonical source for a later export without OCR.

The desktop workflow is staged: load OCR (or ready HTML/DocLang), optionally run AI editing, then export. “Load OCR”, “Run AI editing” and “Export” are separate buttons; ready files can be exported to another format without editing, and the format can be changed and exported again. Settings holds the defaults (engine, fixes, editor model, output format/folder), while the input and export rows hold the current document choices. Output format, metadata (author, publisher, ISBN/DOI, language, cover) and post-OCR fixes are set in the main window and in Settings; every script or AI-redactor correction can be switched off separately. DOCX, ODT and EPUB need `pandoc` on `PATH` — the AppImage bundles it.

## Engines

- **Surya 2.5 Q8_0** — the default; keeps page layout and crops illustrations (grounding).
- **LightOnOCR 3 Q4_K_M** — a faster text-only variant: `skanllm serve --detach --model 'hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M'`.
- **Chrome Lens** — an optional cloud mode; images go to Google, so the app warns before enabling it. No grounding support.

Ramalama is needed for Surya and LightOnOCR (it runs the model locally); Chrome Lens works without it. Text-only engines use reflow, without block coordinates. The default PDF render resolution is 192 DPI (`--dpi`). The OCR model is not bundled — Ramalama downloads it separately. Settings → Models lists the OCR and AI-editor models, shows whether each one is installed and its size, streams download progress, and can delete a model to free disk. The editor can run LFM3 1.7B (fast default) or Nanbeige 4.3 3B (better JSON structure). Nanbeige downloads its DFlash 2 draft model on first edit and uses lossless speculative decoding; a Settings switch enables the model's thinking mode. Settings → Models also offers OCRia-nano (LiteParse, CPU): the optional runtime and models (~134 MB) are downloaded on demand after accepting LlamaIndex's model licence.

## Project layout

```text
packages/
  skanllm-core/      OCR, document flow, DocLang, export (skanllm_core)
  skanllm-app/       Qt interface and CLI (skanllm_app)
  skanllm-redactor/  AI redactor rules for post-OCR fixes (skanllm_redactor)
  skanllm-scripts/   validate, export, toc, stats (skanllm_scripts)
tests/               unit tests
bench/               OCR replay benchmark: corpus, baseline, diff
```

Tests: `.venv/bin/python -m unittest discover -s tests -q`. Repair tools: `skanllm-scripts validate file.dclg`, `skanllm-scripts toc file.html`.

## Packages

- **AppImage**: `scripts/build_appimage.sh`, workflow `.github/workflows/appimage.yml`; file `dist/skanllm-<version>-x86_64.AppImage`. Bundles Qt, pandoc and caesiumclt. Releases carry a GPG signature (`.AppImage.asc`) made with [`packaging/appimage-signing-key.asc`](packaging/appimage-signing-key.asc):

  ```bash
  gpg --import skanllm-signing-key.asc
  gpg --verify skanllm-<version>-x86_64.AppImage.asc skanllm-<version>-x86_64.AppImage
  ```

Releases ship the AppImage only; Windows and macOS packages are no longer built. The Python app still runs from source on any platform with Python 3.11+.

Built packages: [Releases](https://github.com/damszewdev/skanllm/releases).

## Licence

The code is MIT licensed ([`LICENSE`](LICENSE)). The [datalab-to/surya-ocr-2.5-gguf](https://huggingface.co/datalab-to/surya-ocr-2.5-gguf) weights use a modified OpenRAIL-M licence and Surya's code is Apache 2.0; check the model page for commercial terms. OCR can make mistakes on small or blurry scans — review the result before publishing.

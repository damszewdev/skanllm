# PROJECT.md

## Purpose

- Minimal backend for local OCR of scans, PDFs, DjVu and image folders, followed by script fixes, an optional AI editor and export to Markdown, HTML, searchable PDF, DOCX, ODT, EPUB or DocLang.
- Three separate repositories share the pipeline:
  - `damszewdev/skanllm` (this repository) — minimal `skanllm` backend package and CLI for CLI/agents (no Qt dependency).
  - `damszewdev/skanllm-qt` — PySide6 desktop frontend (`skanllm-qt`), desktop entry (display name **skanLLM**) and AppImage packaging.
  - `damszewdev/skanLLM-nsh` — NativeShell (NSH) TSX frontend (`skanLLM`) driving the backend CLI.
- Releases ship the GPG-signed x86_64 AppImage built on Arch Linux with `quick-sharun`. The release workflow lives in this backend repository (`.github/workflows/appimage.yml`) and checks out the matching tag of `skanllm-qt`, where the build scripts/assets live. Ramalama, Podman and model weights remain host dependencies; ONNX Runtime and Pandoc are bundled.

## Architecture

- Repository layout: root `pyproject.toml` is the minimal `skanllm` backend distribution (`skanllm_core`, `skanllm_cli`, `skanllm_redactor`, `skanllm_scripts`; console command `skanllm`, no PySide6). Frontend code is not kept in this repository. `server.py` starts the backend through `python -m skanllm_cli serve`. The backend CLI supports `--events` NDJSON progress and `--manage-server` for automatic local model start/unload; it has no implicit GUI launch (`skanllm desktop` and `skanllm-desktop` were removed). `skanllm_cli.ui_api` exposes the structured frontend/agent API: `run` (multi-input staged/full workflow, retained result, pause file), `info`, `files`, `metadata`, `session` and `workflow` JSON commands.
- `skanllm_core.paths` names every output file/folder. Visible results are `clean OCR/` (raw engine output), `redaction/` (edited HTML plus optional `.dclg`; the “Export DocLang” switch controls only the `.dclg`) and `export/` (chosen final format). Hidden `.skanllm-session/`, `.skanllm-archive/`, `.skanllm-pages/`, `.skanllm-sources/`, `.skanllm-logs/` and `.skanllm-workflow/` remain at the output root; `.skanllm-sources/` keeps copied in-memory uploads for the PDF layer and is cleaned on a new run.
- `RunConfig` carries one run from CLI arguments or frontend settings; `events.py` declares progress event names/fields; `errors.py` gives user-facing errors stable codes translated from `locales/*.json`; `paths.py` centralises directories. `.skanllm-session/session.json` is the session progress database: `plan()` stores the fixed document/page inventory (`total_files`, `total_pages`, per-document `total_pages`) and every checkpoint/status update writes `completed_files`, `completed_pages`, `next` and per-document progress; resume reads that inventory and input paths directly instead of re-reading inputs or recounting pages (old checkpoints migrate once). `runner.py` owns the explicit OCR/import → edit → export order, workflow checkpoints, pause/resume and cancellation. Adding a step or option is a local change in these modules.
- OCR engines live in `skanllm_core.engines`, one adapter file per engine family: `surya`, `lighton`, `chandra`, `chrome_lens`, `ocria`, `paddle`, `pleias` for both Pleias bundles, and `myna` for Myna OCR. Adapters declare capabilities (`needs_server`, `cloud`, grounding/MTP support, DPI/parallel relevance, empty-page repair) and own recognition plus `status/install/remove`, `preflight`, `open` and `recognize_file`. The pipeline, CLI and frontends ask the adapter instead of branching on engine names; `managed_local_server` uses `needs_server`.
- Surya 2.5 Q8_0 is the default through `surya-ocr` `RecognitionPredictor` and Ramalama (`hf://datalab-to/surya-ocr-2.5-gguf:Q8_0`, `--jinja`, `--special`, `--image-min-tokens 1024`). LightOnOCR 3 and Chandra OCR 2 use Ramalama's OpenAI-compatible vision API and MTP speculation by default; Chandra (`hf://prithivMLmods/chandra-ocr-2-IQ-GGUF:IQ4_NL`) sends the `ocr_layout` HTML prompt and parses `data-label`/`data-bbox` blocks. Chrome Lens is the optional cloud mode (images go to Google, detailed paragraph geometry, no grounding). OCRia-nano uses an on-demand LiteParse runtime (~134 MB, LlamaIndex licence). PaddleOCR runs PP-DocLayoutV4 + PP-OCRv6 det/rec on CPU through ONNX Runtime (~270 MB). Pleias-OCR and Pleias-OCR-Extended are pinned Hugging Face ONNX bundles (~110 MB and ~233 MB; Extended skips the optional ~1.3 GB language-prior folder and PyTorch weights) installed under `~/.local/share/skanllm/models`; `skanllm_core.onnx_runtime` serves them through an `onnxruntime` compatibility shim when the Python wheel is absent. Myna OCR 1.1.0 (`myna`) downloads the pinned `myna_ocr` pure-Python wheel into `~/.local/share/skanllm/runtimes` and the pinned `greasebird/myna-ocr` model bundle (~70 MB) into `~/.local/share/skanllm/models/myna-ocr`; it runs on CPU through the same ONNX Runtime shim, reads PDF text layers/scans and multi-page TIFF images (DjVu is converted to PDF), and emits page Markdown with tables and math.
- Grounding is on by default where supported: Surya embeds crops of `Picture`/`Figure`/`Diagram` blocks; LightOnOCR parses `![label](x1,y1,x2,y2)` markers; Chandra parses `data-label`/`data-bbox` HTML blocks; both embed described images and drop blocks under 1% of the page. Image widths are emitted as a percentage of the source page so Pandoc formats scale them. Chrome Lens, OCRia and Pleias write Markdown/reflow; PaddleOCR and LightOnOCR/Chandra without grounding also reflow; Surya, PaddleOCR and Chrome Lens retain layout geometry.
- PDF pages are processed in bounded batches to keep memory flat: Surya page chunks and JPEG page caches above 40 pages; LightOnOCR/Chandra/Chrome Lens up to 4 pages, PaddleOCR 1–2 pages with session checkpoints, Pleias up to 4 pages, OCRia via LiteParse, Myna via its per-page converter. Page-parallel adapters (Surya, LightOnOCR, Chandra) feed one cross-file page queue with a 20-page lookahead window (`PAGE_PREFETCH_PAGES`): workers render and recognize pages independently within `--parallel`, while the main thread reassembles pages per file, appends ordered checkpoints (`append_blocks`/`append_markdown`), finalizes completed files in input order and keeps pause/cancel/resume and ETA semantics. Finished documents retained from checkpoints are `LazyExportDocument` proxies (`is_deferred`) that keep only names/metadata until editing or export actually needs their blocks; covers are likewise loaded lazily from `cover_path` instead of holding PIL images per file. Document-oriented/thread-affine engines stay on the per-file path. All engines report processed pages, pages/second, ETA and queue progress; the queue first inventories all pages (PDF/DjVu page counts plus one per image), reports active elapsed time excluding pauses and derives ETA from the average throughput of the last 50 processed pages (`QueueEta.WINDOW_PAGES`) on the `queue_*` progress fields.
- Fix flow runs after OCR. Scripts remove repeated headers/footers/page numbers, join broken lines (respecting abbreviations), rebuild lists, merge tables continued across pages, apply XY-cut ordering to clear multi-column pages, normalise heading levels, remove scanned TOC blocks and generate a replacement TOC. Part headings (`Księga pierwsza …`) and Roman chapters are unified into a two-level TOC; HTML/Markdown get linked TOCs, DOCX/EPUB use Pandoc `--toc`, ODT gets a static nested list. Imported HTML skips order validation because its block order comes from the original OCR.
- The optional AI editor is `FlowEditor` in `skanllm_core.editors`; `editors/models.py` declares model adapters (LFM3 1.7B default, Nanbeige 4.3 3B with DFlash 2 draft + thinking mode) and `status/install/remove/ensure_draft`. The editor returns JSON level arrays/actions, never replacement text; malformed output keeps deterministic results. Long books are chunked with `SKANLLM_LLM_MAX_PAGES` (300, one-page lookahead); headings/lists/merges/image requests are batched, `0` disables LLM fixes. The backend stops the OCR container, starts the editor and unloads it.
- `skanllm_core.llm` is the one OpenAI-compatible chat request path used by LightOnOCR, Chandra and the editor. `skanllm_core.catalog` merges engine/editor models for `skanllm models` and frontend model managers (including the OCRia licence prompt). `skanllm_core.onnx_runtime` is the minimal ctypes ONNX Runtime binding used by PaddleOCR and as the fallback `onnxruntime` shim for Pleias and Myna.
- Import workflow: `ready`/`edit`/`export` rebuild `ExportDocument` from `.dclg` or legacy OCR HTML (`data-page`, `data-label`, `data-bbox`, images, metadata) and run the same fix/editor/export path without OCR. `.dclg` is preferred.
- DocLang is standalone XML with `data:` URI images validated through XSD + Schematron. The editor treats headings as the only TOC candidates; page furniture never enters the TOC; levels stay contiguous and duplicate/running headings collapse. TOC conventions are inferred per document (`pdf_toc` from the PDF outline is an optional override). Dialogue `<list>` blocks become `– ` paragraphs; genuine lists stay lists. Normalisation never drops images/tables.
- Export writes Markdown (YAML frontmatter), self-contained HTML, searchable PDF via `skanllm_core.pdf_layer` + `ocrgraft` (raw per-page OCR text captured before fixes/editing, `fill=False`; non-batch merges all session sources into one PDF, batch writes one PDF per image/document; lazy optional `[pdf]` dependency bundled in the AppImage), DOCX/ODT/EPUB via Pandoc (page-chunked input, `--file-scope`, `--resource-path`) and DocLang. WebP conversion uses CaesiumCLT after HTML assembly. Metadata (book/article/report/document, title, author, publisher, year, identifier, language, cover) is typed and filled only where empty; one selected file auto-fills title from its stem.
- Frontend Qt (`skanllm-qt` repository) adds `FirstRunDialog` hardware detection/recommendations, QSettings profile, Zenity/QFileDialog pickers, one-click full workflow, pause/resume/progress and stage notifications on top of `skanllm_core`; see that repository's README and `docs/UX.md`. Frontend NativeShell (`skanLLM-nsh` repository) is a full Qt-layout port in NSH TSX with the same dialogs, tabs, workflow stages, metadata/fixes/model management, session/workflow recovery, settings persistence and pl/en i18n; it drives this backend through `skanllm run/info/files/metadata/session/workflow` and supports `nsh run --target gpui` plus the Linux GTK package (`nsh package --target linux`).
- The interface is localized from JSON catalogs in `packages/skanllm-core/src/skanllm_core/locales/` (System/Polish/English; adding a language is one catalog). `skanllm-redactor` builds editor prompts; `skanllm-scripts` provides `validate`, `export`, `toc`, `stats`.

## Repository governance

- `main` is protected by the `Protect main` ruleset: no force pushes or branch deletion; PRs must pass the `build` status check (the AppImage workflow runs on every PR, checks out `damszewdev/skanllm-qt`, installs Arch build dependencies, builds/verifies the AppImage and runs backend + Qt unit tests).
- Release tags `v*` must match this repository's `pyproject.toml` and the matching `v*` tag/`pyproject.toml` in `damszewdev/skanllm-qt`; pushing a tag builds, signs and uploads the AppImage plus `.asc` signature and checksum to GitHub Releases of this repository.

## Commands

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[pdf]'
.venv/bin/skanllm doctor
.venv/bin/skanllm serve --detach
.venv/bin/skanllm ocr INPUT -o output --format pdf
.venv/bin/skanllm ocr INPUT --events --manage-server
.venv/bin/skanllm ocr INPUT --engine paddle --no-edit --no-fix
.venv/bin/skanllm ocr INPUT --engine chrome-lens --no-export
.venv/bin/skanllm ready output/ksiazka.html -o out --format docx
.venv/bin/skanllm edit output/ksiazka.dclg --editor nanbeige-4.3-3b
.venv/bin/skanllm export output/ksiazka.dclg --format epub
.venv/bin/skanllm models list
.venv/bin/skanllm models install pleias
.venv/bin/skanllm models install myna
.venv/bin/skanllm doclang output/ksiazka.dclg --format epub
.venv/bin/python -m unittest discover -s tests -v

# frontend repositories
.venv/bin/pip install -e ../skanllm-qt && .venv/bin/skanllm-qt
(cd ../skanllm-qt && QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -q)
(cd ../skanLLM-nsh && nsh check && nsh test)
SKANLLM_BACKEND="$PWD" sh ../skanllm-qt/scripts/build_appimage.sh
```

## Environment and gotchas

- Current host: Python 3.15.2, Ramalama 0.26.0, Podman 6.2.0, AMD Radeon RX 9050/9060 XT with Vulkan. Use `.venv`, not system Python. Python target is 3.11+; supported AppImage pipeline target is x86_64.
- OCR API defaults to `http://127.0.0.1:8080/v1`. `ramalama serve` has no native `--parallel`; pass it through `--runtime-args`. Configure Surya environment variables before importing Surya; suppress progress with `DISABLE_TQDM=true`.
- Existing OCR outputs are skipped unless `--overwrite`; directory aggregates are still refreshed. Surya server restarts are retried; persistent empty answers stop instead of saving blank pages.
- AppImage uses an Arch container and PkgForge `quick-sharun` (no host Qt/GTK development packages needed). The backend (this repository) and Qt package (`skanllm-qt`) are installed into the AppImage Python target; the Qt package supplies PySide6 Essentials and the `skanllm-qt` command; `pdf` adds `ocrgraft==0.1.0` (needs Python ≤3.14 for the `onnxruntime` wheel, Arch Python 3.14 in the image). Wheel-provided Qt libs/plugins deploy with `DEPLOY_QT=1`, WebEngine disabled. Pandoc, CaesiumCLT and ONNX Runtime are bundled; the pure-Python Myna runtime wheel and its model bundle are downloaded on demand.
- AppImage `anylinux` preload applies `LANG`/`LC_ALL` before Python starts; ONNX Runtime returns constant outputs in decimal-comma locales (`pl_PL.UTF-8`), leaving Pleias OCR empty. `skanllm_core.onnx_runtime` resets only `LC_NUMERIC` to `C` before loading/running models; keep that guard when changing the runtime.

## Rejected approaches

- Raw OpenAI requests without the Surya parser: special-token, layout and table decoding are easy to get wrong.
- Direct GGUF downloads: `mmproj` discovery is lost.
- LM Studio prototype scripts: superseded, not supported.
- System `.venv` wrapper or PyInstaller for the AppImage: not self-contained / conflicting Qt/ICU/GTK runtimes; use Arch Python + Sharun (`DEPLOY_PYTHON=1`).

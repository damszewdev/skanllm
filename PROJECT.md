# PROJECT.md

## Purpose

- Local OCR for PDFs and image folders with Surya 2.5 Q8_0 served by Ramalama; output is Markdown.
- CLI, local browser UI and PySide6 desktop app share the same OCR path. The UI is a one-screen utility, not a marketing site.
- Desktop “Full workflow” runs OCR/import → fixes/AI editing → export as one worker. It writes `.skanllm-workflow/manifest.json` plus per-document DocLang checkpoints after OCR and after editing, pauses between stages/pages, resumes from the checkpoint or the OCR session, and keeps the separate stage buttons for manual control. Both progress bars show page and document progress.

## Architecture decisions

- Use `surya-ocr` `RecognitionPredictor` and its parser instead of raw chat completions. Surya special tokens, reading order and merged tables require the official decoder.
- Keep the Ramalama model reference at repository level: `hf://datalab-to/surya-ocr-2.5-gguf:Q8_0`. Ramalama discovers and mounts `surya-2.5-mmproj.gguf`; direct GGUF file or URL transport loses projector discovery.
- llama.cpp needs `--jinja` and `--special`. `--image-min-tokens 1024` materially improves OCR on the narrow test scans. Defaults are context `98304` and parallelism `4`.
- Folder output contract: individual Markdown files plus `index.md` and a combined document named after the input folder. A directory with one document still produces both aggregates. Aggregate names are reserved against source-name collisions.
- The browser UI is dependency-free static HTML/CSS/JS served by Python on localhost. No framework, CDN or external assets; the paper-and-ink direction keeps the tool offline and document-focused. The default mode combines uploads; batch mode keeps source-based filenames, streams per-file and queue progress as NDJSON, and packages browser downloads as ZIP.
- OCR engines are Surya 2.5, local LightOnOCR 3 through Ramalama's OpenAI-compatible vision API, optional cloud Chrome Lens, optional OCRia-nano, and local PaddleOCR (PP-DocLayoutV4 + PP-OCRv6 det + PP-OCRv6 rec through ONNX Runtime). Surya recognizes page chunks; the other engines recognize page-by-page (PaddleOCR in 1–2 page chunks with session checkpoints). All report processed pages, average pages/second and ETA. Surya, PaddleOCR and Chrome Lens keep layout geometry; LightOnOCR without grounding uses text/reflow exports. Chrome Lens uses `detailed` output: one request per page, paragraphs with pixel boxes. LightOnOCR starts with `draft-mtp` speculation by default; `--no-mtp` disables it.
- Grounding is enabled by default. Surya embeds crops of `Picture`/`Figure`/`Diagram` blocks. LightOnOCR sends the `grounding` prompt, parses `![label](x1,y1,x2,y2)` markers, and embeds image blocks with their generated descriptions plus their captions. Image blocks smaller than 1% of the page are dropped as icons and interface furniture. Image widths are emitted as a percentage of the source page, so DOCX, ODT and EPUB scale them to the text column instead of inserting native pixels. Disabling grounding skips Surya images and falls back to plain LightOnOCR transcription. Chrome Lens has no grounding mode; its detailed blocks keep text geometry instead. PaddleOCR crops layout `image`/`chart` regions locally; tables are transcribed as text, without grid reconstruction.
- The top-bar status shows the active engine and enabled flags (grounding, MTP for LightOnOCR, fix flow, selected AI editor, cloud for Chrome Lens), with the full model id and settings in its tooltip. The model is loaded on demand and unloaded after the run.
- A second workflow imports an HTML file produced by an earlier OCR run. The parser rebuilds OCR pages and blocks from `data-page`, `data-label` and `data-bbox`, restores embedded images and metadata, then runs the same Fix flow/editor and export path without OCR. Imported `Text` blocks keep only genuine list groups; dialogue that an older run emitted as `<ul><li>` is restored to paragraphs before Markdown/HTML/DOCX/ODT/EPUB export. Both desktop and browser expose this as “Load OCR (DocLang/HTML)”; `.dclg` is preferred and legacy HTML remains supported. The output-name field follows the first uploaded document until the user edits it.
- Fix flow runs after all OCR calls. Scripts remove repeated page headers/footers/page numbers, join broken lines without splitting after abbreviations such as `ang.`, rebuild nested lists from explicit bullet families and indentation, merge tables continued across pages with a repeated header and optional `cd. tabeli` cue, apply spatial XY-cut ordering on clear multi-column pages, normalize heading levels, remove scanned TOC blocks and generate a replacement TOC. Part headings (`Księga pierwsza …`) and Roman-numeral chapters are unified into a two-level TOC, false headings are demoted, duplicate headings are rendered as plain text, and Pandoc `--toc-depth` follows the unified maximum level. Page `<section>` wrappers are removed from Pandoc input so parts and chapters nest correctly in EPUB navigation. HTML/Markdown get linked TOCs; DOCX/EPUB use Pandoc `--toc`; ODT gets a static nested linked list so it renders immediately without manually updating an index. A scanned OCR TOC is replaced in place by a generated TOC placeholder; when no TOC exists, the generated TOC is inserted before the first part/chapter.
- The optional AI editor validates ambiguous ordering, text-continuation, image-split, dialogue and list-level decisions. Imported HTML skips order validation because its article order and `data-bbox` already come from the original OCR run. Image-break repair is conservative: a heading-like or new uppercase sentence after an image stays in place; only lowercase continuations and unfinished sentences are joined. The default is LFM3 1.7B Q4_K_M because it supports Polish, needs about 1 GB and is faster; Qwen3.5 9B Q4_K_M is an optional higher-quality model using about 6.6 GB. The editor returns level arrays or action names, never replacement text; malformed output keeps the deterministic result, and trailing text after the first JSON object is ignored instead of discarding the whole answer. Deterministic scripts remove dialogue dashes from bullet lists, reject dialogue and body text as TOC headings, deduplicate repeated headings, and join only lowercase or unfinished text after an image. For uncertain single-column pages the editor also validates block order. Long books are edited in page chunks of `SKANLLM_LLM_MAX_PAGES` (300) with one page of lookahead for merges, and heading/list/merge/image-break requests are batched, so a 1600-page scan is still edited instead of skipped; `0` disables LLM fixes and leaves only the scripts. Image-break ids are range-checked and indented markdown lists never reach the model. Table merging is deterministic. Ternary Bonsai 2 9B is not a default option until Ramalama and llama.cpp handle its required packing reliably. The backend stops the OCR container, starts the selected editor, then unloads it.
- The settings profile stores one engine with its fixed model, server URL, DPI, Surya parallelism, Pandoc chunk size, grounding, Fix flow, editor activity and editor model. A shared "Restore defaults" control resets parallelism, DPI and the Pandoc chunk size. WebP is automatic. Browser mode uses localStorage; desktop mode uses QSettings. Both UIs load the Ramalama model before OCR and unload it afterwards. Chrome Lens always shows a cloud-upload warning. Desktop uses the host Qt style and theme; the browser follows `prefers-color-scheme`. Neither UI has a manual theme toggle or manual server controls.
- Pandoc input HTML is split by page into configurable chunks. The first chunk keeps the document preamble, title, metadata and TOC navigation so large books do not lose their title or ODT table of contents. Before conversion, data-URI images are externalized into a temporary media directory and layout-only attributes are stripped from the working copy; the original embedded HTML is preserved. Pandoc uses `--file-scope` and `--resource-path`, avoiding the large base64-attribute allocations that previously caused OOM on long scanned books.
- WebP conversion runs automatically after HTML assembly: embedded PNG data URIs are extracted in one batch, converted with CaesiumCLT, and substituted back as WebP. AppImage bundles `caesiumclt`; source installs need it in PATH. WebP is emitted for HTML, DOCX, ODT and EPUB, with a compatibility warning for older Word/LibreOffice versions.
- LightOnOCR, Chrome Lens and PaddleOCR load PDF pages in bounded chunks (at most four pages per batch, PaddleOCR two) instead of materializing every page at 400 DPI. This prevents large PDFs from exhausting memory before OCR starts. PaddleOCR writes a session checkpoint after every chunk, so a pause or crash can resume inside the document.
- Desktop mode uses PySide6 Essentials (`QtCore`, `QtGui`, `QtWidgets`) and is launched by `python3 -m skanllm_app desktop`. It uses the shared `skanllm_core` backend; there is no browser UI. Native Qt controls inherit the host style. The backend retains processed `ExportDocument` objects so the desktop can re-export the same OCR result in another format without another OCR run.
- Ramalama starts the local model before OCR and unloads it in a `finally` path after success or failure. Ramalama, Podman and model weights remain host dependencies. The CLI exposes the same stages as the desktop: `ocr`, `ready`, `edit`, `export`, `models`, `recover`, `shrink`, `doclang`, `doctor`, `serve`, `stop` and `desktop`. OCR supports every engine, metadata, fix toggles, editor model/thinking, batch mode, resume and `--no-export`; `models install ocria` requires `--accept-license`.
- Desktop file, folder and OCR HTML buttons use Zenity for native XDG/GTK choosers, with `QFileDialog` as fallback. Browser mode keeps the HTML inputs and localhost-only download endpoint as fallback.
- The interface is localized from shared JSON catalogs in `packages/skanllm-core/src/skanllm_core/locales/`. The default language follows the OS locale; users can choose System, Polish or English in settings. Adding a language requires one JSON catalog with the same keys, discovered automatically by the desktop app.
- Document metadata is typed as a book, article, report or generic document and includes title, author, publisher, year, identifier and language. A single selected file auto-fills the title from its stem. HTML is emitted as a self-contained editable document. Markdown receives YAML frontmatter; HTML receives meta tags and a visible metadata line; Pandoc receives matching `--metadata` values for DOCX, ODT and EPUB.
- Document export keeps Surya page images and block polygons. Picture/Figure/Diagram blocks are cropped and embedded into layout HTML; Pandoc converts the same content to DOCX, ODT and EPUB. EPUB uses the first page image as its cover for every OCR engine, including markdown-only LightOnOCR and Chrome Lens runs. Editable formats reflow the document instead of preserving absolute page geometry.
- The desktop save-location picker returns a host path to the Python backend.
- AppImage uses PkgForge `quick-sharun` on Arch Linux. A POSIX launcher runs system Python with `DEPLOY_PYTHON=1`; the `desktop` extra supplies PySide6 Essentials, and wheel-provided Qt libraries and plugins are deployed with `DEPLOY_QT=1` and WebEngine disabled. Pandoc and CaesiumCLT are bundled. Ramalama, Podman and model weights remain host dependencies. The supported pipeline target is x86_64.

## Repository governance

- `main` is protected by the repository ruleset `Protect main`: force pushes and branch deletion are blocked, and pull requests must pass the `build` status check before merging. The classic branch protection entry mirrors the same rules so GitHub shows the branch as protected.
- The AppImage workflow runs on every pull request, so the required `build` check always exists; it installs the Arch build dependencies, builds and verifies the AppImage, and runs the unit tests.

## DocLang artifact and editor rules

- User-facing output is split into `clean OCR/` (raw OCR from the selected engine, before fixes/editing), `redaction/` (edited HTML plus an optional self-contained `.dclg` DocLang source) and `export/` (the chosen final Markdown/HTML/DOCX/ODT/EPUB). The “Export DocLang” switch controls whether the extra `.dclg` is written; edited HTML in `redaction/` is always written. Hidden sessions, archives and `.skanllm-workflow` checkpoints stay at the output root.
- Images are embedded in the XML as `data:` URIs, so scan crops never disappear between OCR, editing and re-export. The document is validated with the full DocLang XSD + Schematron rules before an export is accepted.
- The editor treats DocLang headings as the only table-of-contents candidates. Page headers/footers are furniture, never TOC entries. Pages are counted from `<page_break/>`. Heading levels stay contiguous, duplicate/running headings collapse, and a bare number heading is merged with the short title that follows it.
- TOC conventions are inferred per document, never hard-coded: part style (`Część I.` / `Księga pierwsza`), chapter numbering (Arabic or Roman), subsection depth, and titles from running headers. `pdf_toc` from an embedded PDF outline is an optional authoritative override; the OCR-derived profile remains the fallback.
- Dialogue `<list>` blocks become `<text>` paragraphs prefixed with `– `; genuine noun lists stay lists. Normalisation never drops images or tables and must keep the document valid.

## Commands

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/skanllm doctor
.venv/bin/skanllm serve --detach
scripts/start_ramalama.sh
.venv/bin/skanllm ocr INPUT -o output
.venv/bin/skanllm ocr INPUT --engine paddle --no-edit --no-fix
.venv/bin/skanllm ocr INPUT --engine chrome-lens --no-export
.venv/bin/skanllm ocr INPUT --format html
.venv/bin/skanllm ocr INPUT --format docx
.venv/bin/skanllm ocr INPUT --format doclang
.venv/bin/skanllm ready output/ksiazka.html -o out --format docx
.venv/bin/skanllm edit output/ksiazka.dclg --editor nanbeige-4.3-3b
.venv/bin/skanllm export output/ksiazka.dclg --format epub
.venv/bin/skanllm models list
.venv/bin/skanllm models install paddle
.venv/bin/skanllm doclang output/ksiazka.dclg --format epub
.venv/bin/python -m pip install -e '.[desktop]'
.venv/bin/python -m skanllm_app desktop
.venv/bin/python -m unittest discover -s tests -v
scripts/build_appimage.sh
```

## Environment and gotchas

- Current host: Python 3.15.2, Ramalama 0.26.0, Podman 6.2.0, AMD Radeon RX 9050/9060 XT with Vulkan. Use `.venv`, not system Python.
- OCR API defaults to `http://127.0.0.1:8080/v1`. Web UI defaults to `127.0.0.1:8766` because AnkiConnect occupies `8765` on this host.
- `ramalama serve` has no native `--parallel`; pass it through `--runtime-args`.
- Configure Surya environment variables before importing Surya. The external server model alias is `datalab-to/surya-ocr-2.5-gguf`.
- Suppress Surya progress with `DISABLE_TQDM=true`, not `SURYA_DISABLE_TQDM`.
- Existing OCR outputs are skipped unless `--overwrite`; directory aggregates are still refreshed.
- `skanllm web` needs the Ramalama OCR server separately. Uploads are temporary, limited to 200 MB and processed one request at a time.
- AppImage builds use an Arch container and PkgForge `quick-sharun`, so the host does not need Qt/GTK development packages. The `desktop` extra supplies PySide6 Essentials; wheel-provided Qt libraries and plugins are deployed without a Tauri binary or sidecar.

## Rejected approaches

- Raw OpenAI requests without the Surya parser: rejected because special-token, layout and table decoding is easy to get wrong.
- Direct GGUF downloads: rejected because `mmproj` discovery is lost.
- LM Studio prototype scripts: superseded and not part of the supported path.
- Landing-page gate as the UI acceptance test: not suitable for this utility; use real browser flow tests for picker, OCR, result, copy, download, error, keyboard and mobile states.
- AppImage wrapper around a system `.venv`: rejected because it would not be self-contained; the Python OCR backend is installed under `/usr` and deployed by Sharun instead.
- PyInstaller for the AppImage backend: rejected per PkgForge guidance because it bundles conflicting Qt, ICU and GTK runtimes; use Arch Python with `DEPLOY_PYTHON=1`.

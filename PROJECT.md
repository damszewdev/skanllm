# PROJECT.md

## Purpose

- Local OCR for PDFs and image folders with Surya 2.5 Q8_0 served by Ramalama; output is Markdown.
- CLI, local browser UI and Tauri desktop app share the same OCR path. The UI is a one-screen utility, not a marketing site.

## Architecture decisions

- Use `surya-ocr` `RecognitionPredictor` and its parser instead of raw chat completions. Surya special tokens, reading order and merged tables require the official decoder.
- Keep the Ramalama model reference at repository level: `hf://datalab-to/surya-ocr-2.5-gguf:Q8_0`. Ramalama discovers and mounts `surya-2.5-mmproj.gguf`; direct GGUF file or URL transport loses projector discovery.
- llama.cpp needs `--jinja` and `--special`. `--image-min-tokens 1024` materially improves OCR on the narrow test scans. Defaults are context `98304` and parallelism `4`.
- Folder output contract: individual Markdown files plus `index.md` and combined `scany.md`. A directory with one document still produces both aggregates. Aggregate names are reserved against source-name collisions.
- The browser UI is dependency-free static HTML/CSS/JS served by Python on localhost. No framework, CDN or external assets; the paper-and-ink direction keeps the tool offline and document-focused. The default mode combines uploads; batch mode keeps source-based filenames, streams per-file and queue progress as NDJSON, and packages browser downloads as ZIP.
- OCR engines are Surya 2.5, local LightOnOCR 3 through Ramalama's OpenAI-compatible vision API, and optional cloud Chrome Lens. Surya recognizes page chunks; the other engines recognize page-by-page. All report processed pages, average pages/second and ETA. Surya keeps layout geometry; LightOnOCR and Chrome Lens use text/reflow exports. LightOnOCR starts with `draft-mtp` speculation by default; `--no-mtp` disables it.
- Grounding is enabled by default. Surya embeds crops of `Picture`/`Figure`/`Diagram` blocks. LightOnOCR sends the `grounding` prompt, parses `![label](x1,y1,x2,y2)` markers, and embeds image blocks with their generated descriptions plus their captions. Image blocks smaller than 1% of the page are dropped as icons and interface furniture. Image widths are emitted as a percentage of the source page, so DOCX, ODT and EPUB scale them to the text column instead of inserting native pixels. Disabling grounding skips Surya images and falls back to plain LightOnOCR transcription. Chrome Lens has no grounding mode.
- The top-bar status shows the active model and enabled flags (grounding, MTP for LightOnOCR, fix flow, Gemma 4, WebP, cloud for Chrome Lens), with the full model id and settings in its tooltip.
- Fix flow runs after all OCR calls. Scripts remove repeated page headers/footers/page numbers, join broken lines, apply spatial XY-cut ordering on clear multi-column pages, normalize heading levels, remove scanned TOC blocks and generate a replacement TOC. HTML/Markdown get linked TOCs; DOCX/ODT/EPUB use Pandoc `--toc` after the static HTML TOC is removed from the temporary input.
- Optional Gemma 4 validation uses `hf://unsloth/gemma-4-26B-A4B-it-GGUF` only for ambiguous ordering and text-continuation decisions. The web backend stops the OCR container, starts Gemma with a 16K context, then stops it and restores the previous OCR server when it was running.
- The top-bar settings profile stores engine, model, server URL, DPI, Surya parallelism, Pandoc chunk size, grounding, Fix flow, optional Gemma 4 validation and WebP in localStorage. Browser and Tauri can start/stop the Ramalama container. Chrome Lens always shows a cloud-upload warning. The UI ships light and dark themes.
- Pandoc input HTML is split by page into configurable chunks. Before conversion, data-URI images are externalized into a temporary media directory and layout-only attributes are stripped from the working copy; the original embedded HTML is preserved. Pandoc uses `--file-scope` and `--resource-path`, avoiding the large base64-attribute allocations that previously caused OOM on long scanned books.
- The WebP toggle runs after HTML assembly: embedded PNG data URIs are extracted in one batch, converted with CaesiumCLT, and substituted back as WebP. AppImage bundles `caesiumclt`; source installs need it in PATH. WebP is emitted for HTML, DOCX, ODT and EPUB, with a compatibility warning for older Word/LibreOffice versions.
- LightOnOCR and Chrome Lens load PDF pages in bounded chunks (at most four pages per batch) instead of materializing every page at 400 DPI. This prevents large PDFs from exhausting memory before OCR starts.
- Tauri embeds that UI and starts a Python sidecar on an ephemeral port. The `SKANLLM_PORT=<port>` stdout line is the startup handshake; the shell plugin process group, `ctrlc` handler and Linux parent-death signal prevent orphaned backends.
- When the OCR server is unavailable, the desktop UI can run `python3 -m skanllm serve --detach` through a Tauri command. Ramalama, Podman and model weights remain host dependencies; browser mode only reports server status.
- Desktop file and folder buttons use the Tauri dialog and filesystem plugins. Linux uses XDG Desktop Portal for KDE/GNOME choosers with bundled Zenity as fallback. The native chooser grants session-scoped read access to selected paths; browser mode keeps the HTML inputs as fallback.
- Document export keeps Surya page images and block polygons. Picture/Figure/Diagram blocks are cropped and embedded into layout HTML; Pandoc converts the same content to DOCX, ODT and EPUB. Editable formats reflow the document instead of preserving absolute page geometry.
- The desktop save-location picker returns a host path to the Python backend. Browser mode downloads through a localhost-only temporary download endpoint.
- Because the UI is served from a remote localhost origin, custom Tauri commands must be listed in `AppManifest::commands` and granted through an app permission in the window capability.
- AppImage uses PkgForge `quick-sharun` on Arch Linux. The sidecar is a POSIX launcher for system Python, deployed with `DEPLOY_PYTHON=1`; Python packages and native extension libraries are installed under `/usr` before deployment. Ramalama, Podman and model weights remain host dependencies. The supported pipeline target is x86_64.

## Commands

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/skanllm doctor
.venv/bin/skanllm serve --detach
scripts/start_ramalama.sh
.venv/bin/skanllm ocr INPUT -o output
.venv/bin/skanllm ocr INPUT --format html
.venv/bin/skanllm ocr INPUT --format docx
.venv/bin/skanllm web
.venv/bin/python -m unittest discover -s tests -v
scripts/build_sidecar.sh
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
- The host lacks WebKitGTK development packages, so AppImage builds use an Arch container and PkgForge `quick-sharun`. Tauri `externalBin` belongs under `bundle`, not `build`; the Tauri binary is built with `--no-bundle` before Sharun deployment.

## Rejected approaches

- Raw OpenAI requests without the Surya parser: rejected because special-token, layout and table decoding is easy to get wrong.
- Direct GGUF downloads: rejected because `mmproj` discovery is lost.
- LM Studio prototype scripts: superseded and not part of the supported path.
- Landing-page gate as the UI acceptance test: not suitable for this utility; use real browser flow tests for picker, OCR, result, copy, download, error, keyboard and mobile states.
- AppImage wrapper around a system `.venv`: rejected because it would not be self-contained; the Python OCR backend is installed under `/usr` and deployed by Sharun instead.
- PyInstaller for the AppImage backend: rejected per PkgForge guidance because it bundles conflicting Qt, ICU and GTK runtimes; use Arch Python with `DEPLOY_PYTHON=1`.

# skanLLM NativeShell

NativeShell (NSH) desktop frontend for the `skanllm` backend CLI. It keeps the
menu display name **skanLLM** and calls the minimal backend package instead of
embedding OCR logic.

```bash
# from the repository root, with the backend on PATH
pip install -e .
pip install -e packages/skanllm-qt  # optional Qt frontend
cd packages/skanllm-nativeshell
nsh check
nsh test
nsh run
nsh package --target linux --out ../../dist/nativeshell
```

The packaged executable is `skanLLM` and the generated desktop entry uses the
display name `skanLLM`; the backend CLI command is `skanllm` and the Qt command
is `skanllm-qt`. The repository wrapper `skanllm-nativeshell` runs the packaged
`skanLLM` when present or falls back to `nsh run` in development. File pickers
use `zenity` on Linux; the input and output paths can always be typed manually.

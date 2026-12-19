# skanllm-qt

Qt desktop frontend for skanLLM. The OCR engine, pipeline, editing and export
live in the minimal `skanllm` backend package; this package only adds the
PySide6 window and the `skanllm-qt` command.

```bash
pip install -e .
pip install -e packages/skanllm-qt
skanllm-qt
```

The program menu entry keeps the display name **skanLLM**.

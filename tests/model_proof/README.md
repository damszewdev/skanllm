# Model proof-of-work samples

One fixture per supported input suffix (`.pdf`, `.djvu`, `.djv`, `.png`, `.jpg`,
`.jpeg`, `.gif`, `.webp`, `.tif`, `.tiff`, `.bmp`). Every file contains the same
large black text on white, stored in [`expected.txt`](expected.txt):

```text
SKANLLM OCR PROOF 2026
```

`tests/test_model_proof.py` runs every registered OCR engine over all fixtures
through the shared OCR stage and checks that the output contains this text. This
is a functional smoke test (proof of work), not an accuracy benchmark.

- Engines whose model/runtime is not installed are skipped; the test runs
  automatically once a model is installed (`skanllm models install …`).
- Surya/LightOnOCR run when their Ramalama server is running with the model.
- Chrome Lens sends images to Google, so it runs only with
  `SKANLLM_PROOF_CLOUD=1` and an installed `chrome-lens-py`.

Regenerate fixtures after changing `expected.txt` or adding a format:

```bash
.venv/bin/python tests/model_proof/generate_samples.py
```

"""Punkt wejścia bundla PyInstallera (Windows).

Nie importuje pakietu po nazwie na sztywno: działa zarówno dla starego
layoutu (`src/skanllm`), jak i dla nowego (`packages/skanllm-app`,
moduł `skanllm_app`). Dzięki temu spec przetrwa refaktor katalogów.

Uruchamiany bez argumentów zachowuje się jak `python -m skanllm`:
`skanllm.exe desktop` startuje GUI, `skanllm.exe --version` wypisuje wersję.
"""

from __future__ import annotations

import importlib
import importlib.util
import sys

CANDIDATES = ("skanllm_app.cli", "skanllm.cli")


def _entry_module() -> str:
    for name in CANDIDATES:
        package = name.rpartition(".")[0]
        try:
            spec = importlib.util.find_spec(package)
        except (ImportError, ValueError):
            spec = None
        if spec is not None:
            return name
    raise SystemExit(
        "Bundel nie zawiera pakietu skanllm_app ani skanllm. "
        "Sprawdź pathex i hiddenimports w packaging/windows/skanllm.spec."
    )


if __name__ == "__main__":
    sys.exit(importlib.import_module(_entry_module()).main())

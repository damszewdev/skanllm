# Build Windows (onedir + zip)

Artefakt: `skanllm-<wersja>-windows-x86_64.zip` zawierający folder `skanLLM/`:

```
skanLLM/
├── skanLLM.exe        # GUI (podsystem Windows, bez okna konsoli)
├── skanllm.exe        # CLI (konsola; te same libki, obsługuje desktop/ocr/serve/doctor)
└── _internal/         # Python, Qt (PySide6), surya-ocr, pandoc.exe, caesiumclt.exe
    └── licenses/      # licencje pandoca (GPL) i caesiumclt (MIT)
```

PyInstaller 6 trzyma wszystko poza exe-ami w `_internal/`; runtime hook
(`rthook_bin_path.py`) dokłada `_internal` do `PATH`, żeby `shutil.which()`
widział `pandoc.exe` i `caesiumclt.exe`.

Nie ma tu modelu OCR ani runtime'u Ramalama — patrz „Zakres i ograniczenia”.

## Co robi build

1. instaluje projekt w trybie editable (`pip install -e …[desktop]`) i PyInstallera,
2. pobiera przypięte binarki: pandoc 3.14 i caesiumclt 1.5.0 (SHA256 w `fetch_tools.py`),
3. generuje `.ico` z `desktop/icons` (opcjonalnie, bez ikony build też przejdzie),
4. buduje onedir ze speca `skanllm.spec`,
5. weryfikuje rozmiary, uruchamia `pandoc --version`, `caesiumclt --version`,
   `skanllm --version`, `skanllm doctor` i sprawdza, że runtime hook dokłada
   katalog bundla do `PATH`,
6. robi smoke test GUI (`skanLLM.exe desktop`, 20 s na `QT_QPA_PLATFORM=offscreen`),
7. pakuje zip i liczy SHA256.

## Build lokalny (Windows 10/11 x64, PowerShell)

```powershell
git clone <repo> skanLLM
cd skanLLM

py -3.12 -m venv .venv-win
.\.venv-win\Scripts\Activate.ps1
python -m pip install --upgrade pip

# stary layout (jeden pyproject w root):
python -m pip install -e ".[desktop]"
# po refaktorze katalogów:
# python -m pip install -e packages/skanllm-core -e "packages/skanllm-app[desktop]"

python -m pip install "pyinstaller==6.22.3"

# zależności binarne + ikona
python packaging\windows\fetch_tools.py build-tools
python packaging\windows\make_ico.py desktop\icons\icon-512.png packaging\windows\skanllm.ico

# build
python -m PyInstaller --noconfirm --clean --distpath dist --workpath build packaging\windows\skanllm.spec

# szybka weryfikacja
dist\skanLLM\skanllm.exe --version
dist\skanLLM\skanllm.exe doctor
dist\skanLLM\skanLLM.exe desktop
```

Zip lokalnie (CI robi to przez `shutil.make_archive`):

```powershell
Compress-Archive -Path dist\skanLLM -DestinationPath "dist\skanllm-$((python packaging\windows\version.py))-windows-x86_64.zip"
Get-FileHash "dist\skanllm-*-windows-x86_64.zip" -Algorithm SHA256
```

Testy jednostkowe przed pakowaniem (CI przeszukuje wszystkie katalogi `tests`,
żeby przetrwać refaktor katalogów):

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
python -m unittest discover -s tests -q
# po refaktorze: python -m unittest discover -s packages\<pkg>\tests -q
```

Zmienne przydatne przy debugowaniu:

| zmienna | znaczenie |
| --- | --- |
| `SKANLLM_BIN_DIR` | inny katalog z `pandoc.exe`/`caesiumclt.exe` (domyślnie `build-tools/`) |
| `SKANLLM_VERSION` | nadpisuje wersję w nazwach artefaktów i w specu |
| `QT_QPA_PLATFORM=offscreen` | GUI bez ekranu (CI) |

## Workflow

`.github/workflows/release-windows.yml`:

- `pull_request` (tylko zmiany w `packaging/windows/**` i tym workflow): pełny build bez release'u,
- `workflow_dispatch`: build bez release'u,
- tag `v*`: build + weryfikacja tagu vs wersja projektu + upload zip/SHA256 do release'u
  (obok AppImage z `appimage.yml`).

## Zakres i ograniczenia

- **Podpis Authenticode jest opcjonalny.** Workflow podpisuje `skanllm.exe`
  i `skanLLM.exe` przez `signtool`, jeśli w repozytorium są sekrety:

  | sekret | zawartość |
  | --- | --- |
  | `WINDOWS_CERTIFICATE` | certyfikat `.pfx` (OV/EV Authenticode) w base64 |
  | `WINDOWS_CERTIFICATE_PASSWORD` | hasło do `.pfx` |

  Bez nich build jest niepodpisany i SmartScreen pokaże „Windows protected
  your PC”. Podpis nadaje się po zbudowaniu onedir, przed weryfikacją bundla.
- **Model OCR nie jest bundlowany.** `surya-ocr` to tylko klient OpenAI-compatible;
  serwer (Surya 2.5 GGUF przez Ramalama) trzeba uruchomić osobno, np. w WSL2,
  na Linuksie/macu w sieci LAN, albo wskazać URL:
  `skanllm.exe ocr plik.pdf --url http://host:8080/v1`.
- **`skanllm serve` na Windows prawdopodobnie nie zadziała**: wymaga `ramalama`
  oraz `podman`/`docker` (podman machine/WSL2). `doctor` to raportuje.
- **Zależności natywne**: PySide6, pypdfium2, lxml, saxonche mają wheels dla
  `win_amd64`, więc kompilator nie jest potrzebny. Build jest x86_64 tylko.
- **Rozmiar**: `pandoc.exe` to ~241 MB, PySide6 + Python ~200–300 MB, więc
  onedir to szacunkowo 450–600 MB, a zip ~200–260 MB. Wartości są szacunkiem
  złożonym z rozmiarów pobranych plików i wheeli — **nie zmierzone na Windows**.
- **Brak auto-aktualizacji i instalatora** (tylko zip/onedir). MSI/MSIX nie są
  częścią planu.
- **Uprawnienia**: aplikacja zapisuje wyniki tam, gdzie wskaże użytkownik;
  nie wymaga admina.

## Czego nie da się sprawdzić bez uruchomienia na Windows

Ten plan był pisany i walidowany na Linuksie. Przed pierwszym tagiem trzeba
ręcznie potwierdzić:

1. czy `pip install -e …[desktop]` znajduje wheels dla wszystkich zależności
   (lxml/saxonche/pypdfium2/PySide6) na wybranym Pythonie 3.12,
2. czy PyInstaller poprawnie zbiera pluginy Qt i czy GUI startuje z
   `QT_QPA_PLATFORM=offscreen` oraz normalnie (bez offscreen),
3. czy `shutil.which()` widzi `pandoc.exe`/`caesiumclt.exe` po runtime hooku —
   CI sprawdza to sztucznym `ramalama.exe`, ale realny eksport DOCX/EPUB/ODT
   (`skanllm doclang` na prawdziwym pliku `.dclg`) warto przetestować ręcznie,
4. czy antywirus/SmartScreen nie blokuje rozpakowanego `skanllm.exe`,
5. realny rozmiar onedir/zip (progi w CI: 250 MB–2 GB dla katalogu, >100 MB
   dla zipa — do dostrojenia po pierwszym buildzie).

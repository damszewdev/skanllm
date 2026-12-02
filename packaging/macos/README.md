# Build macOS (arm64: `.app` + zip)

Artefakt: `skanllm-<wersja>-macos-arm64.zip` zawierający `skanllm.app`:

```
skanllm.app/Contents/
├── Info.plist
├── MacOS/skanllm          # CLI + GUI (jedno exe; `desktop` startuje Qt)
├── Resources/bin/pandoc   # 3.14, dołączony
├── Resources/bin/caesiumclt  # 1.5.0, dołączony
├── Resources/licenses/    # COPYRIGHT/COPYING.md pandoca, LICENSE.md caesiumclt
└── Frameworks/            # Python, Qt (PySide6), surya-ocr i reszta zależności
```

Obsługiwany jest wyłącznie **arm64 (Apple Silicon)**. Intel/x86_64 nie jest
przygotowany (wymagałby osobnych pinów pandoca/caesium i drugiego przebiegu CI).

## Co robi build

1. sprawdza, czy runner to arm64,
2. instaluje projekt w trybie editable (`pip install -e …[desktop]`) i PyInstallera,
3. pobiera przypięte binarki: pandoc 3.14 (arm64) i caesiumclt 1.5.0
   (SHA256 w `fetch_tools.py`),
4. robi `skanllm.icns` z `desktop/icons` (`iconutil`),
5. buduje `.app` ze speca `skanllm.spec`,
6. weryfikuje rozmiary, uruchamia `pandoc --version`, `caesiumclt --version`,
   `skanllm --version`, `skanllm doctor` i sprawdza runtime hook `PATH`,
7. `codesign --verify` tylko informacyjnie (ad-hoc podpis PyInstallera),
8. smoke test GUI (20 s na `QT_QPA_PLATFORM=offscreen`),
9. pakuje przez `ditto` (zachowuje symlinki) i liczy SHA256.

## Build lokalny (macOS, Apple Silicon)

```bash
git clone <repo> skanLLM
cd skanLLM

python3.12 -m venv .venv-mac
source .venv-mac/bin/activate
python -m pip install --upgrade pip

# stary layout (jeden pyproject w root):
python -m pip install -e ".[desktop]"
# po refaktorze katalogów:
# python -m pip install -e packages/skanllm-core -e "packages/skanllm-app[desktop]"

python -m pip install "pyinstaller==6.22.3"

python packaging/macos/fetch_tools.py build-tools
sh packaging/macos/make_icns.sh

python -m PyInstaller --noconfirm --clean --distpath dist --workpath build packaging/macos/skanllm.spec

dist/skanllm.app/Contents/MacOS/skanllm --version
dist/skanllm.app/Contents/MacOS/skanllm doctor
open dist/skanllm.app          # albo: dist/skanllm.app/Contents/MacOS/skanllm desktop
```

Zip lokalnie (tak samo jak CI):

```bash
arch=$(uname -m)
ditto -c -k --sequesterRsrc --keepParent dist/skanllm.app "dist/skanllm-$(python packaging/macos/version.py)-macos-$arch.zip"
shasum -a 256 dist/skanllm-*-macos-*.zip
```

Testy jednostkowe przed pakowaniem (CI przeszukuje wszystkie katalogi `tests`,
żeby przetrwać refaktor katalogów):

```bash
QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -q
# po refaktorze: python -m unittest discover -s packages/<pkg>/tests -q
```

Zmienne przydatne przy debugowaniu:

| zmienna | znaczenie |
| --- | --- |
| `SKANLLM_BIN_DIR` | inny katalog z `bin/pandoc` i `bin/caesiumclt` (domyślnie `build-tools/`) |
| `SKANLLM_VERSION` | nadpisuje wersję w nazwie `.app` i artefaktów |
| `QT_QPA_PLATFORM=offscreen` | GUI bez ekranu (CI) |

## Workflow

`.github/workflows/release-macos.yml`:

- `pull_request` (tylko `packaging/macos/**` i ten workflow): pełny build bez release'u,
- `workflow_dispatch`: build bez release'u,
- tag `v*`: build + weryfikacja tagu vs wersja + upload zip/SHA256 do release'u
  (obok AppImage z `appimage.yml`).

## Zakres i ograniczenia

- **Podpis i notaryzacja są opcjonalne.** Workflow importuje certyfikat
  Developer ID z sekretów i podpisuje `.app`, a potem wysyła go do notaryzacji.
  Bez sekretów build zostaje niepodpisany (PyInstaller robi tylko podpis ad-hoc)
  i Gatekeeper pokaże ostrzeżenie. Wymagane sekrety repozytorium:

  | sekret | zawartość |
  | --- | --- |
  | `MACOS_CERTIFICATE` | certyfikat `.p12` (Developer ID Application) w base64 |
  | `MACOS_CERTIFICATE_PASSWORD` | hasło do `.p12` |
  | `MACOS_SIGNING_IDENTITY` | np. `Developer ID Application: Firma (TEAMID)` |
  | `APPLE_ID` | Apple ID konta deweloperskiego |
  | `APPLE_APP_PASSWORD` | hasło aplikacji (app-specific password) |
  | `APPLE_TEAM_ID` | Team ID z Apple Developer |

  Kolejność w workflow: `codesign` → weryfikacja → `notarytool submit --wait`
  → `stapler staple` → zip. Bez podpisu notaryzacja jest pomijana.
- **Model OCR nie jest bundlowany.** `surya-ocr` to klient OpenAI-compatible;
  serwer Surya 2.5 GGUF trzeba uruchomić osobno (`ramalama serve` + podman
  machine) i wskazać URL: `skanllm ocr plik.pdf --url http://127.0.0.1:8080/v1`.
  `skanllm serve` wymaga `ramalama` i `podman`/`docker` w PATH.
- **arm64 only** — patrz wyżej.
- **Minimalna wersja macOS** zależy od wheela PySide6/Qt, z którego zbudowano
  bundle — nie ustawiamy jej ręcznie. CI wypisuje `LC_BUILD_VERSION`
  z `otool` (informacyjnie); nie było to weryfikowane na realnym systemie.
- **Rozmiar**: `pandoc` (arm64) to ~197 MB, `caesiumclt` ~6 MB, Qt + Python
  ~200–300 MB, więc `.app` to szacunkowo 400–550 MB, zip ~180–250 MB.
  To szacunek z rozmiarów pobranych plików — **nie zmierzone na macOS**.
- **Brak podpisania zagnieżdżonych binarek przez PyInstallera** — pandoc
  i caesiumclt są kopiowane przez `datas` bez modyfikacji (zachowują podpis
  upstreamu). Przy notaryzacji trzeba by je podpisać własnym certyfikatem.
- **Jedno exe** obsługuje CLI i GUI; uruchomienie z Findera nie pokazuje
  konsoli, a argumenty wiersza poleceń są ignorowane przez GUI.
- **Brak uniwersalnego binarium (universal2)** i brak DMG/PKG — tylko zip.

## Czego nie da się sprawdzić bez uruchomienia na macOS

Plan był pisany i walidowany na Linuksie. Przed pierwszym tagiem trzeba
ręcznie potwierdzić:

1. czy `pip install -e …[desktop]` znajduje wheels arm64 (PySide6 6.8+,
   pypdfium2, lxml, saxonche) na Pythonie 3.12,
2. czy PyInstaller 6 umieszcza `datas` w `Contents/Resources` (na tym opiera
   się runtime hook dodający `Resources/bin` do PATH) — CI szuka plików
   rekurencyjnie, więc build padnie głośno, jeśli ścieżka się zmieni,
3. czy `codesign --verify --deep --strict` przechodzi (CI tylko raportuje),
4. czy `.app` startuje z Findera i czy Gatekeeper nie blokuje,
5. realny rozmiar `.app` i zipa (progi w CI: 250 MB–2 GB dla `.app`,
   >100 MB dla zipa — do dostrojenia po pierwszym buildzie),
6. czy `skanllm doclang` faktycznie konwertuje DOCX/EPUB przez dołączonego
   pandoca (CI weryfikuje tylko `pandoc --version`).

# CLI skanLLM

Linia poleceń udostępnia te same etapy co aplikacja desktopowa: OCR (albo wczytanie gotowego HTML/DocLang) → poprawki skryptów + opcjonalna redakcja AI → eksport do Markdown, HTML, DOCX, ODT, EPUB lub DocLang. Diagram działania i silniki opisuje [README](README.pl.md).

## Instalacja

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[pdf]'               # minimalny backend CLI (pdf opcjonalnie)
.venv/bin/skanllm --help
```

Frontendy desktopowe są w osobnych repozytoriach:

```bash
# frontend Qt (damszewdev/skanllm-qt)
.venv/bin/pip install -e '../skanllm-qt'
.venv/bin/skanllm-qt

# frontend NativeShell (damszewdev/skanLLM-nsh)
cd ../skanLLM-nsh && nsh check && nsh test && nsh run
```

W AppImage polecenia `skanllm` (backend CLI) i `skanllm-qt` (UI Qt) są dostępne wprost pod dowolną nazwą pliku lub symlinku; bez argumentów otwiera się UI Qt, argumenty trafiają do backendu:

```bash
./skanllm-0.5.14-x86_64.AppImage --help
./skanllm-0.5.14-x86_64.AppImage ocr dokument.pdf --engine paddle
./skanllm-0.5.14-x86_64.AppImage ocr dokument.pdf --format pdf --events
```

W AppImage `skanllm-qt` bez argumentów otwiera UI Qt, a z argumentami uruchamia CLI backendu. Frontend NativeShell jest w [`damszewdev/skanLLM-nsh`](https://github.com/damszewdev/skanLLM-nsh) (`nsh run`, `nsh test`, `sh scripts/package.sh`); jego nazwa w menu to nadal `skanLLM`.

## Typowe scenariusze

```bash
# jeden plik: Surya + poprawki + redaktor AI (LFM3 1.7B) + EPUB
skanllm serve --detach
skanllm ocr skan.pdf -o wynik --format epub --title "Tytuł" --author "Autor" --year 1936

# sam OCR/edycja, później edycja/eksport bez powtarzania OCR
skanllm ocr skan.pdf -o wynik --no-export
skanllm edit wynik/skan.dclg -o final --format docx

# silnik lokalny, bez redaktora AI albo bez poprawek
skanllm ocr skan.pdf --engine paddle --no-edit
skanllm ocr skan.pdf --engine paddle --no-fix --no-edit

# folder: osobne dokumenty + index.md + scalony dokument; --no-batch daje jeden dokument
skanllm ocr ./skany -o wynik --format html

# gotowy HTML/DocLang bez OCR
skanllm ready ksiazka.html -o out --format docx
skanllm edit ksiazka.dclg --editor nanbeige-4.3-3b --format epub
skanllm export ksiazka.dclg -o final --format html
```

## Polecenia

| Polecenie | Cel |
| --- | --- |
| `ocr INPUT` | OCR PDF, DjVu, obrazu lub folderu, potem poprawki/edycja/eksport. |
| `ready INPUT...` | Wczytaj `.html`/`.htm`/`.dclg` jako jeden dokument, popraw/edytuj/wyeksportuj. |
| `edit INPUT...` | To samo co `ready`; obsługuje `--no-edit`, `--no-fix`, `--no-export`. |
| `export INPUT...` | Konwersja gotowego HTML/DocLang bez OCR, poprawek i redaktora. |
| `serve` | Uruchom serwer Surya, LightOnOCR lub Chandra przez Ramalemę. |
| `stop` | Zatrzymaj kontener Ramalama używany przez skanLLM. |
| `models list/install/remove` | Pokaż, pobierz i usuń modele OCR/redaktora. |
| `doctor` | Sprawdź Ramalamę, Podman/Docker, serwer, silniki i ONNX Runtime. |
| `recover` | Pokaż lub odzyskaj checkpointy z `.skanllm-session/` / archiwum. |
| `shrink` | Zapisz stary `.dclg` z mniejszymi obrazami stron. |
| `doclang` | Konwertuj `.dclg` do HTML lub formatu Pandoc. |
| `run INPUT...` | Wielowejściowy workflow dla frontendów/agentów: `--stage full/ocr/edit/export`, `--ready`, `--events` NDJSON + końcowy JSON `result`, `--pause-file`, zachowany wynik do ponownego eksportu. |
| `info --json` | Wersja backendu, metadane silników/redaktora, języki, profil sprzętu i rekomendacja pierwszego startu. |
| `files collect PATH... --json` | Zbierz rekurencyjnie obsługiwane pliki, sortowanie naturalne, automatyczna nazwa. |
| `files stat PATH --json` | Sprawdź, czy ścieżka istnieje i czy jest plikiem/katalogiem. |
| `metadata inspect FILE --json` | Odczytaj metadane z gotowego HTML/DocLang. |
| `session inspect/archive/discard PATH --json` | Sprawdź, zarchiwizuj lub odrzuć sesję/archiwum OCR. |
| `workflow inspect/clear DIR --json` | Sprawdź lub wyczyść checkpoint pełnego przebiegu. |

Frontend Qt to osobne polecenie `skanllm-qt` w [`damszewdev/skanllm-qt`](https://github.com/damszewdev/skanllm-qt); frontend NativeShell to [`damszewdev/skanLLM-nsh`](https://github.com/damszewdev/skanLLM-nsh) (pełny port layoutu Qt dla GPUI i Linux GTK).

## API frontendów/agentów (`skanllm run`)

`skanllm run` przyjmuje jedno lub wiele wejść (pliki/foldery albo `--ready` z plikami HTML/DocLang) i jest strukturalnym backendem frontendu NativeShell:

```bash
# pełny OCR/import → redakcja AI → eksport z NDJSON i końcowym wynikiem JSON
skanllm run skan.pdf skany/ -o wynik --format pdf --events --manage-server

# etapy OCR/import, redakcja, potem ponowny eksport z zachowanego wyniku
skanllm run gotowe.dclg --ready --stage ocr --events -o wynik --name ksiazka
skanllm run --stage edit --events -o wynik --name ksiazka
skanllm run --stage export --events -o wynik --name ksiazka --format epub

# pauza/wznowienie pełnego przebiegu (plik-pauza sprawdzany między partiami/etapami)
skanllm run skan.pdf --stage full --events -o wynik --pause-file /tmp/pauza.flag
skanllm run --stage full --resume --events -o wynik
```

Z `--events` postęp leci jako NDJSON, a ostatnia linia to `{"type":"result",...}` z `ok`, `stage`, `documents`, `names`, `paths`, `errors`, `markdown` (pełny etap) albo `paused`.

## Opcje `skanllm ocr`

`INPUT` to PDF, DjVu, obraz (PNG, JPG/JPEG, GIF, WEBP, TIFF/TIF, BMP) lub folder.

| Opcja | Znaczenie |
| --- | --- |
| `--engine surya, lighton, chandra, chrome-lens, ocria, paddle, pleias, pleias-extended, myna` | Silnik OCR; domyślnie `surya`. |
| `--model MODEL` | Referencja modelu; domyślnie zależna od silnika. |
| `--url URL` | Serwer OCR/redaktora; domyślnie `http://127.0.0.1:8080/v1` lub `SURYA_INFERENCE_URL`. |
| `--dpi N` | DPI renderowania PDF/DjVu; domyślnie 192. |
| `--parallel N` | Równoległe zapytania, rozmiar partii lub wątki ONNX; domyślnie 4. |
| `--format markdown, html, doclang, pdf, docx, odt, epub` | Format końcowy; domyślnie `markdown`. `pdf` zapisuje przeszukiwalny PDF z surową warstwą OCR. |
| `-o, --output DIR` | Folder wyników; domyślnie `output`. |
| `--name NAME` | Nazwa scalonego dokumentu. |
| `--grounding/--no-grounding` | Zostaw/wytnij ilustracje i wysyłaj prompt groundingu, gdzie obsługiwany. |
| `--two-bit-input/--no-two-bit-input` | Redukuj obrazy stron do 4 poziomów szarości przed OCR (domyślnie wyłączone). |
| `--two-bit-images/--no-two-bit-images` | Zapisuj obrazy stron i ilustracje w wynikach jako 2-bitowe PNG (domyślnie wyłączone). |
| `--two-bit-cover/--no-two-bit-cover` | Zapisuj okładkę EPUB jako 2-bitowy PNG (domyślnie wyłączone). |
| `--repair-empty/--no-repair-empty` | Ponawiaj puste strony Suryi. |
| `--force-missed-ocr/--no-force-missed-ocr` | Po OCR ponawiaj strony bez treści (do 3 pętli; domyślnie wyłączone). |
| `--fallback-ocr/--no-fallback-ocr` | Jeśli bieżący model nadal nie odzyska pominiętych stron, spróbuj modeli zapasowych po 1 stronie naraz (domyślnie wyłączone). |
| `--fallback-model-2 SILNIK` | Silnik OCR drugiego rzutu (domyślnie `chandra`). |
| `--fallback-model-3 SILNIK` | Silnik OCR trzeciego rzutu (domyślnie `pleias`). |
| `--recursive/--no-recursive` | Przeglądaj foldery rekurencyjnie; domyślnie włączone. |
| `--batch/--no-batch` | Dokument na plik albo jeden scalony; domyślnie per plik dla folderu. |
| `--overwrite` | Przetwórz ponownie pliki z istniejącym wynikiem. |
| `--resume` | Wznów przerwaną sesję z folderu wyników. |
| `--no-export` | Zatrzymaj po OCR/edycji i zapisz tylko `.dclg`. |
| `--webp-images/--no-webp-images` | Konwertuj wycinki obrazów do WebP. |
| `--doclang/--no-doclang` | Zapisz dodatkowy `.dclg` po redakcji w `redaction/` (domyślnie włączone; alias `--keep-ocr-formats`). HTML po redakcji w `redaction/` powstaje zawsze. |
| `--pandoc-chunk-pages N` | Rozmiar części stron dla eksportu Pandoc. |
| `--manage-server/--no-manage-server` | Automatycznie uruchom i zwolnij lokalny model OCR (domyślnie wyłączone w CLI; frontendy włączają). |
| `--events` | Wypisuj postęp jako linie NDJSON dla agentów/frontendów zamiast komunikatów ludzkich. |
| `--verbose` / `--quiet` | Pokazuj postęp stron / wycisz komunikaty postępu. |

Metadane i okładka:

```bash
--kind book --title "..." --author "..." --publisher "..." --year 1936 \
--identifier "ISBN..." --language pl --cover cover.jpg
```

`--cover` przyjmuje ścieżkę, `file:/ścieżka` lub `url:https://...`. `--language system` bierze język systemu.

Poprawki i redakcja:

| Opcja | Znaczenie |
| --- | --- |
| `--fix/--no-fix` | Wszystkie poprawki po OCR; domyślnie włączone. |
| `--edit/--no-edit` | Redaktor AI na poprawkach skryptów; domyślnie włączony. |
| `--editor lfm3-1.7b, nanbeige-4.3-3b` | Model redaktora; domyślnie LFM3 1.7B. |
| `--thinking/--no-thinking` | Tryb myślenia redaktora; domyślnie wyłączony. |

Każdą poprawkę skryptu/LLM można włączyć osobno flagą `--flaga/--no-flaga`: `--strip-tokens`, `--page-furniture`, `--generate-metadata`, `--numbered-runs`, `--dialogue-lists`, `--merge-lines`, `--reorder-blocks`, `--toc`, `--llm-order`, `--llm-image-breaks`, `--llm-list-levels`, `--llm-merge`, `--llm-headings`, `--llm-metadata`. Długie książki są edytowane w blokach po 300 stron; `SKANLLM_LLM_MAX_PAGES` zmienia rozmiar bloku, a `0` wyłącza poprawki LLM.

## Modele i silniki

```bash
skanllm models list
skanllm models list --json
skanllm models install paddle
skanllm models install ocria --accept-license
skanllm models install pleias
skanllm models install pleias-extended
skanllm models install myna
skanllm models install lfm3-1.7b
skanllm models install nanbeige-4.3-3b
skanllm models remove lighton
```

Nazwy: `surya`, `lighton`, `chandra`, `ocria`, `paddle`, `pleias`, `pleias-extended`, `myna`, `lfm3-1.7b`, `nanbeige-4.3-3b` lub pełna referencja modelu (np. `hf://…`). OCRia-nano wymaga jawnego `--accept-license` (licencja LlamaIndex). Pakiety Pleias to przypięte pobrania ONNX z Hugging Face (~110 MB i ~233 MB) i nie wymagają serwera. Myna OCR pobiera na żądanie przypięte koło `myna_ocr` i pakiet modelu z Hugging Face (~70 MB); nie wymaga serwera.

| Silnik | `--engine` | Wymagania | Uwagi |
| --- | --- | --- | --- |
| Surya 2.5 Q8_0 | `surya` | serwer Ramalama (`serve --detach`) | Domyślny; układ + grounding. |
| LightOnOCR 3 Q4_K_M | `lighton` | `serve --model '<referencja LightOnOCR>'` | Tekst/reflow lub bloki z grounding; użyj tego samego `--model`. |
| Chandra OCR 2 IQ4_NL | `chandra` | `serve --model '<referencja Chandra>'` | Bloki układu, tabele, wzory, grounding; spekulacja MTP; użyj tego samego `--model`. |
| Chrome Lens | `chrome-lens` | `chrome-lens-py` + sieć | Chmura; obrazy trafiają do Google; bez serwera. |
| OCRia-nano | `ocria` | runtime/models LiteParse | CPU; `models install ocria --accept-license`. |
| PaddleOCR | `paddle` | modele PaddleOCR + ONNX Runtime | CPU; układ + detekcja + rozpoznawanie; bez serwera/chmury. |
| Pleias-OCR | `pleias` | pakiet Pleias + ONNX Runtime | CPU ONNX/NumPy; modularny OCR; bez serwera/chmury. |
| Pleias-OCR-Extended | `pleias-extended` | pakiet Extended + ONNX Runtime | Dodaje leniwe czytniki pisma odręcznego spoza łaciny i specjalistyczne. |
| Myna OCR 1.1.0 | `myna` | koło `myna_ocr` + modele Myna + ONNX Runtime | CPU ONNX; parser dokumentów: warstwa tekstu, układ, tabele, matematyka; bez serwera/chmury. |

Poza AppImage ONNX Runtime musi być dostępny dla PaddleOCR/Pleias/Myna; zainstaluj go lub wskaż `SKANLLM_ONNXRUNTIME_LIB` na `libonnxruntime.so`.

Eksport PDF wymaga opcjonalnego pakietu `ocrgraft`: `pip install -e '.[pdf]'` na Pythonie 3.11–3.14 (onnxruntime nie ma jeszcze koła dla 3.15; AppImage go zawiera). Bez `--batch` wszystkie pliki sesji są scalane w jeden przeszukiwalny PDF w kolejności źródeł; z `--batch` każdy obraz i każdy dokument dostaje osobny przeszukiwalny PDF. Gotowy import HTML/DocLang nie działa z `--format pdf`, bo nie ma skanu źródłowego.

## `skanllm serve` / `stop`

Uruchamia serwer Surya, LightOnOCR lub Chandra przez Ramalemę. Opcje: `--detach`, `--port`, `--model`, `--mtp/--no-mtp`, `--ctx-size`, `--parallel`, `--backend auto|vulkan|rocm`, `--ngl`, `--pull always|missing|never|newer`, `--image`, `--model-draft`, `--spec-type`. Chandra domyślnie używa `ghcr.io/ggml-org/llama.cpp:full-vulkan` (albo `full-rocm`), bo kwant IQ wymaga nowszego llama.cpp niż ma Ramalama 0.26; `--image` pozwala go nadpisać.

```bash
skanllm serve --detach
skanllm serve --detach --model 'hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M'
skanllm serve --detach --model 'hf://prithivMLmods/chandra-ocr-2-IQ-GGUF:IQ4_NL'
skanllm stop
```

## Wyniki i odzyskiwanie

Pojedynczy plik daje `export/<nazwa>.<format>` (dla folderu `index.md` w środku), `redaction/<nazwa>.html`, opcjonalny `redaction/<nazwa>.dclg`, `clean OCR/<nazwa>.html`; `redaction/` jest publikowane zaraz po redakcji i przed właściwym eksportem, więc jest widoczne i przetrwa crash podczas eksportu oraz ukryte `.skanllm-session/` lub `.skanllm-archive/<data>/` z blokami, surowymi stronami i `events.jsonl`. Strony bez treści OCR (albo z błędnymi blokami renderowanymi jako `ocr-error`) trafiają jako podglądy JPEG do `missed pages/<nazwa>-page-NNNN.jpg`; z `--force-missed-ocr` przebieg ponawia ich OCR do 3 pętli przed redakcją/eksportem i usuwa folder, gdy wszystkie zostaną odzyskane; z `--fallback-ocr` próbuje potem kolejno wybranych modeli zapasowych (domyślnie Chandra po 1 stronie naraz, następnie Pleias), jeśli strony nadal są pominięte. Błędy workerów trafiają do `.skanllm-logs/skanllm-errors.log`. Folder zapisuje też `export/index.md` i scalony dokument. Istniejące wyniki są pomijane, chyba że użyjesz `--overwrite` lub `--resume`.

`skanllm recover --list` pokazuje checkpointy; `skanllm recover -o recovered [--format html|doclang|docx|odt|epub]` odbudowuje dokumenty. `skanllm shrink ksiazka.dclg [--webp] [--drop-page-images]` zmniejsza osadzone obrazy stron. `skanllm doclang ksiazka.dclg -o out --format epub` konwertuje bezpośrednio.

## Kody wyjścia i diagnostyka

| Kod | Znaczenie |
| --- | --- |
| `0` | Sukces. |
| `1` | Błędy OCR/eksportu; sprawdź komunikat i `.skanllm-logs/`. |
| `2` | Nieprawidłowe argumenty wiersza poleceń. |
| `130` | Przerwano Ctrl+C. |

- **`Serwer OCR nie odpowiada`** — uruchom `skanllm serve --detach` dla Suryi albo LightOnOCR/Chandra z pasującym `--model`.
- **Brak modeli PaddleOCR/Pleias/Myna** — uruchom `skanllm models install paddle` / `pleias` / `pleias-extended` / `myna` lub zainstaluj w Ustawienia → Modele.
- **`Brak biblioteki ONNX Runtime`** — użyj AppImage lub ustaw `SKANLLM_ONNXRUNTIME_LIB`.
- **Chrome Lens** — wysyła obrazy stron do Google; nie używaj do dokumentów poufnych.
- **OCRia-nano** — pobranie wymaga `--accept-license`; użycie komercyjne może wymagać osobnej licencji LlamaIndex.
- **DOCX/ODT/EPUB** — wymaga Pandoc; AppImage ma go w środku.

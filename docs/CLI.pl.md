# CLI skanLLM

Linia poleceń udostępnia te same etapy co aplikacja desktopowa:

1. OCR (albo wczytanie gotowego HTML/DocLang),
2. opcjonalne poprawki skryptów i redakcja AI,
3. eksport do Markdown, HTML, DocLang, DOCX, ODT lub EPUB.

Możesz zatrzymać się po OCR (`--no-export`), poprawić istniejący `.dclg`/`.html` później i wyeksportować go ponownie bez powtarzania OCR.

## Instalacja i AppImage

Ze źródeł:

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[desktop]'
.venv/bin/skanllm --help
```

W AppImage od 0.4.39 polecenie `skanllm` jest dostępne wprost:

```bash
./skanllm-0.4.41-x86_64.AppImage --help
./skanllm-0.4.41-x86_64.AppImage doctor
./skanllm-0.4.41-x86_64.AppImage ocr dokument.pdf --engine paddle
```

Starsze AppImage wymagają wejścia przez moduł:

```bash
./skanllm-0.4.38-x86_64.AppImage python3 -m skanllm_app --help
```

Uruchomienie AppImage bez argumentów otwiera interfejs desktop. AppImage potrafi też uruchomić dołączone narzędzia, np. `./skanllm-*.AppImage pandoc --version`.

## Typowe scenariusze

### Jeden plik, pełny przebieg

```bash
skanllm serve --detach
skanllm ocr skan.pdf -o wynik --format epub \
  --title "Tytuł" --author "Autor" --year 1936
```

To uruchamia Suryę, poprawki skryptów, redaktora AI (domyślnie LFM3 1.7B) i zapisuje EPUB, HTML/DocLang po redakcji oraz Markdown.

### Sam OCR, edycja i eksport później

```bash
skanllm ocr skan.pdf -o wynik --no-export
skanllm edit wynik/skan.dclg -o final --format docx
```

`--no-export` zatrzymuje się po OCR/edycji i zapisuje tylko kanoniczny `.dclg`.

### Bez redaktora AI albo bez żadnych poprawek

```bash
skanllm ocr skan.pdf --engine paddle --no-edit        # tylko poprawki skryptów
skanllm ocr skan.pdf --engine paddle --no-fix --no-edit  # surowy OCR
```

### Folder

```bash
skanllm ocr ./skany -o wynik --format html
```

Domyślnie folder daje osobny dokument na każdy plik, `index.md` i scalony dokument nazwany jak folder. Użyj `--no-batch`, aby dostać jeden połączony dokument:

```bash
skanllm ocr ./skany -o wynik --no-batch --name calosc
```

### Gotowy HTML/DocLang bez OCR

```bash
skanllm ready ksiazka.html -o out --format docx
skanllm edit ksiazka.dclg --editor nanbeige-4.3-3b --format epub
skanllm export ksiazka.dclg -o final --format html
```

`ready` i `edit` uruchamiają poprawki oraz opcjonalnie redaktora AI. `export` tylko konwertuje dokument.

## Polecenia

### `skanllm ocr`

```text
skanllm ocr INPUT [-o DIR] [--engine ENGINE] [--format FORMAT] [opcje]
```

`INPUT` to PDF, DjVu, obraz albo folder. Obsługiwane obrazy: PNG, JPG/JPEG, GIF, WEBP, TIFF/TIF, BMP.

Najważniejsze opcje:

| Opcja | Znaczenie |
| --- | --- |
| `--engine surya, lighton, chrome-lens, ocria, paddle` | Silnik OCR; domyślnie `surya`. |
| `--model MODEL` | Model; domyślnie zależny od silnika. Dla LightOnOCR musi zgadzać się z uruchomionym serwerem. |
| `--url URL` | Serwer OCR/redaktora; domyślnie `http://127.0.0.1:8080/v1` lub `SURYA_INFERENCE_URL`. |
| `--dpi N` | Rozdzielczość renderowania PDF/DjVu; domyślnie 192. |
| `--parallel N` | Równoległe zapytania lub rozmiar chunka; domyślnie 4. |
| `--format markdown, html, doclang, docx, odt, epub` | Format wyniku; domyślnie `markdown`. |
| `-o, --output DIR` | Katalog wyników; domyślnie `output`. |
| `--name NAME` | Nazwa scalonego dokumentu. |
| `--grounding/--no-grounding` | Zostaw/wytnij ilustracje i używaj groundingu tam, gdzie jest wspierany. |
| `--repair-empty/--no-repair-empty` | Ponawiaj puste strony Suryi. |
| `--recursive/--no-recursive` | Przeszukuj foldery rekurencyjnie; domyślnie tak. |
| `--batch/--no-batch` | Osobny dokument na plik albo jeden scalony. Domyślnie osobno dla folderu. |
| `--overwrite` | Przetwórz ponownie pliki, których wyniki już istnieją. |
| `--resume` | Wznów przerwaną sesję z katalogu wyników. |
| `--no-export` | Zatrzymaj się po OCR/edycji i zapisz tylko `.dclg`. |
| `--webp-images/--no-webp-images` | Konwertuj wycięte obrazy do WebP. |
| `--doclang/--no-doclang` | Zapisz `.dclg` po redakcji w `redaction/` (domyślnie włączone). HTML po redakcji w `redaction/` powstaje zawsze. `--keep-ocr-formats` to alias. |
| `--pandoc-chunk-pages N` | Rozmiar chunka stron dla eksportów Pandoca. |
| `--verbose` / `--quiet` | Pokazuj postęp stron / wycisz komunikaty postępu. |

Metadane:

```bash
--kind book --title "..." --author "..." --publisher "..." \
--year 1936 --identifier "ISBN..." --language pl --cover okladka.jpg
```

`--cover` przyjmuje ścieżkę, `file:/ścieżka` albo `url:https://...`. `--language system` użyje języka systemu.

Poprawki i edycja:

| Opcja | Znaczenie |
| --- | --- |
| `--fix/--no-fix` | Wszystkie poprawki po OCR; domyślnie włączone. |
| `--edit/--no-edit` | Redaktor AI na wierzchu poprawek skryptów; domyślnie włączony. |
| `--editor lfm3-1.7b, nanbeige-4.3-3b` | Model redaktora; domyślnie LFM3 1.7B. |
| `--thinking/--no-thinking` | Tryb myślenia redaktora; domyślnie wyłączony. |

Duże dokumenty są redagowane w chunkach po 300 stron, więc 800-stronicowa książka przechodzi przez redaktora w trzech chunkach zamiast być pomijana. `SKANLLM_LLM_MAX_PAGES` zmienia rozmiar chunka, a `SKANLLM_LLM_MAX_PAGES=0` całkowicie wyłącza poprawki LLM i zostawia tylko skrypty.

Każdą poprawkę skryptu/LLM można wyłączyć osobno. Nazwy flag odpowiadają kluczom wewnętrznym, a `--no-` wyłącza:

```text
--strip-tokens --page-furniture --generate-metadata --numbered-runs
--dialogue-lists --merge-lines --reorder-blocks --toc
--llm-order --llm-image-breaks --llm-list-levels --llm-merge
--llm-headings --llm-metadata
```

Przykłady:

```bash
# lokalny PaddleOCR, bez AI, EPUB
skanllm ocr gazeta.pdf --engine paddle --no-edit --format epub

# chmurowy Chrome Lens, geometria bloków, jedno zapytanie na stronę
skanllm ocr strona.png --engine chrome-lens --no-fix --no-edit

# lokalny OCRia-nano
skanllm ocr dokument.pdf --engine ocria --no-edit

# serwer LightOnOCR
skanllm serve --detach --model 'hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M'
skanllm ocr dokument.pdf --engine lighton --no-edit

# wybrane poprawki
skanllm ocr dokument.pdf --no-llm-order --no-toc --merge-lines
```

### `skanllm ready`

```text
skanllm ready INPUT... [-o DIR] [--format FORMAT] [--name NAME] [opcje]
```

Wczytuje jeden lub więcej plików `.html`, `.htm` albo `.dclg` jako jeden dokument, uruchamia poprawki/redaktora AI i eksportuje. Przyjmuje te same opcje metadanych, poprawek, redaktora i wyjścia co `ocr`, poza opcjami samego OCR.

### `skanllm edit`

To samo co `ready`: wczytaj gotowy HTML/DocLang, uruchom poprawki/redaktora, wyeksportuj. Użyj `--no-edit` dla samych skryptów, `--no-fix` aby pominąć wszystkie poprawki, i `--no-export` aby zapisać tylko `.dclg`.

```bash
skanllm edit ksiazka.dclg -o out --no-edit --format markdown
skanllm edit ksiazka.dclg --no-export
```

### `skanllm export`

```text
skanllm export INPUT... [-o DIR] [--format FORMAT] [--name NAME] [opcje]
```

Konwertuje gotowy HTML/DocLang bez OCR, poprawek i redaktora AI.

```bash
skanllm export ksiazka.dclg -o final --format epub
skanllm export ksiazka.html -o final --format docx
```

### `skanllm serve`

Uruchamia serwer Suryi albo LightOnOCR przez Ramalamę.

```bash
skanllm serve --detach
skanllm serve --detach --model 'hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M'
skanllm serve --port 8080 --backend auto --ngl auto
```

Opcje: `--detach`, `--port`, `--model`, `--mtp/--no-mtp`, `--ctx-size`, `--parallel`, `--backend auto|vulkan|rocm`, `--ngl`, `--pull always|missing|never|newer`, `--model-draft`, `--spec-type`.

### `skanllm stop`

Zatrzymuje kontener Ramalama używany przez skanLLM.

```bash
skanllm stop
```

### `skanllm models`

```bash
skanllm models list
skanllm models list --json
skanllm models install surya
skanllm models install lighton
skanllm models install paddle
skanllm models install ocria --accept-license
skanllm models install lfm3-1.7b
skanllm models install nanbeige-4.3-3b
skanllm models remove lighton
```

Nazwy: `surya`, `lighton`, `ocria`, `paddle`, `lfm3-1.7b`, `nanbeige-4.3-3b` albo pełny reference modelu. OCRia-nano wymaga jawnego `--accept-license`, bo ma własną licencję LlamaIndex.

### `skanllm doctor`

Pokazuje stan Ramalama, Podmana/Dockera, serwera Suryi, Chrome Lens, OCRia-nano, PaddleOCR i wersję ONNX Runtime.

```bash
skanllm doctor
```

Zwraca `0`, gdy Ramalama i Podman/Docker są obecne; brak serwera OCR jest raportowany, ale nie blokuje lokalnego PaddleOCR ani Chrome Lens.

### `skanllm recover`

Sprawdza albo odzyskuje checkpointy po awarii lub wstrzymanym przebiegu.

```bash
skanllm recover --list
skanllm recover -o recovered
skanllm recover -o recovered --format epub
```

Formaty: `html`, `doclang`, `docx`, `odt`, `epub`.

### `skanllm shrink`

Przepisuje stary, ciężki od PNG plik `.dclg` z mniejszymi obrazami stron.

```bash
skanllm shrink ksiazka.dclg
skanllm shrink ksiazka.dclg --webp
skanllm shrink ksiazka.dclg --drop-page-images
```

### `skanllm doclang`

Konwertuje `.dclg` bezpośrednio do HTML albo formatu Pandoca.

```bash
skanllm doclang ksiazka.dclg -o out --format html
skanllm doclang ksiazka.dclg -o out --format epub --chunk-pages 50
```

### `skanllm desktop`

Otwiera natywny interfejs Qt.

```bash
skanllm desktop
```

## Silniki i wymagane usługi

| Silnik | Wymagania | Uwagi |
| --- | --- | --- |
| `surya` | serwer Ramalama z `skanllm serve` | Domyślny; układ strony i wycinanie ilustracji. |
| `lighton` | `skanllm serve --model '<reference LightOnOCR>'` | Tylko tekst; w `ocr --model` podaj ten sam model. |
| `chrome-lens` | `chrome-lens-py`; sieć | Chmura; obrazy trafiają do Google. Bez serwera. |
| `ocria` | runtime i modele OCRia-nano | LiteParse na CPU; instalacja przez `models install ocria --accept-license`. |
| `paddle` | modele PaddleOCR i ONNX Runtime | Layout + detektor + recognizer na CPU; bez serwera i chmury. |

Instalacja modeli PaddleOCR:

```bash
skanllm models install paddle
```

Poza AppImage ONNX Runtime musi być dostępny. Zainstaluj go dla swojego systemu albo wskaż `SKANLLM_ONNXRUNTIME_LIB` na `libonnxruntime.so`.

## Pliki wynikowe i sesje

Przebieg jednego pliku zapisuje:

- `export/skan.md`, `export/skan.html`, `export/skan.docx` — wybrany format końcowy,
- `redaction/skan.html` — HTML po redakcji,
- `redaction/skan.dclg` — kanoniczne źródło do ponownego eksportu (z `--doclang`, domyślnie; `--no-doclang` pomija),
- `clean OCR/skan.html` — surowy wynik wybranego silnika OCR, sprzed poprawek i redakcji AI,
- `.skanllm-session/` albo `.skanllm-archive/<data>/` z blokami, surowymi stronami i `events.jsonl`,
- `.skanllm-logs/skanllm-errors.log`, gdy worker zgłosi błąd.

Przebieg folderu zapisuje dodatkowo `export/index.md` i scalony dokument nazwany jak folder w `export/`. Istniejące wyniki są pomijane, chyba że użyjesz `--overwrite` albo `--resume`.

## Kody wyjścia

| Kod | Znaczenie |
| --- | --- |
| `0` | Sukces. |
| `1` | Błędy OCR/eksportu; sprawdź komunikat i `.skanllm-logs/`. |
| `2` | Nieprawidłowe argumenty linii poleceń. |
| `130` | Przerwano przez Ctrl+C. |

## Rozwiązywanie problemów

- **`Serwer OCR nie odpowiada`** — uruchom `skanllm serve --detach` dla Suryi albo LightOnOCR z pasującym `--model`.
- **PaddleOCR: `Modele PaddleOCR nie są pobrane`** — uruchom `skanllm models install paddle`.
- **PaddleOCR: `Brak biblioteki ONNX Runtime`** — użyj AppImage albo ustaw `SKANLLM_ONNXRUNTIME_LIB`.
- **Chrome Lens** — silnik wysyła obrazy stron do Google; nie używaj go do dokumentów, które muszą zostać lokalnie.
- **OCRia-nano** — pobranie wymaga `--accept-license`; użycie komercyjne może wymagać osobnej licencji LlamaIndex.
- **DOCX/ODT/EPUB** — wymagany jest Pandoc; AppImage ma go w środku.
- **Brak polecenia CLI w starym AppImage** — użyj `python3 -m skanllm_app` albo zaktualizuj do bieżącego wydania.

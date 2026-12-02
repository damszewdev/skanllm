# bench — pętla benchmarkowa OCR

Lokalna pętla regresji dla Suryi 2.5 (`hf://datalab-to/surya-ocr-2.5-gguf:Q8_0`).
Mierzy to, co realnie boli w skanach: zgubione linie, sklejone akapity, żywą paginę
w treści, złe poziomy nagłówków, zgubione listy i tabele, kolejność kolumn, spacje
w liczbach i diakrytyki. Każdy błąd dostaje kategorię i decyzję: `script`,
`redactor` albo `model`.

Pętla nie zmienia kodu aplikacji. Czyta `src/`/`packages/` tylko przez publiczne CLI.

## Pętla

```
fetch.py  →  run_baseline.py  →  diff.py  →  classify.py  →  poprawka  →  re-run
   │              │                  │            │              │
korpus +       ocr.md w         CER/WER,       kategoria      reguła w
manifest       results/         linie, testy   + decyzja      Fix flow
```

### 1. Pobranie danych

```bash
.venv/bin/python bench/fetch.py              # 5 stron z każdego z 3 datasetów
.venv/bin/python bench/fetch.py --pages 3 --datasets omni_parse_bench
```

`fetch.py` pobiera **małe, konkretne podzbiory**, nie całe datasety:

| dataset | co bierzemy | ground truth | po co |
| --- | --- | --- | --- |
| OmniParseBench | 5 stron PNG + `gold/*.json` | testy `present` / `order` / `layout_kind` | priorytet: testy jednostkowe, pass/fail |
| OmniDocBench | 5 stron PNG + wycięte bloki z `OmniDocBench.json` | pełny tekst w kolejności czytania | CER/WER, nagłówki, tabele, żywa pagina |
| olmOCR-Bench English | 5 PDF-ów → PNG (pypdfium2) | testy `order` / `present` | niezależny zbiór, inne skany |

Wybór jest deterministyczny (sortowanie po SHA1 nazwy pliku), więc re-run daje ten
sam korpus. Każda pozycja ląduje w `corpus/manifest.json` z URL-em, rozmiarem i
SHA256. Cache pobrań: `corpus/_cache/` (nie jest częścią korpusu).

Struktura korpusu:

```
corpus/
  manifest.json
  omni_parse_bench/<doc>/{page.png, gold.json, meta.json}
  omnidocbench/<doc>/{page.png, gold.json, meta.json}
  olmocr_bench/<doc>/{page.png, gold.json, meta.json}
```

### 2. Baseline Suryi

```bash
export BENCH_OCR_URL=http://127.0.0.1:18080/v1      # 8080 bywa zajęte (np. calibre)
.venv/bin/python bench/run_baseline.py              # auto: CLI, fallback: direct
.venv/bin/python bench/run_baseline.py --engine direct --docs legal-00029-p1-d1dbe7
```

Kolejność:

1. **Publiczne CLI** — `skanllm ocr <page.png> -o … --format markdown`. `run_baseline.py`
   sam znajduje działające wejście: `.venv/bin/skanllm`, `python -m skanllm`,
   `python -m skanllm_app`, `python -m skanllm.cli` (ostatnie dwa z `PYTHONPATH`
   wskazującym `packages/*/src`, więc działają też w trakcie refaktoru pakietów).
2. **Fallback** — `_surya_direct.py`: ten sam `RecognitionPredictor` i ten sam
   konwerter Markdown, uruchomione bezpośrednio przeciw serwerowi Ramalama.
3. **Serwer** — jeśli `BENCH_OCR_URL` nie odpowiada, `run_baseline.py` startuje
   `ramalama serve` (te same flagi co `skanllm serve`: `--jinja --special
   --image-min-tokens 1024`) i czeka do 300 s. Log: `results/server.log`.

Wynik: `results/<dataset>/<doc>/ocr.md`, `run.json` (silnik, czas, URL, model).
CLI nie eksportuje bloków, więc `run_baseline.py` po udanym CLI robi drugi,
krótki przebieg `direct` po same etykiety i bbox (`blocks.json`). Tekst w `ocr.md`
zostaje z CLI, a testy `layout_kind` i położenie żywej paginy mają dane.
Wyłącz to przez `--no-layout-blocks` (oszczędza czas, traci testy layoutu).

Bez GPU: model Q8_0 idzie na CPU/Vulkan, ~4–15 s na stronę. Każde wywołanie ma
timeout (`--timeout`, domyślnie 900 s).

### 3. Diff 1:1 z ground truth

```bash
.venv/bin/python bench/diff.py
```

- **CER / WER** — normalizacja NFKC, fold cudzysłowów i myślników, zwijanie białych
  znaków, potem Levenshtein na znakach i tokenach.
- **Braki i duplikaty linii** — dopasowanie `SequenceMatcher` + fuzzy pairing
  (próg 0,75), więc literówka w linii to `char_diff`, a nie „brak linii".
- **Kolejność czytania** — inwersje dopasowanych linii GT; `order_score` =
  1 − inwersje / wszystkie pary. Łapie zamianę kolumn.
- **Żywa pagina w treści** — linia równa `header`/`footer`/`page_number` z GT,
  której bbox wypada w środkowych 12–93% wysokości strony.
- **Nagłówki** — `title` z GT bez odpowiednika w `#`, nagłówki OCR bez pokrycia
  w GT, przeskoki poziomów (H2→H4).
- **Listy i tabele** — pokrycie pozycji listy, obecność tabeli, pokrycie komórek
  (<70% = błąd), niespójna liczba komórek w wierszu.
- **Testy jednostkowe** — `present`, `order`, `repeat`, `layout_kind`, `table_cell`
  z `gold.json`; wynik `passed/failed/skipped`.
- **Artefakty** — `<|...|>` w treści (Surya potrafi zostawić token specjalny).

Wynik: `results/<dataset>/<doc>/report.{json,md}` i zbiorczy
`results/report.{json,md}`.

### 4. Klasyfikacja

```bash
.venv/bin/python bench/classify.py --top 5
```

Każdy błąd dostaje **jedną** kategorię z `TAXONOMY.md` i **jedną** decyzję:

| decyzja | znaczy |
| --- | --- |
| `script` | reguła deterministyczna w pipeline (sklejanie, dedupe, spacje, tokeny) |
| `redactor` | potrzebny osąd z kontekstem strony/książki (nagłówek? żywa pagina? lista?) |
| `model` | błąd rozpoznania; reguła nic nie odzyska, trzeba parametrów modelu |

Wynik: `results/CLASSIFICATION.md` + pola `classification` w `report.json`,
w tym top 5 błędów z przykładem GT/OCR.

### 5. Poprawka

- `script` → reguła w `packages/skanllm-core/src/skanllm_core/flow.py` (lub
  `markdown.py`), plus test jednostkowy odtwarzający stronę z korpusu.
- `redactor` → instrukcja dla Fix flow / AI editora: kiedy linia jest nagłówkiem,
  kiedy żywą paginą, jak odróżnić listę od dialogu.
- `model` → parametry rozpoznania (`--image-min-tokens`, DPI, chunkowanie) albo
  zmiana silnika; nie pisz reguły na błąd odczytu.

### 6. Re-run

```bash
.venv/bin/python bench/run_baseline.py
.venv/bin/python bench/diff.py && .venv/bin/python bench/classify.py
```

Porównuj `results/report.json` (CER/WER, `order_score`, `errors_by_kind`) i
`CLASSIFICATION.md` (czy ubyło `model`, czy przybyło `script`). Zmiana jest
poprawą tylko wtedy, gdy spada liczba błędów i nie rośnie CER.

## Wyniki baseline (2026-12-02, CPU, model Q8_0)

15 stron: 5 × OmniParseBench, 5 × OmniDocBench, 5 × olmOCR-Bench English.
Czas: baseline ~4 min (CLI + bloki), diff ~75 s, klasyfikacja natychmiast.
Szczegóły: `results/report.md`, `results/CLASSIFICATION.md`.

| dataset | strony | CER | WER | testy | błędy |
| --- | ---: | ---: | ---: | ---: | ---: |
| OmniParseBench | 5 | — | — | 19/20 (95%) | 2 |
| olmOCR-Bench English | 5 | — | — | 11/19 (58%) | 13 |
| OmniDocBench | 5 | 0,134 (mediana 0,063) | 0,176 (mediana 0,105) | — | 117 |

132 błędy → decyzje: `model` 56, `redactor` 45, `script` 31.
Kategorie: `extra_text` 41, `missing_content` 30, `character_errors` 23,
`column_order` 10, `wrong_heading_levels` 6, `special_token_artefacts` 5,
`lost_lists_tables` 4, `joined_paragraphs` 4, `spacing_in_numbers_hyphens` 3,
`split_sentences` 3, `duplicated_blocks` 2, `running_header_in_body` 1.

Wysoki CER jednej strony (gazeta, 0,47) to głównie zamieniona kolejność artykułów
w układzie wielokolumnowym, nie zły odczyt znaków — dlatego raport podaje medianę
obok średniej.

## Pliki

| plik | rola |
| --- | --- |
| `fetch.py` | wybór i pobranie podzbiorów + manifest |
| `run_baseline.py` | OCR przez CLI, fallback direct, obsługa serwera |
| `_surya_direct.py` | bezpośrednie wywołanie Suryi (fallback) |
| `diff.py` | metryki, diff linii, testy jednostkowe, raporty |
| `classify.py` | kategoria + decyzja dla każdego błędu |
| `TAXONOMY.md` | definicje kategorii i reguły decyzji |
| `corpus/` | strony, ground truth, manifest |
| `results/` | OCR, raporty, klasyfikacja |

## Ograniczenia

- Zbiory są celowo małe (5 stron każdy, ~15 MB), nie służą do liczenia
  leaderboardu, tylko do wychwytywania regresji i katalogowania błędów.
- OmniParseBench i olmOCR-Bench mają **testy asercji**, nie pełny tekst, więc CER/WER
  liczy się tylko dla OmniDocBench. Dla pozostałych raport pokazuje `—` i wynik testów.
- Testy `layout_kind` wymagają `blocks.json`. `run_baseline.py` domyślnie robi po CLI
  dodatkowy przebieg `direct` po same bloki; z `--no-layout-blocks` testy są
  oznaczane jako `skipped`, nie `failed`.
- Strony > 5 mln pikseli (gazety, skany 300+ DPI) są pomijane w `fetch.py`, a
  renderowane PDF-y przycinane do 2600 px — na CPU inaczej trwa to minuty.
- Port 8080 bywa zajęty przez inne aplikacje; domyślnie bench używa 18080.

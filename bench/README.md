# bench — pętla benchmarkowa OCR

Lokalna pętla regresji dla Suryi 2.5 (`hf://datalab-to/surya-ocr-2.5-gguf:Q8_0`).
Mierzy to, co realnie boli w skanach: zgubione linie, sklejone akapity, żywą paginę
w treści, złe poziomy nagłówków, zgubione listy i tabele, kolejność kolumn, spacje
w liczbach i diakrytyki. Każdy błąd dostaje kategorię i decyzję: `script`,
`redactor` albo `model`.

Pętla nie zmienia kodu aplikacji. Czyta `packages/` tylko przez publiczne API
(`fix_document_flow`, `ExportDocument`) i CLI.

## Pętla jest replay-based: OCR raz, potem tylko post-processing

```
fetch.py → run_baseline.py → blocks.json + ocr.md        ← JEDYNE OCR
                                     │
                 zmiana w flow.py / promptach redaktora
                                     ▼
              replay.py → replay.md (bez OCR, ~1,5 s / 15 stron)
                                     ▼
              diff.py → classify.py → compare.py / audit.py
```

Zasada: **OCR powtarzamy tylko przy zmianie modelu, kwantyzacji lub DPI**
(kategoria `model`). Zmiany w `flow.py`, `markdown.py`, normalizacji czy promptach
redaktora mierzy `replay.py`, który odtwarza `ExportDocument` z zapisanych bloków
i przepuszcza go przez `fix_document_flow` — bez serwera, bez Ramalama, bez modelu.
Replay na tym korpusie trwa ~1,5 s zamiast ~4 min OCR i daje bajt w bajt ten sam
wynik co pełny pipeline (sprawdzone na 15/15 stronach).

`run_baseline.py --fix` (pełny pipeline z OCR) służy tylko do weryfikacji całej
ścieżki end-to-end; nie używaj go do oceny poprawek script/redactor, bo pali OCR
bez potrzeby.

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

### 2. OCR raz (baseline)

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

### 3. Replay po zmianie w kodzie (bez OCR)

```bash
.venv/bin/python bench/replay.py
# → bench/results/after-fix/<dataset>/<doc>/{replay.md, replay.blocks.json, replay.flow.json}
```

`replay.py` czyta `results/<dataset>/<doc>/blocks.json` (jedyne wyjście OCR),
ustawia każdemu blokowi `page_width`/`page_height` i `polygon` z `bbox`, składa
`ExportDocument` z jedną stroną `(None, blocks)` i woła `fix_document_flow`.
Zapisuje treść po fix flow, bloki po fix flow i liczniki `FlowReport`
(`repeated_removed`, `blocks_merged`, `pages_reordered`, `headings`).
Brak `blocks.json` → `SKIP <doc>: brak blocks.json`, bez OCR.

### 4. Diff 1:1 z ground truth

```bash
.venv/bin/python bench/diff.py
# po replay:
.venv/bin/python bench/diff.py --results-dir bench/results/after-fix \
    --markdown replay.md --blocks replay.blocks.json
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

### 5. Klasyfikacja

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

### 6. Porównanie i audyt

```bash
.venv/bin/python bench/compare.py     # COMPARISON.md: baseline / after-fix1 / after-fix2
.venv/bin/python bench/compare.py --runs baseline=… fix1=… fix2=… --out …
.venv/bin/python bench/audit.py       # after-fix/EXTRA_TEXT_AUDIT.md: co zniknęło i dlaczego
.venv/bin/python bench/audit_headings.py  # HEADING_AUDIT.md: które nagłówki zniknęły i czy słusznie
.venv/bin/python bench/check_fixes.py # sondy funkcji (tokeny, żywa pagina, prompt, listy)
```

`compare.py` przyjmuje listę `label=ścieżka` do `report.json` (pierwszy to baseline)
i liczy delty względem baseline (ujemne = lepiej dla CER/WER/błędów). Domyślnie
porównuje `results/report.json` oraz `after-fix`, `after-fix2`, `after-fix3`, `after-fix4`,
`after-fix5`, `after-fix6`, `after-fix7`, `after-fix8`. `audit.py` wyjaśnia każdą przetrwałą linię `extra_text`: etykieta,
bbox, pozycja `y` względem krawędzi, pokrycie z figurą GT — czyli czy reguła nie
zadziałała, czy linia wcale nie jest żywą paginą.

### 7. Poprawka

- `script` → reguła w `packages/skanllm-core/src/skanllm_core/flow.py` (lub
  `markdown.py`), plus test jednostkowy odtwarzający stronę z korpusu.
- `redactor` → instrukcja dla Fix flow / AI editora: kiedy linia jest nagłówkiem,
  kiedy żywą paginą, jak odróżnić listę od dialogu.
- `model` → parametry rozpoznania (`--image-min-tokens`, DPI, chunkowanie) albo
  zmiana silnika; nie pisz reguły na błąd odczytu.

### 8. Re-run (replay, nie OCR)

```bash
.venv/bin/python bench/replay.py
.venv/bin/python bench/diff.py --results-dir bench/results/after-fix \
    --markdown replay.md --blocks replay.blocks.json
.venv/bin/python bench/classify.py --report bench/results/after-fix/report.json
.venv/bin/python bench/compare.py
```

Porównuj `COMPARISON.md` (CER/WER, testy, błędy per kategoria) i
`CLASSIFICATION.md`. Zmiana jest poprawą tylko wtedy, gdy spada CER/WER i nie
uważa testów. Liczniki liniowe (`missing_line`, `merged_paragraph`) są wrażliwe na
scalanie akapitów — przy takiej zmianie sprawdź CER/WER i `audit.py`.

## Wyniki: przed i po fix flow (replay z commita f0c7dca)

15 stron: 5 × OmniParseBench, 5 × OmniDocBench, 5 × olmOCR-Bench English.
OCR: raz, ~4 min. Replay: 1,5 s. Diff: ~70 s.
Szczegóły: `results/report.md` (przed), `results/after-fix/report.md` (po),
`results/COMPARISON.md`, `results/after-fix/CLASSIFICATION.md`,
`results/after-fix/EXTRA_TEXT_AUDIT.md`, `results/after-fix/FIXES_PROBE.md`.

| dataset | CER przed | CER po | WER przed | WER po | testy przed | testy po | błędy przed | błędy po |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| OmniParseBench | — | — | — | — | 19/20 | 19/20 | 2 | 1 |
| olmOCR-Bench English | — | — | — | — | 11/19 | **12/19** | 13 | 8 |
| OmniDocBench | 0,1344 | **0,1188** | 0,1761 | **0,1603** | — | — | 117 | 110 |
| **razem** | | | | | | | **132** | **119** |

Mediana CER: 0,0633 → 0,0482. Kategorie: `special_token_artefacts` 5 → **0**,
`extra_text` 41 → **26**, `running_header_in_body` 1 → **0**, `split_sentences` 3 → 2;
`missing_line` 24 → 28 i `merged_paragraph` 4 → 8 to artefakt scalania akapitów
(ta sama treść, inna segmentacja linii — CER/WER spadają), `column_order` i
`wrong_heading_levels` bez zmian.

`extra_text` po fix flow: 10 linii naprawdę zniknęło (masthead, numer strony,
stopka, watermark), 11 to reflow/scalenie (treść nadal jest), 20 przetrwało —
8 z nich to treść GT w innej kolejności czytania (to `column_order`, nie żywa
pagina), 8 to bloki w środku strony (treść, nie furniture), 2 leżą przy krawędzi,
ale dokument ma 1 stronę — reguła powtórzeń celowo wymaga ≥2, bo usunięcie
pojedynczego akapitu przy stopce zjadłoby treść. Zostają 1 placeholder obrazu
i 1 linia powstała ze scalenia bloków. Szczegóły z bbox i pozycją `y`:
`EXTRA_TEXT_AUDIT.md`.

Wysoki CER jednej strony (gazeta, ~0,46) to głównie zamieniona kolejność artykułów
w układzie wielokolumnowym, nie zły odczyt znaków — dlatego raport podaje medianę
obok średniej.

### Runda 2 (commit efe855c): markdown + nagłówki redaktora

| kategoria | baseline | after-fix1 | after-fix2 |
| --- | ---: | ---: | ---: |
| `extra_text` | 41 | 26 | 26 |
| `running_header_in_body` | 1 | 0 | 0 |
| `special_token_artefacts` | 5 | 0 | 0 |
| `wrong_heading_levels` | 6 | 6 | 6 |
| `column_order` | 10 | 10 | 10 |
| `joined_paragraphs` | 4 | 8 | 8 |
| `missing_content` | 30 | 34 | 34 |
| CER / WER | 0,1344 / 0,1761 | 0,1188 / 0,1603 | 0,1188 / 0,1603 |

Replay2 jest **identyczny** z replay1 i to jest poprawny wynik, nie brak pomiaru:

- `_remove_repeated_markdown` działa tylko dla `document.markdown_pages` (LightOnOCR,
  Chrome Lens). Surya zapisuje bloki, więc ta ścieżka nie jest w replayu w ogóle
  wołana. Sonda `repeated_markdown_digit_collapse` przechodzi teraz 2/2.
- `FlowEditor.headings` wymaga modelu redaktora; replay jest scripts-only, więc
  decyzje podejmują heurystyki.
- Numerowane linie z `tables-038ecb4c` **nie** zamieniają się na `<ol>`, bo Surya
  oznacza je jako `SectionHeader` z `<h5>`. Konwersja `<p>1. …</p>` → `<ol>` idzie
  przez `normalize_list_html`, które dotyka tylko `p`/`div` — `<h5>` zostaje.
  Dodatkowo `_plain_list_lines` robi z `<h5>` `markdownify` → `"##### 1. …"`, co nie
  jest linią listy, więc `_resolve_block_lists` w ogóle nie widzi bloku. Zwykłe
  `<p>` staje się `<ol>` (sonda `numbered_plain_blocks_become_ol`); wariant
  nagłówkowy wymagał reguły z rundy 3 (niżej).

### Runda 3 (commit 0f85639): seria numerowanych nagłówków → lista

`_demote_numbered_runs` **działa na blokach**: w `tables-038ecb4c` zdjęło tag
nagłówka z `1. Intentional Torts` (bbox `[165,1186,376,1219]`) i `2. Negligence`
(`[165,1525,323,1562]`) — w `replay.blocks.json` są teraz `<ol><li>`, a
`FlowReport.headings` spadło 3 → 2. Trzeci `1. Intentional Torts`
(`[165,1881,376,1916]`) został nagłówkiem, bo po nim stoi lista `a. Assault`, więc
seria ma długość 1 (reguła celowo wymaga ≥2).

**Metryki się nie zmieniły** (CER 0,1188, 119 błędów, `wrong_heading_levels` 6), bo
render Markdown re-promuje zdemotowane bloki: `markdown.py::_block_markdown` prefiksuje
`##` każdy blok z `label == "SectionHeader"` bez tagu `<h*>`, a `_demote_numbered_runs`
zmienia tylko tagi, nie label. Sonda `numbered_run_markdown_render` pokazuje mechanizm:
`FlowReport.headings = 0`, ale Markdown nadal ma `## 1. Intentional Torts`. Po naprawie
renderera (label na `ListGroup`/`Text` albo guard na `ol/ul` w `_block_markdown`)
oczekiwane `wrong_heading_levels` to 4, nie 3 — trzeci, izolowany `1. Intentional Torts`
zostaje nagłówkiem, bo nie tworzy serii.

### Runda 4 (commit 43cc043): render list i introduktory

Cel osiągnięty: `wrong_heading_levels` **6 → 3**, błędy **119 → 116**, CER/WER bez
zmian (0,1188 / 0,1603), testy 31/39 bez zmian. W `tables-038ecb4c` zniknęły
wszystkie trzy `## 1. Intentional Torts` / `## 2. Negligence`; w `replay.md` są
teraz liniami listy (`1. Intentional Torts`, `a. Assault`, …), a `FlowReport.headings`
spadło 3 → 1 (został tylko prawdziwy `Issue Spotting Method 1: The Checklist`).

**Regresja: 4 prawdziwe nagłówki zdemotowane** (`HEADING_AUDIT.md`):

| dokument | tekst | label / bbox | dlaczego |
| --- | --- | --- | --- |
| `olmocr_bench/headers_footers-008584de` | `DC Date Accessioned` | `SectionHeader`, `[117,1661,531,1705]`, `<h3>` | `_ROMAN_HEADING` (`^[IVXLCDM]{1,7}\.?\s+`) łapie słowo **DC**; para z „DC Date Available" |
| `olmocr_bench/headers_footers-008584de` | `DC Date Available` | `SectionHeader`, `[117,1824,463,1871]`, `<h3>` | jak wyżej |
| `omni_parse_bench/research-00008-p1-a73dd2` | `D. The Whole Training Process` | `SectionHeader`, `[98,1163,376,1190]`, `<h4>` | litera `D` jako liczba rzymska; para z `IV. EXPERIMENTS` mimo bloków pomiędzy |
| `omni_parse_bench/research-00008-p1-a73dd2` | `IV. EXPERIMENTS` | `SectionHeader`, `[815,734,994,759]`, `<h4>` | jak wyżej + `_next_starts_list` (następny blok zaczyna się literą z kropką) |

Dwie przyczyny (sondy `known_gap_between_numbered_headings` i
`roman_regex_ignores_words`):

1. `flush()` w `_demote_numbered_runs` przy `len(run) < 2` **wraca bez `run.clear()`**,
   więc „seria" nigdy się nie kończy: dowolne dwa numerowane nagłówki gdziekolwiek
   na stronie (nawet z akapitami pomiędzy) tworzą parę. Reguła miała wymagać ≥2
   **kolejnych** bloków.
2. `_ROMAN_HEADING` nie ma granicy słowa — `DC Date Accessioned` dopasowuje jako
   liczbę rzymską `DC`, `D` jako `D.`.

Trzeci, mniejszy efekt: `_next_starts_list` demotuje prawdziwy `IV. EXPERIMENTS`,
bo następny blok zaczyna się od litery z kropką.

Poprawki na rundę 5 (bez OCR): `run.clear()` w gałęzi `len(run) < 2`, granica słowa
w `_ROMAN_HEADING` (np. `^(?=[IVXLCDM]+\.)[IVXLCDM]+\.\s` — wymagać kropki), oraz
zaostrzyć introduktor (np. tylko gdy nagłówek nie jest wersalikami / ma ≤6 słów).
Oczekiwane: `wrong_heading_levels` = 3 bez regresji.

### Runda 5 (commit 7bfac7a): domknięcie regresji

Regresja z rundy 4 **domknięta**: `audit_headings.py` pokazuje już tylko 2 usunięte
nagłówki w `tables-038ecb4c`, oba `1. Intentional Torts` z GT `text_block` (słusznie).
Wróciły wszystkie 4 wcześniej zgubione nagłówki:

| dokument | tekst | status |
| --- | --- | --- |
| `olmocr_bench/headers_footers-008584de` | `DC Date Accessioned` | ✓ wrócił jako nagłówek |
| `olmocr_bench/headers_footers-008584de` | `DC Date Available` | ✓ wrócił |
| `omni_parse_bench/research-00008-p1-a73dd2` | `D. The Whole Training Process` | ✓ wrócił |
| `omni_parse_bench/research-00008-p1-a73dd2` | `IV. EXPERIMENTS` | ✓ wrócił |

Metryki: CER/WER bez zmian (0,1188 / 0,1603), testy 31/39, błędy **117** (fix4: 116,
fix3: 119). `wrong_heading_levels` = **4**, nie 3: został jeden fałszywy nagłówek
`## 2. Negligence` (`SectionHeader`, `bbox [165,1525,323,1562]`). Przyczyna: między
`1. Intentional Torts` a `2. Negligence` stoi lista `a. Assault … f. Conversion`,
więc para nie jest już „kolejna"; `2.` zaczyna nową serię i po nim jest akapit —
zostaje izolowanym tytułem. `_next_starts_list` patrzy tylko w przód, nie w tył.
Sonda `number_after_lettered_list` dokumentuje ten przypadek (1 nagłówek zostaje).

Sondy: **16/16 poprawek, 3/3 regresje czyste, 1/1 ograniczenie potwierdzone**.
`replay.flow.json` raportuje teraz też `demoted` (`FlowReport.demoted`).

Następny krok: rozszerzyć `_demote_numbered_runs` o przypadek „numerowany nagłówek
po liście literowej w tej samej kolumnie" (spojrzeć o jeden blok w tył na
`ListGroup`/`a.`). Oczekiwane: `wrong_heading_levels` 4 → 3, błędy 117 → 116, bez
nowych regresji. Potem `column_order` (script, bez OCR), na końcu `model` (re-OCR).

### Runda 6 (commit 1230a1c): kontynuacja po liście literowej

Reguła `_previous_is_list` jest poprawna, ale **nie trafia w realny układ**:
`2. Negligence` ma `x0 = 165`, a poprzedzająca lista `a. Assault…` ma
`x0 = 212` — `Δx0 = 47 px`, a warunek wymaga `|Δx0| ≤ 25`. Podlista jest po prostu
wcięta, więc `continuation` = False i `2. Negligence` zostaje nagłówkiem.

Skutek: `wrong_heading_levels` = **4** (nie 3), błędy **117** (nie 116), CER/WER
i testy bez zmian. Sonda `number_after_lettered_list` (płaska lista, ten sam x0)
przechodzi; `number_after_indented_list` z realnymi proporcjami (x0 100 vs 147,
`Δ47 px`) dokumentuje lukę: 1 nagłówek zostaje, `demoted = 1`.

Poprawka na rundę 7 (bez OCR): w `_previous_is_list` zastąpić równość x0
warunkiem wcięcia (`0 ≤ list_x0 − heading_x0 ≤ 100`) plus kontrola odstępu
pionowego (`block_y0 − list_y1 ≤ 1,5 × wysokość bloku`). Oczekiwane:
`wrong_heading_levels` 4 → 3, błędy 117 → 116.

Reszta script-side jest już wysuszona: poza tym wcięciem zostały tylko
`column_order` (gazeta) i `model` (stare skany). Plan kolejności czytania:
`bench/COLUMN_ORDER_PLAN.md`.

### Runda 7 (commit 2aa201f): kontynuacja po wciętej liście — domknięte

Cel osiągnięty: `wrong_heading_levels` **4 → 3**, błędy **117 → 116**, CER/WER
i testy bez zmian (0,1188 / 0,1603, 31/39). `2. Negligence` (`SectionHeader`,
`[165,1525,323,1562]`) jest teraz demotowane: poprzedzająca lista
`[212,1234,462,1511]` ma wcięcie `Δx0 = 47 px` (próg 0–100 px) i odstęp
`y = 14 px` (próg `max(2×wysokość, 120)`), więc reguła łapie kontynuację.

`audit_headings.py`: 3 usunięte nagłówki, wszystkie `1. Intentional Torts` /
`2. Negligence` z GT `text_block` — **0 fałszywych**. Nagłówki z rundy 4
(`DC Date Accessioned`, `DC Date Available`, `D. The Whole…`, `IV. EXPERIMENTS`)
nadal są nietknięte. Sondy: **18/18 poprawek, 0/0 ograniczeń, 3/3 regresje czyste**
(`number_after_indented_list` przeszła z ograniczenia na poprawną).

Script-side jest już wysuszony poza `column_order`. Gotowy projekt XY-cut:
`bench/COLUMN_ORDER_PLAN.md`, implementacja referencyjna
`bench/xycut_prototype.py`. Zmierzona walidacja prototypu (te same bloki, bez OCR):

| strona | obecna kolejność | prototyp |
| --- | ---: | ---: |
| `tables-0147a2fc` (gazeta) | 0,8923 (35 inwersji) | **1,0000 (0)** |
| `columns-083a6ecb` | 0,8095 | 0,8095 |
| `furniture-0234340f`, `lists-06bec611`, `tables-038ecb4c` | 1,0 / 1,0 / 0,9286 | bez zmian |

Progi wyprowadzone z danych: `min_gap = max(6 px, 1,5% mediany szerokości bloku)`
(realne przerwy 8–23 px), `coverage = min(span_lewej, span_prawej)/span_węzła ≥ 0,55`,
bloki szersze niż 1,25 × mediana są „spanning" (tytuł przez kolumny, tabela, figura).
Oczekiwane po wdrożeniu: `order_violation` 10 → 0, CER strony 0,465 → ≤0,06,
`extra_text` 26 → ≤18, błędy 116 → ≤101.

### Runda 8 (commit fc40629): XY-cut w `_spatial_order`

Wdrożony port prototypu (`_xy_gaps`, `_xy_cuts`, rekurencja, `min_gap = max(6 px,
1,5% mediany)`, coverage ≥ 0,55, spanning > 1,25 × mediana, glue wg y).

**Wszystkie kryteria zaliczone:**

| kryterium | przed | cel | po |
| --- | ---: | ---: | ---: |
| `order_violation` (gazeta) | 10 | 0 | **0** |
| `order_score` (gazeta) | 0,849 | 1,0 | **1,0** |
| CER strony gazety | 0,4648 | ≤ 0,10 | **0,0192** |
| `extra_text` | 26 | ≤ 18 | **9** |
| błędy łącznie | 116 | ≤ 105 | **79** |
| `column_order` | 10 | ≤ 2 | **0** |
| `columns-083a6ecb` order_score | 1,0 | ≥ 0,8095 | **1,0** |

Zbiorczo: CER **0,1188 → 0,0297** (mediana 0,0482 → 0,0192), WER **0,1603 → 0,0707**,
testy 31/39, błędy **116 → 79**. `missing_content` 34 → 17, `character_errors`
24 → 29 (redystrybucja: linie, które wcześniej nie dały się dopasować przez złą
kolejność, są teraz parowane i liczone jako różnice znakowe, nie braki).

`tables-0147a2fc`: `order_score` 1,0, `pages_reordered: 1`. Pierwsze 10
dopasowanych linii ma rosnące indeksy GT (2, 4, 9, 10, 11, 12, 14, 15, 17, 18) —
**pierwsza inwersja: brak** (30 dopasowanych linii, 0 inwersji).

`columns-083a6ecb`: Surya już podawała kolejność kolumnową, więc `_spatial_order`
zwrócił tę samą sekwencję (`pages_reordered: 0`) — brak regresji, `order_score` 1,0.

Sondy: **21/21 poprawek, 3/3 regresje czyste, 0/0 ograniczeń**; nowe
`xycut_newspaper_regions` (A1,A2,B1,B2,C1 bez przeplatania),
`xycut_two_columns_column_major`, `xycut_single_column_returns_none`.

Zmiana metryki (bench): kolejność czytania dopasowuje **powtórzone linie po
kolejności wystąpień** (wcześniej `setdefault` mapował każdą kopię na pierwszy
indeks GT, więc druga kopia wyglądała jak inwersja). Dlatego historyczne liczby
błędów spadły o 5 (baseline 132 → 127, fix7 116 → 111); CER/WER się nie zmieniły.
Bez tej poprawki `column_order` na fix8 wynosiłby 5 — wszystkie 5 to fałszywe
inwersje powtórzonych `1. Intentional Torts` / `Assault` na `tables-038ecb4c`.

Po tej rundzie zostały błędy `model`: `character_errors` 29 i `missing_content` 17
(dominują stare skany) oraz artefakt segmentacji `joined_paragraphs` 8.

## Pliki

| plik | rola |
| --- | --- |
| `fetch.py` | wybór i pobranie podzbiorów + manifest |
| `run_baseline.py` | OCR przez CLI, fallback direct, obsługa serwera (`--fix` = pełny pipeline z OCR) |
| `_surya_direct.py` | bezpośrednie wywołanie Suryi (fallback) |
| `replay.py` | fix flow bez OCR z `blocks.json` → `replay.md` (**główna pętla**) |
| `_pipeline_fix.py` | pełny pipeline z fix flow i OCR (tylko weryfikacja end-to-end) |
| `compare.py` | delty przed/po → `COMPARISON.md` |
| `audit.py` | dlaczego `extra_text` przetrwało (etykieta, bbox, krawędź, figura GT) |
| `audit_headings.py` | które nagłówki zniknęły między przebiegami i czy słusznie (GT + bbox) |
| `COLUMN_ORDER_PLAN.md` | gotowy projekt XY-cut dla `_spatial_order` (progi, pseudokod, bbox, kryteria) |
| `xycut_prototype.py` | implementacja referencyjna XY-cut + pomiar order_score vs GT (bench-only; port w `flow.py`) |
| `check_fixes.py` | sondy funkcji poprawek (`_strip_special_tokens`, żywa pagina, prompt) |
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
- `replay.py` filtruje syntetyczny blok `TOCPlaceholder` z fix flow — inaczej testy
  `layout_kind` trafiają w placeholder zamiast w treść.
- Liczniki liniowe (`missing_line`, `merged_paragraph`) nie są porównywalne między
  przebiegami, które zmieniają segmentację akapitów. Wiążące są CER/WER, testy
  asercji i audyt treści (`audit.py` sprawdza, czy „brakująca" linia nie jest
  czasem fragmentem scalonej linii).
- Strony > 5 mln pikseli (gazety, skany 300+ DPI) są pomijane w `fetch.py`, a
  renderowane PDF-y przycinane do 2600 px — na CPU inaczej trwa to minuty.
- Port 8080 bywa zajęty przez inne aplikacje; domyślnie bench używa 18080.

# Benchmark comparison — OCR i redakcja (300-stronicowy korpus)

Porównanie wyników dużego benchmarku: **300 stron w trzech 100-stronicowych chunkach** z różnych
zestawów benchmarkowych, osobny przebieg każdego silnika OCR oraz pętla redakcji
**9 silników OCR × 3 wersje redaktora × 5 iteracji**. Surowce w `bench/results/` (lokalne, ignorowane przez git).

## Metoda

- Korpus (`bench/fetch.py --chunks 3 --chunk-pages 100`):
  - `chunk-01-omnidocbench` — 100 stron OmniDocBench,
  - `chunk-02-olmocr_bench` — 100 stron olmOCR-Bench English,
  - `chunk-03-omni_parse_bench` — 63 strony OmniParseBench + 37 stron OmniDocBench.
- OCR: wszystkie 9 silników ma komplet 100 stron na `chunk-02-olmocr_bench`; 5 najszybszych
  silników lokalnych ma dodatkowo pełne 300 stron.
- Redakcja: pełny improvement loop 6 + uzupełnienie Myna OCR (`--mode improvement --correction-scope isolated`) na
  `chunk-02-olmocr_bench`: 9 silników × 3 wersje × 5 iteracji = **135 raportów**, **27 review**,
  **27 osobnych magazynów korekt**. Wersje: v1 LFM3 1.7B, v2 Nanbeige 4.3 3B, v3 DeepSeek V4.1 Flash.
  Pełna historia 6 pętli, uzupełnienie Myna i poprawki po błędach: [`BENCHMARK_REDACTION.md`](BENCHMARK_REDACTION.md).
Prompt rules są teraz dodatkowo oceniane przez realnego redaktora na probe (`--prompt-eval-docs`, domyślnie 5 stron w improvement; w `flow` pętla iteruje prompty i wycofuje pogorszenia; `--prompt-only` izoluje prompty od post_rules) — patrz sekcja Prompt w `BENCHMARK_REDACTION.md`.

## 1. OCR — wszystkie 9 silników na `chunk-02-olmocr_bench` (100 stron)

| silnik OCR | testy zaliczone | skuteczność testów | błędy | s/strona |
| --- | ---: | ---: | ---: | ---: |
| Chandra OCR 2 IQ4_NL (`chandra`) | 373/487 | 76.6% | 145 | 81.54 |
| LightOnOCR 3 Q4_K_M (`lighton`) | 365/487 | 74.9% | 142 | 59.66 |
| Pleias-OCR (`pleias`) | 341/487 | 70.0% | 162 | 3.33 |
| Pleias-OCR-Extended (`pleias-extended`) | 341/487 | 70.0% | 162 | 3.33 |
| OCRia-nano 1.5 (`ocria`) | 326/487 | 66.9% | 189 | 3.77 |
| Surya 2.5 Q8_0 (`surya`) | 326/487 | 66.9% | 392 | 40.73 |
| Myna OCR 1.1.0 (`myna`) | 302/487 | 62.0% | 198 | 1.18 |
| Chrome Lens (`chrome-lens`) | 298/487 | 61.2% | 235 | 1.44 |
| PaddleOCR PP-DocLayoutV4 + PP-OCRv6 (`paddle`) | 222/487 | 45.6% | 276 | 17.04 |

`CER`/`WER` nie są liczone dla olmOCR-Bench (brak tekstu referencyjnego — testy asercji).

### Błędy według kategorii na `chunk-02` (OCR surowy)

| silnik | `test_present_fail` | `test_absent_fail` | `duplicate_block` | `test_order_fail` | `test_table_cell_fail` | `special_token_artefact` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Surya 2.5 Q8_0 (`surya`) | 79 | 56 | 36 | 18 | 8 | 195 |
| LightOnOCR 3 Q4_K_M (`lighton`) | 79 | 10 | 20 | 19 | 14 | 0 |
| Chandra OCR 2 IQ4_NL (`chandra`) | 72 | 9 | 31 | 22 | 11 | 0 |
| Chrome Lens (`chrome-lens`) | 99 | 55 | 46 | 22 | 13 | 0 |
| OCRia-nano 1.5 (`ocria`) | 120 | 7 | 28 | 16 | 18 | 0 |
| PaddleOCR PP-DocLayoutV4 + PP-OCRv6 (`paddle`) | 216 | 4 | 11 | 19 | 26 | 0 |
| Pleias-OCR (`pleias`) | 99 | 7 | 16 | 22 | 18 | 0 |
| Pleias-OCR-Extended (`pleias-extended`) | 99 | 7 | 16 | 22 | 18 | 0 |
| Myna OCR 1.1.0 (`myna`) | 110 | 44 | 13 | 15 | 16 | 0 |

## 2. OCR — pełny korpus 300 stron (5 najszybszych silników lokalnych)

| silnik OCR | strony | CER | mediana CER | WER | testy | błędy | s/strona |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Chrome Lens (`chrome-lens`) | 300 | 0.2815 | 0.1690 | 0.4029 | 814/1602 | 17227 | 1.33 |
| OCRia-nano 1.5 (`ocria`) | 300 | 0.2002 | 0.1115 | 0.3087 | 684/1602 | 8827 | 3.42 |
| Pleias-OCR (`pleias`) | 300 | 0.2097 | 0.1089 | 0.2869 | 705/1602 | 4423 | 3.30 |
| Pleias-OCR-Extended (`pleias-extended`) | 300 | 0.2097 | 0.1089 | 0.2869 | 705/1602 | 4423 | 3.06 |
| Myna OCR 1.1.0 (`myna`) | 300 | 0.2098 | 0.1023 | 0.2952 | 697/1602 | 4261 | 1.15 |

### Rozbicie na chunki (pełne 300 stron)

| silnik | chunk-01 OmniDocBench | chunk-02 olmOCR | chunk-03 OmniParse+OmniDoc |
| --- | --- | --- | --- |
| Chrome Lens (`chrome-lens`) | CER 0.2655, WER 0.3862 | testy 298/487 | CER 0.3250, WER 0.4479, testy 516/1115 |
| OCRia-nano 1.5 (`ocria`) | CER 0.1804, WER 0.2891 | testy 326/487 | CER 0.2538, WER 0.3619, testy 358/1115 |
| Pleias-OCR (`pleias`) | CER 0.1996, WER 0.2803 | testy 341/487 | CER 0.2369, WER 0.3046, testy 364/1115 |
| Pleias-OCR-Extended (`pleias-extended`) | CER 0.1996, WER 0.2803 | testy 341/487 | CER 0.2369, WER 0.3046, testy 364/1115 |
| Myna OCR 1.1.0 (`myna`) | CER 0.1940, WER 0.2806 | testy 302/487 | CER 0.2527, WER 0.3347, testy 395/1115 |

Na pełnym korpusie **Pleias-OCR i Pleias-OCR-Extended** mają najlepszy CER/WER (0,2097 / 0,2869; testy 705/1602),
**OCRia** dobry CER (0,2002) przy 3,42 s/stronę, a **Myna** najszybszy czas (1,15 s/stronę) i medianę CER 0,1023,
przy CER 0,2098 / WER 0,2952 i 697/1602 testów. **Chrome Lens** ma najwięcej testów spośród pełnego korpusu
(814/1602), ale wyższy CER (0,2815). PaddleOCR zatrzymał się na 266/300 pełnego korpusu;
Surya/LightOn/Chandra mają komplet na `chunk-02`.

## 3. Redakcja — 9 silników × 3 wersje × 5 iteracji (`chunk-02`, 100 stron)

Końcowe wyniki pełnej pętli 6 + uzupełnienia Myna OCR (`correction_scope=isolated`, każdy silnik/wersja ma osobny magazyn korekt):

| silnik OCR | OCR surowy testy/błędy | redakcja v1 | redakcja v2 | redakcja v3 |
| --- | ---: | ---: | ---: | ---: |
| Surya 2.5 Q8_0 (`surya`) | 326/487 · 392 bł. | 367/487 · 120 bł. | 367/487 · 120 bł. | 367/487 · 120 bł. |
| LightOnOCR 3 Q4_K_M (`lighton`) | 365/487 · 142 bł. | 365/487 · 122 bł. | 365/487 · 122 bł. | 365/487 · 122 bł. |
| Chandra OCR 2 IQ4_NL (`chandra`) | 373/487 · 145 bł. | 367/487 · 120 bł. | 367/487 · 120 bł. | 367/487 · 120 bł. |
| Chrome Lens (`chrome-lens`) | 298/487 · 235 bł. | 317/487 · 170 bł. | 317/487 · 170 bł. | 317/487 · 170 bł. |
| OCRia-nano 1.5 (`ocria`) | 326/487 · 189 bł. | 326/487 · 161 bł. | 326/487 · 161 bł. | 326/487 · 161 bł. |
| PaddleOCR PP-DocLayoutV4 + PP-OCRv6 (`paddle`) | 222/487 · 276 bł. | 223/487 · 264 bł. | 223/487 · 264 bł. | 223/487 · 264 bł. |
| Pleias-OCR (`pleias`) | 341/487 · 162 bł. | 341/487 · 146 bł. | 341/487 · 146 bł. | 341/487 · 146 bł. |
| Pleias-OCR-Extended (`pleias-extended`) | 341/487 · 162 bł. | 341/487 · 146 bł. | 341/487 · 146 bł. | 341/487 · 146 bł. |
| Myna OCR 1.1.0 (`myna`) | 302/487 · 198 bł. | 308/487 · 179 bł. | 308/487 · 179 bł. | 308/487 · 179 bł. |

### Poprawa błędów: pętla 3 → pętla 6 (v3, 8 silników)

| silnik OCR | pętla 3 testy/błędy | pętla 6 testy/błędy | Δ testy | Δ błędy |
| --- | ---: | ---: | ---: | ---: |
| `chandra` | 367/487 · 139 | 367/487 · 120 | +0 | -19 |
| `chrome-lens` | 307/487 · 222 | 317/487 · 170 | +10 | -52 |
| `lighton` | 365/487 · 142 | 365/487 · 122 | +0 | -20 |
| `ocria` | 326/487 · 175 | 326/487 · 161 | +0 | -14 |
| `paddle` | 222/487 · 275 | 223/487 · 264 | +1 | -11 |
| `pleias` | 341/487 · 161 | 341/487 · 146 | +0 | -15 |
| `pleias-extended` | 341/487 · 161 | 341/487 · 146 | +0 | -15 |
| `surya` | 367/487 · 142 | 367/487 · 120 | +0 | -22 |
| **razem** | **2636/3896 · 1417** | **2647/3896 · 1249** | **+11** | **−168** |

Myna OCR dołączona po pętli 6 (ta sama pętla improvement, 3 wersje): surowy OCR 302/487 · 198 bł.
→ 308/487 · 179 bł. w każdej wersji (+6 testów, −19 błędów; best_iteration=2).
Łącznie z Myną końcowy wynik v3 dla 9 silników to **2955/4383 · 1428 błędów**.

Pętle 1–2 przerwano po błędach JSON (subagenci naprawili lokalny improver i parser); pętla 3
nie poprawiła metryk (regresja `chrome-lens` przez `drop_standalone_page_number` usuwający komórki tabel);
po analizie subagentów dodano metrykę sterującą akceptacją/rollbackiem korekt, tabelo-bezpieczny
`drop_standalone_page_number` oraz silniejszy `dedupe_repeated_lines`. Pętla 4 poprawiła wyniki,
ale miała 1 błąd JSON reviewera; pętla 5 miała 1 błąd JSON Nanbeige; po kolejnych poprawkach
**pętla 6 zakończyła się bez `fallback`/`ERROR`/`Traceback`**.

### Iteracje i review

- Wykonano **135 raportów iteracji** (9 × 3 × 5) i **27 review po 5 przebiegach**
  (`ocr/<engine>/<version>/review/review-i05.json/md`) przez `opencode-go/deepseek-v4.1-flash`.
- Pętla 6 + Myna: **0 linii `fallback`/`ERROR`/`Traceback`**; testy po poprawkach: **535 OK (5 pominiętych)**.

## 4. Korekty — Core / OCR-engine-specific / Redactor-specific

### Core

Opublikowany zestaw: **536 reguł promptu** + **9 reguł post**:

- post: `strip_special_tokens`
- post: `dedupe_repeated_lines`
- post: `drop_standalone_page_number`
- post: `collapse_spaced_punctuation`
- post: `normalize_bullet_markers`
- post: `normalize_typographic_dashes_quotes`
- post: `strip_invisible_control_chars`
- post: `collapse_repeated_spaces_inside_lines`
- post: `join_hyphenated_linebreaks`

Pełna lista: `bench/results/redaction/core/corrections.json`.

### OCR-engine-specific

| silnik | reguły promptu | reguły post |
| --- | ---: | --- |
| `chandra` | 43 | `strip_special_tokens`, `dedupe_repeated_lines`, `drop_standalone_page_number`, `collapse_spaced_punctuation`, `normalize_bullet_markers` |
| `chrome-lens` | 51 | `dedupe_repeated_lines`, `strip_special_tokens`, `drop_standalone_page_number`, `collapse_spaced_punctuation`, `normalize_bullet_markers` |
| `lighton` | 42 | `strip_special_tokens`, `dedupe_repeated_lines`, `drop_standalone_page_number`, `collapse_spaced_punctuation`, `normalize_bullet_markers` |
| `myna` | 41 | `strip_special_tokens`, `dedupe_repeated_lines`, `drop_standalone_page_number`, `collapse_spaced_punctuation`, `normalize_typographic_dashes_quotes`, `strip_invisible_control_chars`, `collapse_repeated_spaces_inside_lines`, `normalize_bullet_markers`, `join_hyphenated_linebreaks` |
| `ocria` | 46 | `dedupe_repeated_lines`, `normalize_bullet_markers`, `collapse_spaced_punctuation`, `drop_standalone_page_number`, `strip_special_tokens` |
| `paddle` | 44 | `strip_special_tokens`, `collapse_spaced_punctuation`, `normalize_bullet_markers`, `dedupe_repeated_lines`, `drop_standalone_page_number` |
| `pleias` | 43 | `collapse_spaced_punctuation`, `normalize_bullet_markers`, `strip_special_tokens`, `dedupe_repeated_lines`, `drop_standalone_page_number` |
| `pleias-extended` | 45 | `strip_special_tokens`, `dedupe_repeated_lines`, `drop_standalone_page_number`, `collapse_spaced_punctuation`, `normalize_bullet_markers` |
| `surya` | 52 | `strip_special_tokens`, `dedupe_repeated_lines`, `drop_standalone_page_number`, `collapse_spaced_punctuation`, `normalize_bullet_markers` |

### Redactor-specific

| wersja | model | reguły promptu | reguły post |
| --- | --- | ---: | --- |
| `v1` | LFM3 1.7B Q4_K_M | 88 | `drop_standalone_page_number`, `collapse_spaced_punctuation`, `normalize_bullet_markers`, `strip_special_tokens`, `dedupe_repeated_lines`, `join_hyphenated_linebreaks`, `normalize_typographic_dashes_quotes`, `strip_invisible_control_chars`, `collapse_repeated_spaces_inside_lines` |
| `v2` | Nanbeige 4.3 3B Q4_K_M | 128 | `dedupe_repeated_lines`, `collapse_spaced_punctuation`, `normalize_bullet_markers`, `drop_standalone_page_number`, `strip_special_tokens`, `collapse_repeated_spaces_inside_lines`, `join_hyphenated_linebreaks`, `strip_invisible_control_chars` |
| `v3` | DeepSeek V4.1 Flash (opencode-go) | 176 | `dedupe_repeated_lines`, `strip_special_tokens`, `drop_standalone_page_number`, `collapse_spaced_punctuation`, `strip_invisible_control_chars`, `collapse_repeated_spaces_inside_lines`, `join_hyphenated_linebreaks`, `normalize_typographic_dashes_quotes`, `normalize_bullet_markers` |

## 5. Porównanie 3 modeli redaktorów — prawdziwy `--mode flow` (próbka)

Pełny `--mode flow` (FlowEditor per strona dla v1/v2, `SubagentFlowEditor` DeepSeek per decyzja dla v3)
jest kosztowny obliczeniowo, więc porównanie modeli redaktorów na chunk-02 wykonano na wspólnej,
deterministycznej próbce 5 stron `chrome-lens` × 5 iteracji (25 przebiegów na wersję):

- strony: `table_tests-0b366ffd`, `long_tiny_text-10e9fa13`, `long_tiny_text-4a29ce44`,
  `old_scans-2c25ea35`, `headers_footers-039618eb`,
- wynik zbiorczy: `bench/results/redaction_flow_sample/SUMMARY.md`,
- każda iteracja: `mode=flow`, `correction_scope=isolated`, brak wspólnego magazynu korekt.

| model redaktora | testy (5 iteracji) | błędy | requesty do modelu / iter. | scalone bloki / iter. | czas / iter. |
| --- | ---: | ---: | ---: | ---: | ---: |
| v1 LFM3 1.7B Q4_K_M | 31/46 (każda iter.) | 19 | 8 | 7 | 3,39 s |
| v2 Nanbeige 4.3 3B Q4_K_M | 31/46 (każda iter.) | 19 | 8 | 4 | 5,02 s |
| v3 DeepSeek V4.1 Flash (subagent) | 31/46 (każda iter.) | 19 | 8 | 5 | 24,60 s |

Na tej próbce wszystkie trzy modele osiągnęły ten sam wynik testów (31/46, 19 błędów), ale
**podejmowały różne decyzje redakcyjne**: liczba scalonych bloków wyniosła 7 (LFM), 4 (Nanbeige)
i 5 (DeepSeek), przy tym samym budżecie 8 requestów na iterację. LFM był najszybszy, DeepSeek
najwolniejszy (osobny proces subagenta na decyzję), co pokazuje różnicę kosztu przy podobnym
wyniku na małej próbce. To jest właściwe porównanie „jak wyniki dają 3 modele redaktorów”;
pełny przebieg wszystkich 100 stron wymaga dłuższego okna obliczeniowego (głównie v3).

## 6. Ograniczenia i pliki

- `CER`/`WER` są puste na `chunk-02` (olmOCR-Bench ma testy asercji, nie tekst referencyjny);
  pełne CER/WER pochodzą z 300-stronicowego korpusu dla 5 silników lokalnych.
- Pełny 300-stronicowy OCR nie został ukończony dla Suryi/LightOn/Chandra (limit czasu inferencji)
  ani PaddleOCR (266/300); wszystkie 9 silników ma komplet `chunk-02`.
- Surowe wyniki: `bench/results/models_chunk2/`, `bench/results/models_full/`,
  `bench/results/redaction/`, archiwalne pętle `bench/results/redaction_loop{3,4,5}_complete/`.
- Podsumowania źródłowe: [`BENCHMARK_OCR.md`](BENCHMARK_OCR.md),
  [`BENCHMARK_REDACTION.md`](BENCHMARK_REDACTION.md), `bench/results/redaction/summary.json`.

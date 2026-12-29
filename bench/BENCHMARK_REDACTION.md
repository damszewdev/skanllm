# Benchmark redakcji — Core / OCR-engine-specific / Redactor-specific

Pełny przebieg improvementu redakcji (pętla 6 + uzupełnienie Myna OCR): **9 silników OCR × 3 wersje × 5 iteracji = 135 raportów**,
**27 review** po każdych 5 przebiegach i **27 osobnych magazynów korekt**
(`ocr/<engine>/<version>/corrections.json`, `correction_scope = isolated`).
Zbiór: `chunk-02-olmocr_bench` (100 stron, ten sam dla każdego silnika i wersji).

## Historia pętli improvementu

1. **Pętla 1** (przerwana po błędach): 3× `IMPROVE fallback ... local improver returned no usable correction rules`.
   Subagenci: poprawa prompt/schema JSON lokalnego redaktora, `build_local_review_prompt`, `obtain_local_review`, filtr placeholderów, retry/recovery.
2. **Pętla 2** (przerwana po błędach): 2× `local improver JSON has no review layer objects`.
   Subagenci: coercion opakowań/partial JSON, naprawa obciętego głównego obiektu w `json_repair.py`.
3. **Pętla 3** (ukończona, 120 raportów): 0 fallbacków, ale metryki bez poprawy (`chrome-lens` regresja 307/222).
4. **Pętla 4** (ukończona przez równoległych subagentów DeepSeek v3 + procesy lokalne):
   metryki poprawione; 1 błąd `reviewer did not return JSON` dla `ocria/v3 i4`.
   Subagenci: naprawa brakującego zamykającego `}` w odpowiedzi reviewera, retry i compact-review.
5. **Pętla 5** (ukończona): 1 błąd `Nanbeige ... nieprawidłowy JSON` dla `pleias/v2 i4`.
   Subagenci: obsługa brakujących wielu zamykających nawiasów, naprawa zagnieżdżonej sekcji `redactor` w `ocr`.
6. **Pętla 6** (ukończona dla 8 silników): **120 raportów, 24 review, 24 magazyny isolated, 0 linii `fallback`/`ERROR`/`Traceback`**.
   Wszystkie 6 pętli testów po poprawkach: **494 testy OK (5 pominiętych)**.
7. **Uzupełnienie Myna OCR** (po dodaniu silnika): dla `myna` uruchomiono tę samą pętlę
   `--mode improvement --correction-scope isolated --iterations 5` na `chunk-02-olmocr_bench`
   (15 nowych raportów, 3 `review-i05` + 12 `improve-i01..04`, 3 magazyny isolated).
   Myna: OCR surowy 302/487 · 198 bł. → redakcja 308/487 · 179 bł. w każdej wersji
   (+6 testów, −19 błędów), 0 linii `fallback`/`ERROR`/`Traceback`.
   Łącznie macierz ma **135 raportów, 27 review, 27 magazynów isolated**; pełny zestaw testów:
   **535 OK (5 pominiętych)**.

## Poprawa błędów redakcji (v3, chunk-02, pętla 6 — 8 silników)

| silnik OCR | loop 3 testy/błędy | loop 6 testy/błędy | Δ testy | Δ błędy |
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

Myna OCR dołączona po pętli 6: surowy OCR 302/487 · 198 bł. → redakcja 308/487 · 179 bł.
w każdej wersji (v1/v2/v3, best_iteration=2; +6 testów, −19 błędów).
Łącznie z Myną końcowy wynik v3 dla 9 silników to **2955/4383 · 1428 błędów**.

## Macierz wyników (końcowa iteracja każdej wersji, 100 stron)

| silnik OCR | wersja | iteracje | strony | testy | błędy |
| --- | --- | ---: | ---: | ---: | ---: |
| chandra | v1 | 5 | 100 | 367/487 | 120 |
| chandra | v2 | 5 | 100 | 367/487 | 120 |
| chandra | v3 | 5 | 100 | 367/487 | 120 |
| chrome-lens | v1 | 5 | 100 | 317/487 | 170 |
| chrome-lens | v2 | 5 | 100 | 317/487 | 170 |
| chrome-lens | v3 | 5 | 100 | 317/487 | 170 |
| lighton | v1 | 5 | 100 | 365/487 | 122 |
| lighton | v2 | 5 | 100 | 365/487 | 122 |
| lighton | v3 | 5 | 100 | 365/487 | 122 |
| myna | v1 | 5 | 100 | 308/487 | 179 |
| myna | v2 | 5 | 100 | 308/487 | 179 |
| myna | v3 | 5 | 100 | 308/487 | 179 |
| ocria | v1 | 5 | 100 | 326/487 | 161 |
| ocria | v2 | 5 | 100 | 326/487 | 161 |
| ocria | v3 | 5 | 100 | 326/487 | 161 |
| paddle | v1 | 5 | 100 | 223/487 | 264 |
| paddle | v2 | 5 | 100 | 223/487 | 264 |
| paddle | v3 | 5 | 100 | 223/487 | 264 |
| pleias | v1 | 5 | 100 | 341/487 | 146 |
| pleias | v2 | 5 | 100 | 341/487 | 146 |
| pleias | v3 | 5 | 100 | 341/487 | 146 |
| pleias-extended | v1 | 5 | 100 | 341/487 | 146 |
| pleias-extended | v2 | 5 | 100 | 341/487 | 146 |
| pleias-extended | v3 | 5 | 100 | 341/487 | 146 |
| surya | v1 | 5 | 100 | 367/487 | 120 |
| surya | v2 | 5 | 100 | 367/487 | 120 |
| surya | v3 | 5 | 100 | 367/487 | 120 |

## Core

Opublikowany zestaw zbiorczy: **536 reguł promptu** + **9 reguł post**:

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

## OCR-engine-specific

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

## Redactor-specific

| wersja | model | reguły promptu | reguły post |
| --- | --- | ---: | --- |
| `v1` | LFM3 1.7B Q4_K_M | 88 | `drop_standalone_page_number`, `collapse_spaced_punctuation`, `normalize_bullet_markers`, `strip_special_tokens`, `dedupe_repeated_lines`, `join_hyphenated_linebreaks`, `normalize_typographic_dashes_quotes`, `strip_invisible_control_chars`, `collapse_repeated_spaces_inside_lines` |
| `v2` | Nanbeige 4.3 3B Q4_K_M | 128 | `dedupe_repeated_lines`, `collapse_spaced_punctuation`, `normalize_bullet_markers`, `drop_standalone_page_number`, `strip_special_tokens`, `collapse_repeated_spaces_inside_lines`, `join_hyphenated_linebreaks`, `strip_invisible_control_chars` |
| `v3` | DeepSeek V4.1 Flash (opencode-go) | 176 | `dedupe_repeated_lines`, `strip_special_tokens`, `drop_standalone_page_number`, `collapse_spaced_punctuation`, `strip_invisible_control_chars`, `collapse_repeated_spaces_inside_lines`, `join_hyphenated_linebreaks`, `normalize_typographic_dashes_quotes`, `normalize_bullet_markers` |

Pełne korekty per `(engine, version)`: `bench/results/redaction/ocr/<engine>/<version>/corrections.json`;
widok zbiorczy: `summary.json` (`per_run_corrections`, `correction_scope=isolated`).

## Porównanie modeli redaktorów w prawdziwym `--mode flow`

Dla właściwego porównania 3 modeli (FlowEditor/SubagentFlowEditor per strona) uruchomiono
`--mode flow --correction-scope isolated --iterations 5` na wspólnej próbce 5 stron
`chrome-lens` (`redaction_flow_sample`): LFM 31/46, 19 bł., 7 scalonych bloków, 3,39 s/iter.;
Nanbeige 31/46, 19 bł., 4 scalone bloki, 5,02 s/iter.; DeepSeek 31/46, 19 bł., 5 scalonych
bloków, 24,60 s/iter. Wszystkie wersje wykonały po 8 requestów modelu na iterację — wyniki
testów były równe na próbce, ale decyzje redakcyjne (scalanie bloków) różniły się.
Pełny opis w [`COMPARISON.md`](COMPARISON.md).

## Ulepszanie promptów redaktora (realny probe)

Od tej wersji benchmark nie przyjmuje już `prompt_rules` "na wiarę" ani nie
ogranicza się do skryptów/post-rules:

- `--mode improvement --prompt-eval-docs N` (domyślnie **5**) wybiera
  deterministyczną, równomiernie rozłożoną próbkę stron na silnik i dla każdej
  propozycji review uruchamia **prawdziwego redaktora** (`FlowEditor` dla
  `v1`/`v2`, `SubagentFlowEditor` dla `v3`) na tym probe. Porównywane są:
  baseline (dotychczasowe `prompt_rules`) vs kandydat przy **tych samych**
  `post_rules`. Reguła promptu jest odrzucana przy pogorszeniu metryk probe,
  a wynik (`correction_acceptance.prompt_evaluation`) trafia do review oraz
  `summary.json`/`SUMMARY.md` (sekcja `Prompt rules — realny probe redaktora`).
  `--prompt-eval-docs 0` wyłącza probe (stary, szybki replay skryptów/post).
- `--mode flow` z modelem redaktora wykonuje teraz `improve` między iteracjami:
  zmienione `prompt_rules` wpływają na kolejną iterację realnego flow, a wynik
  pogorszony względem najlepszego jest wycofywany (`correction_rollback`).
- `--prompt-only` ignoruje propozycje `post_rules` z review, więc można
  optymalizować wyłącznie prompty redaktora, trzymając skrypty edycji stałe.
- Prompt dla review/improvera wymaga reguł strukturalnych dla zadań redaktora
  (`reorder`, `merge`, `image_break`, `list`, `dialogue`, `heading`, `metadata`)
  i zabrania reguł typu "odczytaj brakujący tekst", "usuń/duplikuj tekst" czy
  "popraw interpunkcję", których redaktor i tak nie wykonuje.

Uwaga: opublikowana macierz 135 raportów poniżej została policzona przed
wprowadzeniem probe (stąd w tych historycznych raportach główne metryki to
script+post, a pole `prompt_evaluations` jest puste). Nowe przebiegi zapisują
osobno metryki realnego probe promptów, a `--mode flow --prompt-only` służy do
A/B samych promptów. Przykład smoke na 5 stronach Suryi (`v1`, LFM):
`prompt-only` zmienił decyzje redaktora (`blocks_merged` 5→3), ale testy
pozostały 17/24 i błędy 12→12, więc reguły zostały przyjęte jako
niepogarszające (`improved=false`) — benchmark nie raportuje fałszywej poprawy.

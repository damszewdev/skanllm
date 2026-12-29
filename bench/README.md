# bench — pętla benchmarkowa OCR

Lokalna pętla regresji dla Suryi 2.5 oraz benchmark wszystkich obsługiwanych modeli OCR.
OCR wykonuje się raz, a zmiany poprawek i redaktora mierzy się replayem na zapisanych
blokach — bez serwera, modelu i ponownego OCR.

```
fetch.py --total-pages 100 → corpus/ (kilka benchmarków, ok. 100 stron)
        │
        ├── run_baseline.py → results/<dataset>/<doc>/{ocr.md,blocks.json,run.json}
        │                         └── replay.py → diff.py → classify.py → compare.py
        │
        └── run_models.py → results/models/<model>/<dataset>/<doc>/...
                                 └── diff.py → results/models/<model>/report.{json,md}
                                      └── results/models/SUMMARY.md + summary.json
```

Korpus (`corpus/`) i surowe wyniki (`results/`) są generowane lokalnie i nie trafiają do
repozytorium; w repo zostaje zbiorcze podsumowanie [`COMPARISON.md`](COMPARISON.md).

## Kroki

```bash
# 1. Korpus 100 stron z kilku benchmarków (wagi: OmniDocBench 40, olmOCR 35, OmniParse 25;
#    nadmiar/niedobór jest automatycznie przekierowywany między zbiorami)
.venv/bin/python bench/fetch.py --total-pages 100

# 2. Benchmark każdego obsługiwanego modelu OCR na tych samych stronach.
#    Modele lokalne (PaddleOCR, Pleias-OCR, Pleias-OCR-Extended, OCRia, Myna OCR) ładują się raz na cały korpus;
#    Surya/LightOn uruchamiają serwer Ramalama automatycznie. Brakujące modele są pomijane z powodem.
.venv/bin/python bench/run_models.py --url http://127.0.0.1:18080/v1 --resume
.venv/bin/python bench/run_models.py --models surya,paddle,pleias --resume
#    Chrome Lens (chmura) tylko świadomie:
SKANLLM_PROOF_CLOUD=1 .venv/bin/python bench/run_models.py --models chrome-lens --cloud

# Wynik macierzy: bench/results/models/SUMMARY.md (CER/WER/tests/błędy/czas na stronę)
# oraz pełne raporty bench/results/models/<model>/report.md.

# 3. Klasyczna pętla jednego modelu (Surya) i replay poprawek bez OCR
.venv/bin/python bench/run_baseline.py
.venv/bin/python bench/replay.py

# 4. Metryki 1:1 z ground truth (CER/WER, kolejność, żywa pagina, nagłówki, listy, tabele)
.venv/bin/python bench/diff.py --results-dir bench/results/after-fix \
    --markdown replay.md --blocks replay.blocks.json

# 5. Klasyfikacja błędów według TAXONOMY.md: decyzja script / redactor / model
.venv/bin/python bench/classify.py --top 5
.venv/bin/python bench/audit.py
.venv/bin/python bench/audit_headings.py
.venv/bin/python bench/check_fixes.py

# 6. Porównanie przebiegów (pierwszy jest baseline; ujemne delty = lepiej)
.venv/bin/python bench/compare.py --runs baseline=... fix1=... fix2=...
```

Skrypty: `fetch.py` (korpus), `run_models.py` + `_engine_batch.py` (wszystkie modele OCR),
`run_baseline.py` + `_surya_direct.py` (pojedyncza Surya), `replay.py` (poprawki bez OCR),
`diff.py` (metryki), `classify.py`, `compare.py`, `audit.py`, `audit_headings.py`,
`check_fixes.py`, `redaction_bench.py`, `_common.py`, `_pipeline_fix.py`. Kategorie błędów opisuje [`TAXONOMY.md`](TAXONOMY.md).



## Duży benchmark: 3 × 100 stron + redakcja

```bash
# 1. 300 stron w trzech 100-stronicowych chunkach z różnych źródeł:
#    chunk-01-omnidocbench, chunk-02-olmocr_bench, chunk-03-omni_parse_bench
.venv/bin/python bench/fetch.py --chunks 3 --chunk-pages 100

# 2. Osobny benchmark każdego obsługiwanego silnika OCR na całym korpusie
.venv/bin/python bench/run_models.py --url http://127.0.0.1:18080/v1 --resume
SKANLLM_PROOF_CLOUD=1 .venv/bin/python bench/run_models.py --models chrome-lens --cloud --resume
#    Podsumowanie z gotowych raportów bez ponownego OCR:
.venv/bin/python bench/run_models.py --summary-only

# 3. Redakcja: 3 wersje (v1 LFM, v2 Nanbeige, v3 DeepSeek subagent z opencode-go)
#    × 5 iteracji dla każdego silnika OCR. Po każdych 5 przebiegach mocniejszy
#    model robi review i zapisuje wspólny zestaw korekt + małe snippety.
.venv/bin/python bench/redaction_bench.py --resume --keep-pages
#    Tryb improvement: każda wersja proponuje korekty (LFM/Nanbeige lokalnie,
#    DeepSeek przez opencode-go); skrypty i post_rules są replayowane na całym
#    zbiorze, a prompt_rules są oceniane przez PRAWDZIWEGO redaktora na
#    deterministycznej próbce (--prompt-eval-docs, domyślnie 5 stron; 0 wyłącza).
#    Reguła promptu jest przyjmowana tylko gdy nie pogarsza wyniku probe,
#    a wynik oceny trafia do review i summary (sekcja Prompt rules).
.venv/bin/python bench/redaction_bench.py --mode improvement --correction-scope isolated \
    --out bench/results/redaction --chunks chunk-02-olmocr_bench --prompt-eval-docs 5
#    Wyłącznie prompty (bez zmian post_rules):
.venv/bin/python bench/redaction_bench.py --mode flow --correction-scope isolated \
    --out bench/results/redaction_prompt --versions v1,v2,v3 --iterations 5 \
    --prompt-only --keep-pages
#    PRAWDZIWE rozbicie per redaktor (FlowEditor/SubagentFlowEditor per strona,
#    osobny magazyn korekt per silnik × wersja, 5 niezależnych iteracji):
.venv/bin/python bench/redaction_bench.py --mode flow --correction-scope isolated \
    --out bench/results/redaction_flow --versions v1,v2,v3 --iterations 5 \
    --chunks chunk-02-olmocr_bench --resume --keep-pages
#    Testowy wariant bez modeli/subagenta:
.venv/bin/python bench/redaction_bench.py --out /tmp/redaction-smoke --iterations 1 \
    --engines chrome-lens --versions v1,v2,v3 --review-mode deterministic --no-redactor-model

# Wynik redakcji ma strukturę Core / OCR-engine-specific / Redactor-specific:
#   bench/results/redaction/core/corrections.json
#   bench/results/redaction/ocr/<engine>/{corrections.json,<version>/iteration-01..05,review}
#   bench/results/redaction/ocr/<engine>/<version>/corrections.json   # tryb isolated
#   bench/results/redaction/redactor/<version>/corrections.json
#   bench/results/redaction/{SUMMARY.md,summary.json}
```

`redaction_bench.py` zapisuje w każdej iteracji `report.json` (CER/WER/tests/błędy)
oraz `report.md`; w trybie `flow` z modelem redaktora pętla poprawia też prompty
między iteracjami i wycofuje pogarszające korekty; w trybie `improvement`
prompt rules są oceniane na realnym probe redaktora (`--prompt-eval-docs`), a
`--prompt-only` blokuje zmiany post_rules. Końcowa iteracja z `--keep-pages` zachowuje też strony
(`pages/<dataset>/<doc>/{ocr.md,blocks.json}`). Review zapisuje się w
`review/review-i05.{json,md}`, a korekty są scalane do trzech warstw docelowych:
`core` (wspólne reguły promptu i bezpieczne reguły post), `ocr/<engine>` i
`redactor/<version>`. Recenzent `opencode-go/deepseek-v4.1-flash` jest wołany przez
`opencode run`; przy braku sieci/CLI działa deterministyczny analizator o tym samym
schemacie. W `--correction-scope isolated` korekty są czytane i zapisywane wyłącznie
per `(engine, version)` w `ocr/<engine>/<version>/corrections.json` (bez dziedziczenia
między wersjami/silnikami); globalne pliki `core/`, `ocr/<engine>/`,
`redactor/<version>/` są tylko publikowanym widokiem zbiorczym. W `--mode flow`
`v1`/`v2` wołają `FlowEditor` per strona, a `v3` używa `SubagentFlowEditor`
(`opencode-go/deepseek-v4.1-flash` per decyzja redaktora).


### Rozszerzenia benchmarku

```bash
# równoległy flow: wiele stron per worker i skalujący się serwer lokalny
.venv/bin/python bench/redaction_bench.py --mode flow --correction-scope isolated \
    --flow-workers 4 --out bench/results/redaction_flow --keep-pages
# równoległe silniki w trybie isolated
.venv/bin/python bench/redaction_bench.py --engine-workers 4 --correction-scope isolated \
    --out bench/results/redaction
# porównanie 3 modeli redaktorów (ranking, delty, stabilność, czas, decyzje, diff tekstu)
.venv/bin/python bench/compare_redactors.py --redaction-dir bench/results/redaction \
    --engines all --versions v1,v2,v3 --baseline v1 --out bench/results/redaction/compare_redactors
# deterministyczny holdout/fold split oraz augmentacje odpornościowe
.venv/bin/python bench/robustness.py --mode split --corpus bench/corpus \
    --out bench/results/split.json --seed 1 --fraction 0.1 --folds 5 --fold-index 0
.venv/bin/python bench/robustness.py --mode augment --corpus bench/corpus \
    --out bench/results/corpus_augmented --augment rotate90,grayscale,noise
```

- `redaction_bench.py`: nowe bezpieczne `post_rules` (`normalize_typographic_dashes_quotes`,
  `strip_invisible_control_chars`, `collapse_repeated_spaces_inside_lines`,
  `join_hyphenated_linebreaks`), metryka `prompt_rules_effective`/`metrics_basis`,
  statystyki stabilności iteracji (mean/median/min/max/stddev), `best_iteration`,
  rankingi i delty w `summary.json`.
- `compare_redactors.py`: osobny tool porównujący wersje redaktorów (JSON + Markdown),
  w tym stabilność iteracji, koszt/czas, `flow_totals`, różnice per strona i opcjonalny
  tekstowy diff zapisanych stron.
- `robustness.py`: deterministyczne splity (`--mode split`) i augmentacje obrazów
  (`rotate90/180/270`, `grayscale`, `noise`, `brightness`) do testów odporności OCR/redakcji.
- `diff.py`: `--chunks` filtrowanie, `tests_by_type` per typ testu, rozszerzone statystyki
  błędów/CER/WER i tabela testów według typu w raportach Markdown.


## Wyniki

Aktualne porównanie (33 strony, replay bez ponownego OCR): [`COMPARISON.md`](COMPARISON.md).
OCR raz, potem każda zmiana skryptu/redaktora to replay ~1,5 s. Poprawa jest poprawą tylko
wtedy, gdy spada CER/WER i nie ubywa zaliczonych testów.

Nowy duży przebieg (300-stronicowy korpus, 3 chunki × 100 stron): wyniki OCR wszystkich
9 silników na `chunk-02-olmocr_bench` i pełne 300 stron dla 5 modeli lokalnych są w
[`BENCHMARK_OCR.md`](BENCHMARK_OCR.md), a macierz redakcji
(v1 LFM / v2 Nanbeige / v3 DeepSeek × 5 iteracji × 9 silników OCR) z warstwami
Core / OCR-engine-specific / Redactor-specific w
[`BENCHMARK_REDACTION.md`](BENCHMARK_REDACTION.md).

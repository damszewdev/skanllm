# bench — pętla benchmarkowa OCR

Lokalna pętla regresji dla Suryi 2.5. OCR wykonuje się raz, a zmiany poprawek i redaktora
mierzy się replayem na zapisanych blokach — bez serwera, modelu i ponownego OCR.

```
fetch.py → run_baseline.py → corpus/ + results/<dataset>/<doc>/{ocr.md,blocks.json,run.json}
                                             │
                    zmiana w flow.py / markdown.py / promptach redaktora
                                             ▼
                                  replay.py → {replay.md, replay.blocks.json, replay.flow.json}
                                             ▼
                                  diff.py → classify.py → compare.py / audit.py
```

Korpus (`corpus/`) i surowe wyniki (`results/`) są generowane lokalnie i nie trafiają do
repozytorium; w repo zostaje zbiorcze podsumowanie [`COMPARISON.md`](COMPARISON.md).

## Kroki

```bash
# 1. Mały, deterministyczny korpus (5 stron z każdego zbioru: OmniParseBench, OmniDocBench, olmOCR)
.venv/bin/python bench/fetch.py

# 2. OCR raz (CLI, fallback bezpośredni przez Suryę; serwer Ramalama może wystartować sam)
BENCH_OCR_URL=http://127.0.0.1:18080/v1 .venv/bin/python bench/run_baseline.py

# 3. Replay po zmianie kodu (bez OCR): poprawki + redaktor na zapisanych blokach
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

Skrypty: `fetch.py` (korpus), `run_baseline.py` + `_surya_direct.py` (OCR), `replay.py` (poprawki bez OCR), `diff.py` (metryki), `classify.py`, `compare.py`, `audit.py`, `audit_headings.py`, `check_fixes.py`, `_common.py`, `_pipeline_fix.py`. Kategorie błędów opisuje [`TAXONOMY.md`](TAXONOMY.md).

## Wyniki

Aktualne porównanie (33 strony, replay bez ponownego OCR): [`COMPARISON.md`](COMPARISON.md).
OCR raz, potem każda zmiana skryptu/redaktora to replay ~1,5 s. Poprawa jest poprawą tylko
wtedy, gdy spada CER/WER i nie ubywa zaliczonych testów.

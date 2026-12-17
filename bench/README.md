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
#    Modele lokalne (PaddleOCR, Pleias-OCR, Pleias-OCR-Extended, OCRia) ładują się raz na cały korpus;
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
`check_fixes.py`, `_common.py`, `_pipeline_fix.py`. Kategorie błędów opisuje [`TAXONOMY.md`](TAXONOMY.md).

## Wyniki

Aktualne porównanie (33 strony, replay bez ponownego OCR): [`COMPARISON.md`](COMPARISON.md).
OCR raz, potem każda zmiana skryptu/redaktora to replay ~1,5 s. Poprawa jest poprawą tylko
wtedy, gdy spada CER/WER i nie ubywa zaliczonych testów.

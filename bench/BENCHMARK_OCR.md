# Benchmark OCR — 300-stronicowy korpus w trzech chunkach po 100 stron

Korpus (`bench/corpus`, generowany przez `bench/fetch.py --chunks 3 --chunk-pages 100`) ma
300 stron z trzech źródeł benchmarkowych:

- `chunk-01-omnidocbench` — 100 stron OmniDocBench,
- `chunk-02-olmocr_bench` — 100 stron olmOCR-Bench English,
- `chunk-03-omni_parse_bench` — 63 strony OmniParseBench + 37 stron OmniDocBench
  (OmniParseBench ma mniej niż 100 stron spełniających filtr angielski; brakujące strony
  zostały deterministycznie doładowane z OmniDocBench).

## Porównanie wszystkich 9 silników OCR na `chunk-02-olmocr_bench` (100 stron)

Ta sama próbka 100 stron dla każdego silnika; pełna macierz 9 modeli × 100 stron:

| model | strony | CER | mediana CER | WER | testy | błędy | s/strona |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Surya 2.5 Q8_0 (`surya`) | 100 | — | — | — | 326/487 | 392 | 40.7320 |
| LightOnOCR 3 Q4_K_M (`lighton`) | 100 | — | — | — | 365/487 | 142 | 59.6580 |
| Chandra OCR 2 IQ4_NL (`chandra`) | 100 | — | — | — | 373/487 | 145 | 81.5430 |
| Chrome Lens (`chrome-lens`) | 100 | — | — | — | 298/487 | 235 | 1.4390 |
| OCRia-nano 1.5 (`ocria`) | 100 | — | — | — | 326/487 | 189 | 3.7660 |
| PaddleOCR PP-DocLayoutV4 + PP-OCRv6 (`paddle`) | 100 | — | — | — | 222/487 | 276 | 17.0430 |
| Pleias-OCR (`pleias`) | 100 | — | — | — | 341/487 | 162 | 3.3310 |
| Pleias-OCR-Extended (`pleias-extended`) | 100 | — | — | — | 341/487 | 162 | 3.3330 |
| Myna OCR 1.1.0 (`myna`) | 100 | — | — | — | 302/487 | 198 | 1.1800 |

`CER`/`WER` są puste dla olmOCR-Bench, bo ten zbiór ma asercje `present/absent/order/table`
zamiast pełnego tekstu referencyjnego; dla pełnego korpusu poniżej OmniDocBench dostarcza
CER/WER.

## Pełny korpus 300 stron — ukończone modele lokalne

Pełne 300 stron przeszło pięć najszybszych silników lokalnych (raw OCR w
`bench/results/models/<engine>/`, raporty zbiorcze w `bench/results/models_full/`):

| model | strony | CER | mediana CER | WER | testy | błędy | s/strona |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Chrome Lens (`chrome-lens`) | 300 | 0.2815 | 0.1690 | 0.4029 | 814/1602 | 17227 | 1.3330 |
| OCRia-nano 1.5 (`ocria`) | 300 | 0.2002 | 0.1115 | 0.3087 | 684/1602 | 8827 | 3.4180 |
| Pleias-OCR (`pleias`) | 300 | 0.2097 | 0.1089 | 0.2869 | 705/1602 | 4423 | 3.2980 |
| Pleias-OCR-Extended (`pleias-extended`) | 300 | 0.2097 | 0.1089 | 0.2869 | 705/1602 | 4423 | 3.0640 |
| Myna OCR 1.1.0 (`myna`) | 300 | 0.2098 | 0.1023 | 0.2952 | 697/1602 | 4261 | 1.1510 |

Pozostałe silniki (Surya, LightOnOCR, Chandra) oraz PaddleOCR mają w `bench/results/models/`
wyniki częściowe dla pełnego korpusu i kompletne wyniki dla `chunk-02-olmocr_bench`
powyżej; pełny przebieg 300 stron dla Chandra/LightOn/Surya przekraczał praktyczny czas
jednego uruchomienia (model Chandra generuje do ~3 tys. tokenów na stronę przy ~25–70 t/s).

Pliki źródłowe: `bench/results/models_chunk2/SUMMARY.md`,
`bench/results/models_full/SUMMARY.md`, `bench/results/models/<engine>/report.json`.

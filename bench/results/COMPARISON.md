# Porównanie przebiegów (replay, bez OCR)

**baseline**: `bench/results/report.json` | **after-fix1**: `bench/results/after-fix/report.json` | **after-fix2**: `bench/results/after-fix2/report.json` | **after-fix3**: `bench/results/after-fix3/report.json` | **after-fix4**: `bench/results/after-fix4/report.json` | **after-fix5**: `bench/results/after-fix5/report.json` | **after-fix6**: `bench/results/after-fix6/report.json` | **after-fix7**: `bench/results/after-fix7/report.json` | **after-fix8**: `bench/results/after-fix8/report.json`

## Zbiorczo

| przebieg | CER | Δ CER vs baseline | mediana CER | WER | Δ WER | mediana WER | testy | Δ testy | błędy | Δ błędy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| baseline | 0,1344 | — | 0,0633 | 0,1761 | — | 0,1051 | 30/39 | +0 | 127 | +0 |
| after-fix1 | 0,1188 | -0,0156 | 0,0482 | 0,1603 | -0,0158 | 0,0847 | 31/39 | +1 | 114 | -13 |
| after-fix2 | 0,1188 | -0,0156 | 0,0482 | 0,1603 | -0,0158 | 0,0847 | 31/39 | +1 | 114 | -13 |
| after-fix3 | 0,1188 | -0,0156 | 0,0482 | 0,1603 | -0,0158 | 0,0847 | 31/39 | +1 | 114 | -13 |
| after-fix4 | 0,1188 | -0,0156 | 0,0482 | 0,1603 | -0,0158 | 0,0847 | 31/39 | +1 | 111 | -16 |
| after-fix5 | 0,1188 | -0,0156 | 0,0482 | 0,1603 | -0,0158 | 0,0847 | 31/39 | +1 | 112 | -15 |
| after-fix6 | 0,1188 | -0,0156 | 0,0482 | 0,1603 | -0,0158 | 0,0847 | 31/39 | +1 | 112 | -15 |
| after-fix7 | 0,1188 | -0,0156 | 0,0482 | 0,1603 | -0,0158 | 0,0847 | 31/39 | +1 | 111 | -16 |
| after-fix8 | 0,0297 | -0,1047 | 0,0192 | 0,0707 | -0,1054 | 0,0506 | 31/39 | +1 | 79 | -48 |

## Per dataset

| dataset | CER baseline | WER baseline | testy baseline | błędy baseline | CER after-fix1 | WER after-fix1 | testy after-fix1 | błędy after-fix1 | CER after-fix2 | WER after-fix2 | testy after-fix2 | błędy after-fix2 | CER after-fix3 | WER after-fix3 | testy after-fix3 | błędy after-fix3 | CER after-fix4 | WER after-fix4 | testy after-fix4 | błędy after-fix4 | CER after-fix5 | WER after-fix5 | testy after-fix5 | błędy after-fix5 | CER after-fix6 | WER after-fix6 | testy after-fix6 | błędy after-fix6 | CER after-fix7 | WER after-fix7 | testy after-fix7 | błędy after-fix7 | CER after-fix8 | WER after-fix8 | testy after-fix8 | błędy after-fix8 | Δ CER after-fix8 | Δ testy after-fix8 | Δ błędy after-fix8 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| olmocr_bench | — | — | 11/19 | 13 | — | — | 12/19 | 8 | — | — | 12/19 | 8 | — | — | 12/19 | 8 | — | — | 12/19 | 8 | — | — | 12/19 | 8 | — | — | 12/19 | 8 | — | — | 12/19 | 8 | — | — | 12/19 | 8 | — | +1 | -5 |
| omni_parse_bench | — | — | 19/20 | 2 | — | — | 19/20 | 1 | — | — | 19/20 | 1 | — | — | 19/20 | 1 | — | — | 19/20 | 1 | — | — | 19/20 | 1 | — | — | 19/20 | 1 | — | — | 19/20 | 1 | — | — | 19/20 | 1 | — | +0 | -1 |
| omnidocbench | 0,1344 | 0,1761 | — | 112 | 0,1188 | 0,1603 | — | 105 | 0,1188 | 0,1603 | — | 105 | 0,1188 | 0,1603 | — | 105 | 0,1188 | 0,1603 | — | 102 | 0,1188 | 0,1603 | — | 103 | 0,1188 | 0,1603 | — | 103 | 0,1188 | 0,1603 | — | 102 | 0,0297 | 0,0707 | — | 70 | -0,1047 | — | -42 |

## Kategorie błędów

| kategoria | baseline | after-fix1 | after-fix2 | after-fix3 | after-fix4 | after-fix5 | after-fix6 | after-fix7 | after-fix8 | Δ after-fix8 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `extra_text` | 41 | 26 | 26 | 26 | 26 | 26 | 26 | 26 | 9 | -32 |
| `running_header_in_body` | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | -1 |
| `wrong_heading_levels` | 6 | 6 | 6 | 6 | 3 | 4 | 4 | 3 | 3 | -3 |
| `column_order` | 5 | 5 | 5 | 5 | 5 | 5 | 5 | 5 | 0 | -5 |
| `joined_paragraphs` | 4 | 8 | 8 | 8 | 8 | 8 | 8 | 8 | 8 | +4 |
| `missing_content` | 30 | 34 | 34 | 34 | 34 | 34 | 34 | 34 | 17 | -13 |
| `special_token_artefacts` | 5 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | -5 |
| `character_errors` | 23 | 24 | 24 | 24 | 24 | 24 | 24 | 24 | 29 | +6 |
| `spacing_in_numbers_hyphens` | 3 | 3 | 3 | 3 | 3 | 3 | 3 | 3 | 5 | +2 |
| `lost_lists_tables` | 4 | 4 | 4 | 4 | 4 | 4 | 4 | 4 | 4 | +0 |
| `duplicated_blocks` | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | +0 |
| `split_sentences` | 3 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | -1 |

## Decyzje

| decyzja | baseline | after-fix1 | after-fix2 | after-fix3 | after-fix4 | after-fix5 | after-fix6 | after-fix7 | after-fix8 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `model` | 56 | 61 | 61 | 61 | 61 | 61 | 61 | 61 | 49 |
| `redactor` | 45 | 36 | 36 | 36 | 33 | 34 | 34 | 33 | 12 |
| `script` | 26 | 17 | 17 | 17 | 17 | 17 | 17 | 17 | 18 |

## Strony zmienione: baseline → after-fix8

| strona | CER przed | CER po | Δ CER | błędy przed | błędy po | Δ |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| olmocr_bench/headers_footers-008584de | — | — | — | 6 | 1 | -5 |
| omni_parse_bench/education-00030-p1-56961e | — | — | — | 1 | 0 | -1 |
| omnidocbench/columns-083a6ecb | 0,0277 | 0,0148 | -0,0129 | 12 | 10 | -2 |
| omnidocbench/furniture-0234340f | 0,1012 | 0,0482 | -0,0530 | 9 | 5 | -4 |
| omnidocbench/lists-06bec611 | 0,0633 | 0,0613 | -0,0020 | 6 | 5 | -1 |
| omnidocbench/tables-0147a2fc | 0,4684 | 0,0192 | -0,4492 | 69 | 40 | -29 |
| omnidocbench/tables-038ecb4c | 0,0115 | 0,0051 | -0,0064 | 16 | 10 | -6 |

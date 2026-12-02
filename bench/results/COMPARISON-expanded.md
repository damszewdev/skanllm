# Porównanie przebiegów (replay, bez OCR)

**baseline**: `bench/results/baseline-expanded/report.json` | **release-0.4.6**: `bench/results/release-0.4.6/report.json` | **fix-r1**: `bench/results/fix-r1/report.json` | **fix-r3**: `bench/results/fix-r3/report.json` | **fix-r5**: `bench/results/fix-r5/report.json`

## Zbiorczo

| przebieg | CER | Δ CER vs baseline | mediana CER | WER | Δ WER | mediana WER | testy | Δ testy | błędy | Δ błędy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| baseline | 0,0917 | — | 0,0553 | 0,1426 | — | 0,1069 | 77/91 | +0 | 512 | +0 |
| release-0.4.6 | 0,0786 | -0,0131 | 0,0504 | 0,1317 | -0,0109 | 0,1128 | 76/91 | -1 | 457 | -55 |
| fix-r1 | 0,0445 | -0,0472 | 0,0203 | 0,0960 | -0,0466 | 0,0677 | 78/91 | +1 | 434 | -78 |
| fix-r3 | 0,0438 | -0,0479 | 0,0203 | 0,0941 | -0,0485 | 0,0677 | 78/91 | +1 | 431 | -81 |
| fix-r5 | 0,0414 | -0,0503 | 0,0203 | 0,0899 | -0,0527 | 0,0639 | 78/91 | +1 | 429 | -83 |

## Per dataset

| dataset | CER baseline | WER baseline | testy baseline | błędy baseline | CER release-0.4.6 | WER release-0.4.6 | testy release-0.4.6 | błędy release-0.4.6 | CER fix-r1 | WER fix-r1 | testy fix-r1 | błędy fix-r1 | CER fix-r3 | WER fix-r3 | testy fix-r3 | błędy fix-r3 | CER fix-r5 | WER fix-r5 | testy fix-r5 | błędy fix-r5 | Δ CER fix-r5 | Δ testy fix-r5 | Δ błędy fix-r5 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| olmocr_bench | — | — | 11/19 | 13 | — | — | 12/19 | 8 | — | — | 12/19 | 8 | — | — | 12/19 | 8 | — | — | 12/19 | 8 | — | +1 | -5 |
| omni_parse_bench | — | — | 66/72 | 11 | — | — | 64/72 | 12 | — | — | 66/72 | 10 | — | — | 66/72 | 10 | — | — | 66/72 | 10 | — | +0 | -1 |
| omnidocbench | 0,0917 | 0,1426 | — | 488 | 0,0786 | 0,1317 | — | 437 | 0,0445 | 0,0960 | — | 416 | 0,0438 | 0,0941 | — | 413 | 0,0414 | 0,0899 | — | 411 | -0,0503 | — | -77 |

## Kategorie błędów

| kategoria | baseline | release-0.4.6 | fix-r1 | fix-r3 | fix-r5 | Δ fix-r5 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `extra_text` | 107 | 65 | 50 | 50 | 49 | -58 |
| `running_header_in_body` | 2 | 1 | 1 | 1 | 1 | -1 |
| `wrong_heading_levels` | 32 | 31 | 31 | 31 | 31 | -1 |
| `column_order` | 17 | 14 | 7 | 7 | 7 | -10 |
| `joined_paragraphs` | 9 | 17 | 18 | 18 | 18 | +9 |
| `missing_content` | 163 | 177 | 162 | 161 | 160 | -3 |
| `special_token_artefacts` | 5 | 0 | 0 | 0 | 0 | -5 |
| `character_errors` | 92 | 83 | 94 | 92 | 92 | +0 |
| `duplicated_blocks` | 40 | 31 | 33 | 33 | 33 | -7 |
| `spacing_in_numbers_hyphens` | 24 | 23 | 25 | 25 | 25 | +1 |
| `lost_lists_tables` | 8 | 8 | 8 | 8 | 8 | +0 |
| `split_sentences` | 13 | 7 | 5 | 5 | 5 | -8 |

## Decyzje

| decyzja | baseline | release-0.4.6 | fix-r1 | fix-r3 | fix-r5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `model` | 261 | 266 | 262 | 259 | 258 |
| `redactor` | 125 | 89 | 75 | 75 | 74 |
| `script` | 126 | 102 | 97 | 97 | 97 |

## Strony zmienione: baseline → fix-r5

| strona | CER przed | CER po | Δ CER | błędy przed | błędy po | Δ |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| olmocr_bench/headers_footers-008584de | — | — | — | 6 | 1 | -5 |
| omni_parse_bench/education-00030-p1-56961e | — | — | — | 1 | 0 | -1 |
| omnidocbench/columns-083a6ecb | 0,0277 | 0,0148 | -0,0129 | 12 | 10 | -2 |
| omnidocbench/columns-08bb6768 | 0,0656 | 0,0482 | -0,0174 | 21 | 23 | +2 |
| omnidocbench/columns-0c1e187e | 0,1187 | 0,1056 | -0,0131 | 97 | 78 | -19 |
| omnidocbench/furniture-0234340f | 0,1012 | 0,0482 | -0,0530 | 9 | 5 | -4 |
| omnidocbench/furniture-02bb42e4 | 0,0203 | 0,0022 | -0,0181 | 15 | 9 | -6 |
| omnidocbench/furniture-04a6f4d4 | 0,0251 | 0,0000 | -0,0251 | 3 | 0 | -3 |
| omnidocbench/furniture-0724ae62 | 0,0260 | 0,0041 | -0,0219 | 138 | 143 | +5 |
| omnidocbench/lists-06bec611 | 0,0633 | 0,0613 | -0,0020 | 6 | 5 | -1 |
| omnidocbench/lists-bcb4fc95 | 0,1514 | 0,1453 | -0,0061 | 57 | 47 | -10 |
| omnidocbench/lists-c5973770 | 0,0309 | 0,0061 | -0,0248 | 5 | 3 | -2 |
| omnidocbench/tables-0147a2fc | 0,4684 | 0,0196 | -0,4488 | 69 | 40 | -29 |
| omnidocbench/tables-038ecb4c | 0,0115 | 0,0051 | -0,0064 | 16 | 10 | -6 |
| omnidocbench/tables-04c10e83 | 0,1259 | 0,0975 | -0,0284 | 10 | 10 | +0 |
| omnidocbench/tables-0a7ddeaf | 0,0474 | 0,0210 | -0,0264 | 30 | 28 | -2 |

# Porównanie przed/po (fix flow)

**CER**: 0,1344 → 0,1188 (-0,0156)  ·  mediana 0,0633 → 0,0482

**WER**: 0,1761 → 0,1603 (-0,0158)

**Błędy**: 132 → 119 (-13)

## Per dataset

| dataset | CER przed | CER po | Δ CER | WER przed | WER po | Δ WER | testy przed | testy po | błędy przed | błędy po | Δ błędów |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| olmocr_bench | — | — | — | — | — | — | 11/19 | 12/19 | 13 | 8 | -5 |
| omni_parse_bench | — | — | — | — | — | — | 19/20 | 19/20 | 2 | 1 | -1 |
| omnidocbench | 0,1344 | 0,1188 | -0,0156 | 0,1761 | 0,1603 | -0,0158 | — | — | 117 | 110 | -7 |

## Kategorie błędów

| kategoria | przed | po | Δ |
| --- | ---: | ---: | ---: |
| `character_errors` | 23 | 24 | +1 |
| `extra_text` | 41 | 26 | -15 |
| `joined_paragraphs` | 4 | 8 | +4 |
| `missing_content` | 30 | 34 | +4 |
| `running_header_in_body` | 1 | 0 | -1 |
| `special_token_artefacts` | 5 | 0 | -5 |
| `split_sentences` | 3 | 2 | -1 |

## Decyzje

| decyzja | przed | po | Δ |
| --- | ---: | ---: | ---: |
| `model` | 56 | 61 | +5 |
| `redactor` | 45 | 36 | -9 |
| `script` | 31 | 22 | -9 |

## Strony ze zmianą

| strona | CER przed | CER po | Δ CER | błędy przed | błędy po | Δ |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| olmocr_bench/headers_footers-008584de | — | — | — | 6 | 1 | -5 |
| omni_parse_bench/education-00030-p1-56961e | — | — | — | 1 | 0 | -1 |
| omnidocbench/columns-083a6ecb | 0,0277 | 0,0148 | -0,0129 | 12 | 10 | -2 |
| omnidocbench/furniture-0234340f | 0,1012 | 0,0482 | -0,0530 | 9 | 5 | -4 |
| omnidocbench/lists-06bec611 | 0,0633 | 0,0613 | -0,0020 | 6 | 5 | -1 |
| omnidocbench/tables-0147a2fc | 0,4684 | 0,4648 | -0,0036 | 69 | 72 | +3 |
| omnidocbench/tables-038ecb4c | 0,0115 | 0,0051 | -0,0064 | 21 | 18 | -3 |

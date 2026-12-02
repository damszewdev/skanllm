# Baseline OCR — raport zbiorczy

Model: `datalab-to/surya-ocr-2.5-gguf`  ·  dokumentów: 15  ·  ze złotym tekstem: 5

**CER**: 0.1344 (mediana 0.0633)  ·  **WER**: 0.1761 (mediana 0.1051)

| dataset | strony | CER | WER | testy | błędy |
| --- | ---: | ---: | ---: | ---: | ---: |
| olmocr_bench | 5 | — | — | 3/19 | 21 |
| omni_parse_bench | 5 | — | — | 7/20 | 12 |
| omnidocbench | 5 | 0.1344 | 0.1761 | — | 136 |

| strona | CER | WER | kolejność | testy | błędy |
| --- | ---: | ---: | ---: | ---: | ---: |
| olmocr_bench/headers_footers-008584de | None | None | None | 2/2 | 5 |
| olmocr_bench/long_tiny_text-038895cc | None | None | None | 0/3 | 3 |
| olmocr_bench/multi_column-005b7d31 | None | None | None | 0/3 | 3 |
| olmocr_bench/old_scans-018b12d7 | None | None | None | 0/6 | 6 |
| olmocr_bench/table_tests-02f6a9dc | None | None | None | 1/5 | 4 |
| omni_parse_bench/education-00030-p1-56961e | None | None | None | 2/2 | 2 |
| omni_parse_bench/finance-00050-p1-4859fc | None | None | None | 3/6 | 1 |
| omni_parse_bench/legal-00029-p1-d1dbe7 | None | None | None | 1/4 | 3 |
| omni_parse_bench/operations-00008-p1-5b7e15 | None | None | None | 1/6 | 5 |
| omni_parse_bench/research-00008-p1-a73dd2 | None | None | None | 0/2 | 1 |
| omnidocbench/columns-083a6ecb | 0.0277 | 0.0991 | 1.0 | 0/0 | 17 |
| omnidocbench/furniture-0234340f | 0.1012 | 0.1051 | 1.0 | 0/0 | 15 |
| omnidocbench/lists-06bec611 | 0.0633 | 0.1466 | 1.0 | 0/0 | 8 |
| omnidocbench/tables-0147a2fc | 0.4684 | 0.4932 | 0.8487 | 0/0 | 75 |
| omnidocbench/tables-038ecb4c | 0.0115 | 0.0364 | 0.8571 | 0/0 | 21 |

## Błędy według rodzaju

- `extra_line`: 41
- `char_diff`: 26
- `missing_line`: 24
- `merged_paragraph`: 13
- `test_present_fail`: 11
- `test_order_fail`: 11
- `split_sentence`: 11
- `order_violation`: 10
- `special_token_artefact`: 5
- `test_table_cell_fail`: 4
- `heading_missing`: 4
- `heading_false`: 4
- `duplicate_block`: 3
- `table_content_missing`: 2

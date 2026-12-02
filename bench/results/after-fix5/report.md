# Baseline OCR — raport zbiorczy

Model: `datalab-to/surya-ocr-2.5-gguf`  ·  dokumentów: 15  ·  ze złotym tekstem: 5

**CER**: 0.1188 (mediana 0.0482)  ·  **WER**: 0.1603 (mediana 0.0847)

| dataset | strony | CER | WER | testy | błędy |
| --- | ---: | ---: | ---: | ---: | ---: |
| olmocr_bench | 5 | — | — | 12/19 | 8 |
| omni_parse_bench | 5 | — | — | 19/20 | 1 |
| omnidocbench | 5 | 0.1188 | 0.1603 | — | 108 |

| strona | CER | WER | kolejność | testy | błędy |
| --- | ---: | ---: | ---: | ---: | ---: |
| olmocr_bench/headers_footers-008584de | None | None | None | 2/2 | 1 |
| olmocr_bench/long_tiny_text-038895cc | None | None | None | 3/3 | 0 |
| olmocr_bench/multi_column-005b7d31 | None | None | None | 3/3 | 0 |
| olmocr_bench/old_scans-018b12d7 | None | None | None | 0/6 | 6 |
| olmocr_bench/table_tests-02f6a9dc | None | None | None | 4/5 | 1 |
| omni_parse_bench/education-00030-p1-56961e | None | None | None | 2/2 | 0 |
| omni_parse_bench/finance-00050-p1-4859fc | None | None | None | 5/6 | 1 |
| omni_parse_bench/legal-00029-p1-d1dbe7 | None | None | None | 4/4 | 0 |
| omni_parse_bench/operations-00008-p1-5b7e15 | None | None | None | 6/6 | 0 |
| omni_parse_bench/research-00008-p1-a73dd2 | None | None | None | 2/2 | 0 |
| omnidocbench/columns-083a6ecb | 0.0148 | 0.0847 | 1.0 | 0/0 | 10 |
| omnidocbench/furniture-0234340f | 0.0482 | 0.0506 | 1.0 | 0/0 | 5 |
| omnidocbench/lists-06bec611 | 0.0613 | 0.1429 | 1.0 | 0/0 | 5 |
| omnidocbench/tables-0147a2fc | 0.4648 | 0.4907 | 0.8161 | 0/0 | 72 |
| omnidocbench/tables-038ecb4c | 0.0051 | 0.0326 | 0.8571 | 0/0 | 16 |

## Błędy według rodzaju

- `missing_line`: 28
- `char_diff`: 27
- `extra_line`: 26
- `order_violation`: 10
- `merged_paragraph`: 8
- `test_present_fail`: 6
- `heading_missing`: 3
- `duplicate_block`: 2
- `split_sentence`: 2
- `table_content_missing`: 2
- `test_table_cell_fail`: 1
- `test_layout_kind_fail`: 1
- `heading_false`: 1

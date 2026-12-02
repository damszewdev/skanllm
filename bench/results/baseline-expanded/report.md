# Baseline OCR — raport zbiorczy

Model: `datalab-to/surya-ocr-2.5-gguf`  ·  dokumentów: 33  ·  ze złotym tekstem: 14

**CER**: 0.0917 (mediana 0.0553)  ·  **WER**: 0.1426 (mediana 0.1069)

| dataset | strony | CER | WER | testy | błędy |
| --- | ---: | ---: | ---: | ---: | ---: |
| olmocr_bench | 5 | — | — | 11/19 | 13 |
| omni_parse_bench | 14 | — | — | 66/72 | 11 |
| omnidocbench | 14 | 0.0917 | 0.1426 | — | 488 |

| strona | CER | WER | kolejność | testy | błędy |
| --- | ---: | ---: | ---: | ---: | ---: |
| olmocr_bench/headers_footers-008584de | None | None | None | 1/2 | 6 |
| olmocr_bench/long_tiny_text-038895cc | None | None | None | 3/3 | 0 |
| olmocr_bench/multi_column-005b7d31 | None | None | None | 3/3 | 0 |
| olmocr_bench/old_scans-018b12d7 | None | None | None | 0/6 | 6 |
| olmocr_bench/table_tests-02f6a9dc | None | None | None | 4/5 | 1 |
| omni_parse_bench/education-00030-p1-56961e | None | None | None | 2/2 | 1 |
| omni_parse_bench/education-00048-p1-6b625e | None | None | None | 2/3 | 3 |
| omni_parse_bench/education-00076-p1-37db2e | None | None | None | 5/6 | 1 |
| omni_parse_bench/finance-00050-p1-4859fc | None | None | None | 5/6 | 1 |
| omni_parse_bench/finance-00081-p1-e69793 | None | None | None | 6/7 | 1 |
| omni_parse_bench/legal-00029-p1-d1dbe7 | None | None | None | 4/4 | 0 |
| omni_parse_bench/legal-00041-p1-37dd62 | None | None | None | 8/10 | 2 |
| omni_parse_bench/legal-00074-p1-caee55 | None | None | None | 7/7 | 2 |
| omni_parse_bench/operations-00008-p1-5b7e15 | None | None | None | 6/6 | 0 |
| omni_parse_bench/operations-00023-p1-cfe119 | None | None | None | 6/6 | 0 |
| omni_parse_bench/operations-00056-p1-9f3c5d | None | None | None | 5/5 | 0 |
| omni_parse_bench/research-00008-p1-a73dd2 | None | None | None | 2/2 | 0 |
| omni_parse_bench/research-00097-p1-d8c524 | None | None | None | 6/6 | 0 |
| omni_parse_bench/research-00099-p1-cc3e00 | None | None | None | 2/2 | 0 |
| omnidocbench/columns-083a6ecb | 0.0277 | 0.0991 | 1.0 | 0/0 | 12 |
| omnidocbench/columns-08bb6768 | 0.0656 | 0.1087 | 1.0 | 0/0 | 21 |
| omnidocbench/columns-0c1e187e | 0.1187 | 0.2121 | 0.9565 | 0/0 | 97 |
| omnidocbench/furniture-0234340f | 0.1012 | 0.1051 | 1.0 | 0/0 | 9 |
| omnidocbench/furniture-02bb42e4 | 0.0203 | 0.0514 | 1.0 | 0/0 | 15 |
| omnidocbench/furniture-04a6f4d4 | 0.0251 | 0.0287 | 1.0 | 0/0 | 3 |
| omnidocbench/furniture-0724ae62 | 0.026 | 0.028 | 1.0 | 0/0 | 138 |
| omnidocbench/lists-06bec611 | 0.0633 | 0.1466 | 1.0 | 0/0 | 6 |
| omnidocbench/lists-bcb4fc95 | 0.1514 | 0.1595 | 0.8462 | 0/0 | 57 |
| omnidocbench/lists-c5973770 | 0.0309 | 0.0339 | 1.0 | 0/0 | 5 |
| omnidocbench/tables-0147a2fc | 0.4684 | 0.4932 | 0.8487 | 0/0 | 69 |
| omnidocbench/tables-038ecb4c | 0.0115 | 0.0364 | 1.0 | 0/0 | 16 |
| omnidocbench/tables-04c10e83 | 0.1259 | 0.3561 | 1.0 | 0/0 | 10 |
| omnidocbench/tables-0a7ddeaf | 0.0474 | 0.1374 | 1.0 | 0/0 | 30 |

## Błędy według rodzaju

- `missing_line`: 156
- `char_diff`: 116
- `extra_line`: 107
- `duplicate_block`: 40
- `heading_missing`: 27
- `order_violation`: 15
- `split_sentence`: 13
- `merged_paragraph`: 9
- `test_present_fail`: 7
- `special_token_artefact`: 5
- `table_content_missing`: 5
- `heading_false`: 4
- `test_layout_kind_fail`: 3
- `test_order_fail`: 2
- `test_absent_fail`: 1
- `test_table_cell_fail`: 1
- `running_header_in_body`: 1

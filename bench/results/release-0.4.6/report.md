# Baseline OCR — raport zbiorczy

Model: `datalab-to/surya-ocr-2.5-gguf`  ·  dokumentów: 33  ·  ze złotym tekstem: 14

**CER**: 0.0786 (mediana 0.0504)  ·  **WER**: 0.1317 (mediana 0.1128)

| dataset | strony | CER | WER | testy | błędy |
| --- | ---: | ---: | ---: | ---: | ---: |
| olmocr_bench | 5 | — | — | 12/19 | 8 |
| omni_parse_bench | 14 | — | — | 64/72 | 12 |
| omnidocbench | 14 | 0.0786 | 0.1317 | — | 437 |

| strona | CER | WER | kolejność | testy | błędy |
| --- | ---: | ---: | ---: | ---: | ---: |
| olmocr_bench/headers_footers-008584de | None | None | None | 2/2 | 1 |
| olmocr_bench/long_tiny_text-038895cc | None | None | None | 3/3 | 0 |
| olmocr_bench/multi_column-005b7d31 | None | None | None | 3/3 | 0 |
| olmocr_bench/old_scans-018b12d7 | None | None | None | 0/6 | 6 |
| olmocr_bench/table_tests-02f6a9dc | None | None | None | 4/5 | 1 |
| omni_parse_bench/education-00030-p1-56961e | None | None | None | 2/2 | 0 |
| omni_parse_bench/education-00048-p1-6b625e | None | None | None | 0/3 | 5 |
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
| omnidocbench/columns-083a6ecb | 0.0148 | 0.0847 | 1.0 | 0/0 | 10 |
| omnidocbench/columns-08bb6768 | 0.0918 | 0.1618 | 1.0 | 0/0 | 28 |
| omnidocbench/columns-0c1e187e | 0.1056 | 0.1947 | 0.96 | 0/0 | 78 |
| omnidocbench/furniture-0234340f | 0.0482 | 0.0506 | 1.0 | 0/0 | 5 |
| omnidocbench/furniture-02bb42e4 | 0.1292 | 0.152 | 1.0 | 0/0 | 10 |
| omnidocbench/furniture-04a6f4d4 | 0.0 | 0.0 | 1.0 | 0/0 | 0 |
| omnidocbench/furniture-0724ae62 | 0.0041 | 0.0073 | 1.0 | 0/0 | 143 |
| omnidocbench/lists-06bec611 | 0.0613 | 0.1429 | 1.0 | 0/0 | 5 |
| omnidocbench/lists-bcb4fc95 | 0.4641 | 0.4943 | 0.8333 | 0/0 | 68 |
| omnidocbench/lists-c5973770 | 0.0061 | 0.0102 | 1.0 | 0/0 | 3 |
| omnidocbench/tables-0147a2fc | 0.0192 | 0.0428 | 1.0 | 0/0 | 40 |
| omnidocbench/tables-038ecb4c | 0.0051 | 0.0326 | 1.0 | 0/0 | 10 |
| omnidocbench/tables-04c10e83 | 0.0975 | 0.3284 | 1.0 | 0/0 | 10 |
| omnidocbench/tables-0a7ddeaf | 0.0527 | 0.141 | 1.0 | 0/0 | 27 |

## Błędy według rodzaju

- `missing_line`: 170
- `char_diff`: 106
- `extra_line`: 65
- `duplicate_block`: 31
- `heading_missing`: 28
- `merged_paragraph`: 17
- `order_violation`: 10
- `test_present_fail`: 7
- `split_sentence`: 7
- `table_content_missing`: 5
- `test_order_fail`: 4
- `test_layout_kind_fail`: 3
- `heading_false`: 2
- `test_table_cell_fail`: 1
- `running_header_in_body`: 1

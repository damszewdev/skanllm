# Benchmark comparison — expanded corpus

Method: **15 -> 33 pages**, OCR once into `bench/results/<dataset>/<doc>/{ocr.md,blocks.json}`,
then every post-processing change measured by `bench/replay.py` over the saved blocks.
No page was re-OCR'd for a script change. Raw OCR baseline:
`bench/results/baseline-expanded/`. Historical 15-page comparison is preserved in
`COMPARISON-15pages.md`; its numbers are not directly comparable because the corpus changed.

## Releases

| release / fix set | pages | CER | median CER | WER | median WER | tests | errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Raw OCR baseline | 33 | 0.0917 | 0.0553 | 0.1426 | 0.1069 | 77/91 | 512 |
| 0.4.6 post-processing | 33 | 0.0786 | 0.0504 | 0.1317 | 0.1128 | 76/91 | 457 |
| 0.4.6 + round 1 (XY-cut guard) | 33 | 0.0445 | 0.0203 | 0.0960 | 0.0677 | 78/91 | 434 |
| 0.4.6 + rounds 1–3 (list guards) | 33 | 0.0438 | 0.0203 | 0.0941 | 0.0677 | 78/91 | 431 |
| 0.4.6 + rounds 1–5 (math/list preservation) | 33 | **0.0414** | **0.0203** | **0.0899** | **0.0639** | **78/91** | **429** |

The 0.4.6 release lowers CER against raw OCR but loses one assertion test and
raises median WER. The expanded corpus exposed three regressions on pages that
were not in the 15-page set; rounds 1–5 remove them.

## Per dataset

| dataset | docs | raw CER | 0.4.6 CER | final CER | raw tests | 0.4.6 tests | final tests | raw errors | 0.4.6 errors | final errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| OmniParseBench | 14 | — | — | — | 66/72 | 64/72 | 66/72 | 11 | 12 | 10 |
| OmniDocBench | 14 | 0.0917 | 0.0786 | 0.0414 | — | — | — | 488 | 437 | 411 |
| olmOCR-Bench English | 5 | — | — | — | 11/19 | 12/19 | 12/19 | 13 | 8 | 8 |

## Error categories

| category | raw OCR | 0.4.6 | round 1 | rounds 1–3 | rounds 1–5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `extra_text` | 107 | 65 | 50 | 50 | 49 |
| `missing_content` | 163 | 177 | 162 | 161 | 160 |
| `character_errors` | 92 | 83 | 94 | 92 | 92 |
| `column_order` | 17 | 14 | 7 | 7 | 7 |
| `wrong_heading_levels` | 32 | 31 | 31 | 31 | 31 |
| `joined_paragraphs` | 9 | 17 | 18 | 18 | 18 |
| `special_token_artefacts` | 5 | 0 | 0 | 0 | 0 |
| `lost_lists_tables` | 8 | 8 | 8 | 8 | 8 |
| `duplicated_blocks` | 40 | 31 | 33 | 33 | 33 |
| `split_sentences` | 13 | 7 | 5 | 5 | 5 |
| `running_header_in_body` | 2 | 1 | 1 | 1 | 1 |
| `spacing_in_numbers_hyphens` | 24 | 23 | 25 | 25 | 25 |

What each category counts:

- **`extra_text`** — an OCR line or block with no counterpart in the ground truth:
  running headers, footers, page numbers, watermarks, figure labels, or invented
  text. Counted as `extra_line`.
- **`missing_content`** — a ground-truth line or a required test string that is
  absent from the output (`missing_line`, `test_present_fail`, `ocr_empty`).
  Mostly recognition loss; a rule cannot recover it.
- **`character_errors`** — a paired ground-truth/OCR line differs in characters
  beyond diacritics and spacing (`char_diff` with `char_kind=character`).
- **`column_order`** — matched ground-truth lines appear out of order
  (`order_violation`, `test_order_fail`). Typical of multi-column pages read
  across columns instead of down each column.
- **`wrong_heading_levels`** — a ground-truth title has no heading, a false
  heading appears, a heading level is skipped, or a `layout_kind` test fails
  (`heading_missing`, `heading_false`, `heading_level_jump`,
  `test_layout_kind_fail`).
- **`joined_paragraphs`** — two or more ground-truth paragraphs are merged into
  one OCR line (`merged_paragraph`). The content is usually still present; the
  line segmentation changed.
- **`special_token_artefacts`** — a Surya special token such as
  `<|Section-Header|>` is left in the text.
- **`lost_lists_tables`** — a list or table block is missing, table-cell coverage
  is below 70%, or a row is malformed (`lost_list`, `lost_table`,
  `table_content_missing`, `malformed_table`, `test_table_cell_fail`).
- **`duplicated_blocks`** — the same line appears more often than in the ground
  truth (`duplicate_block`), for example a running header captured twice.
- **`split_sentences`** — one ground-truth sentence is broken into two OCR lines
  (`split_sentence`).
- **`running_header_in_body`** — a page header, footer or page number appears in
  the body text (`running_header_in_body`, `test_absent_fail`).
- **`spacing_in_numbers_hyphens`** — a paired line differs only in whitespace or
  hyphens (`char_diff` with `char_kind=spacing`), for example
  `( Cicindela highlandensis )`.

## Pages that changed most

| page | raw CER | 0.4.6 CER | final CER | note |
| --- | ---: | ---: | ---: | --- |
| `omnidocbench/tables-0147a2fc` | 0.4684 | 0.0192 | 0.0196 | newspaper XY-cut; the 0.0004 is noise |
| `omnidocbench/lists-bcb4fc95` | 0.1514 | 0.4641 | 0.1453 | 0.4.6 interleaved main column and sidebar |
| `omnidocbench/furniture-02bb42e4` | 0.0203 | 0.1292 | 0.0022 | 0.4.6 chose a row cut over the column gutter |
| `omnidocbench/columns-08bb6768` | 0.0656 | 0.0918 | 0.0482 | numbered-list rewrite dropped inline math |
| `omnidocbench/columns-0c1e187e` | 0.1187 | 0.1056 | 0.1056 | order fix only |
| `omnidocbench/furniture-0234340f` | 0.1012 | 0.0482 | 0.0482 | page-furniture removal |
| `omnidocbench/furniture-04a6f4d4` | 0.0251 | 0.0000 | 0.0000 | clean after furniture removal |
| `omnidocbench/tables-0a7ddeaf` | 0.0474 | 0.0527 | 0.0210 | order guard recovered the page |

No page has a final CER above its raw-OCR CER. Two pages have more counted
errors than raw OCR despite a lower CER: `columns-08bb6768` (21 -> 23) and
`furniture-0724ae62` (138 -> 143). Both are line-segmentation effects: merged or
re-split lines change the line counters while character error falls. CER/WER and
the assertion tests are the binding metrics.

## What changed in the pipeline

- `flow.py`: XY-cut spanning threshold, column-cut priority, and a
  column-switch/upward-travel guard before accepting a spatial reorder.
- `flow.py`: explicit numbered lists are no longer unlisted as dialogue without
  a speech marker; math-bearing blocks are not rewritten as Markdown lists.
- `markdown.py`: numbered `style="list-style-type: none"` lists stay grouped;
  `<math>` survives the list normalization round trip; lists in different
  columns are not merged into one nested list.

## Tests

`QT_QPA_PLATFORM=offscreen PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest
discover -s tests -q`: **209 tests, OK**.

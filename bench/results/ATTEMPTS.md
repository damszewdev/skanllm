# Expanded-corpus attempts

Branch: `bench/expanded-corpus`. All measurements are replay-based: OCR was run
once per page, then `bench/replay.py` rebuilt the document from the saved
`blocks.json`. No document was re-OCR'd for a script change.

## Corpus

- Before: 15 pages (5 OmniParseBench, 5 OmniDocBench, 5 olmOCR-Bench English).
- After: 33 pages (14 OmniParseBench, 14 OmniDocBench, 5 olmOCR-Bench English).
- `bench/fetch.py --pages 10` produced 25 pages because `fetch_olmocr()` takes
  at most one page per category (5 categories). The OmniParseBench and
  OmniDocBench sets were then extended with `--pages 14` to reach 33 pages.
  Selection stayed deterministic (SHA1 of the source name).
- OCR: only the 18 new documents were run, with
  `bench/run_baseline.py --engine direct` against
  `http://127.0.0.1:18080/v1`. The 15 existing documents were reused byte for
  byte. `--engine direct` writes both `ocr.md` and `blocks.json` in one pass;
  the CLI path would have needed a second OCR pass for blocks.

## Baselines

| run | pages | CER | median CER | WER | median WER | tests | errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| raw OCR, expanded (`baseline-expanded`) | 33 | 0.0917 | 0.0553 | 0.1426 | 0.1069 | 77/91 | 512 |
| 0.4.6 post-processing (`release-0.4.6`) | 33 | 0.0786 | 0.0504 | 0.1317 | 0.1128 | 76/91 | 457 |

The release lowers CER but loses one assertion test and raises median WER.
On the newly added pages it regresses badly:

| page | raw CER | 0.4.6 CER | cause |
| --- | ---: | ---: | --- |
| `omnidocbench/lists-bcb4fc95` | 0.1514 | 0.4641 | XY-cut interleaved a wide main column with a narrow sidebar |
| `omnidocbench/furniture-02bb42e4` | 0.0203 | 0.1292 | a horizontal cut beat the real column gutter |
| `omnidocbench/columns-08bb6768` | 0.0656 | 0.0918 | numbered list normalization dropped inline math |

## Round 1 — `fix-r1` (XY-cut guard)

Changed `flow.py`:

- A block is treated as spanning only when it is wider than
  `max(1.25 * median block width, 0.6 * page width)`. A narrow sidebar no
  longer makes the main column look like a full-width figure.
- Column (`x`) cuts get a 1.15 priority over horizontal (`y`) cuts.
- Before applying a spatial order, compare column switches and total upward
  travel of the current and proposed orders. Apply XY-cut only when it reduces
  column switching, or keeps switching equal and travels less upwards.

Result: CER 0.0786 -> 0.0445, median 0.0504 -> 0.0203, WER 0.1317 -> 0.0960,
tests 76 -> 78/91, errors 457 -> 434. The three regressed pages recovered
(0.1453, 0.0022, 0.0918). Newspaper page `tables-0147a2fc` stayed at 0.0196
(release 0.0192, raw 0.4684); that 0.0004 is noise, not a claim of improvement.

## Round 2 — `fix-r2` (list markers, no metric change)

Changed `markdown.py`: an `<ol style="list-style-type: none">` whose items start
with real numbers now stays one list, with the hard-coded markers removed,
instead of being unwrapped into separate `<p>` tags. Inline `<math>` survives
because the list is not rebuilt from Markdown.

No metric change on its own. It is a prerequisite for round 3: the old unwrap
was what fed numbered items into the lossy Markdown list rebuild.

## Round 3 — `fix-r3` (numbered lists are not dialogue)

Changed `flow.py`: `_dialogue_list()` no longer unlists an explicit numbered
list just because one item ends with a question mark or a full stop. It now
requires an explicit speech marker (leading dash, dialogue attribution, quote)
before turning a numbered list into paragraphs.

Result: CER 0.0445 -> 0.0438, WER 0.0960 -> 0.0941, errors 434 -> 431.
`columns-08bb6768` improved from 0.0918 to 0.0826.

## Round 4 — `fix-r4` (math guard, no metric change)

Changed `flow.py`: `_plain_list_lines()` refuses to rewrite a block that
contains `<math>`. Markdownify drops MathML, so a list rewrite would silently
delete formulas.

No metric change on this corpus. Kept as a guard for the next round and for
math-heavy documents in general.

## Round 5 — `fix-r5` (preserve math, do not merge lists across columns)

Changed `markdown.py`:

- `normalize_list_html()` protects `<math>` nodes with placeholders across the
  Markdown round trip and restores them in the resulting list.
- `normalize_block_lists()` no longer merges consecutive list blocks whose left
  edges differ by more than `max(60 px, 15% of page width)`. A list in the next
  column is a separate list, not an indented sublist.

Result: CER 0.0438 -> 0.0414, WER 0.0941 -> 0.0899, errors 431 -> 429.
`columns-08bb6768` improved from 0.0826 to 0.0482 (raw 0.0656).

## Rejected or deferred

- **Always applying XY-cut** (the 0.4.6 behaviour): rejected, it caused the
  three regressions above. The guard is what makes the newspaper fix safe.
- **Stronger x-cut priority alone**: rejected in isolation; it would have
  changed the newspaper's region order. The column-switch/travel guard is the
  part that decides when a spatial order is actually better.
- **Keeping `<br>` inside a heading** to preserve title/subtitle lines:
  considered for `columns-08bb6768`, not applied. CER normalizes whitespace, so
  the metric is neutral, and the global `<br>` -> space rule is what joins
  broken body lines. A heading-specific rule would need more evidence.
- **Joining a numbered list that continues in the next column**: deferred.
  `columns-08bb6768` now keeps the continuation as a separate
  `<ol start="3">` with math intact; merging it would need a semantic decision
  about whether the columns belong to one list.
- **Re-OCR for `model` errors**: out of scope. `character_errors` and
  `missing_content` dominate the remaining errors and are recognition errors,
  not script decisions.
- **`fix-r2` / `fix-r4` alone**: kept as documented no-op prerequisites rather
  than folded silently into another round.

## Tests

`QT_QPA_PLATFORM=offscreen PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest
discover -s tests -q` with `PYTHONPATH` pointing at the worktree packages:
**209 tests, OK**.

New tests:

- `tests/test_flow.py::test_sidebar_page_keeps_existing_column_order`
- `tests/test_flow.py::test_numbered_list_with_question_is_not_dialogue`
- `tests/test_markdown.py::test_list_rewrite_keeps_inline_math`
- `tests/test_markdown.py::test_explicit_numbered_list_keeps_markers_out_but_stays_grouped`
- `tests/test_markdown.py::test_lists_in_separate_columns_are_not_merged`

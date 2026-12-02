# Klasyfikacja błędów baseline'u

Model: `datalab-to/surya-ocr-2.5-gguf`  ·  stron: 33  ·  błędów: 512

Taksonomia i zasady decyzji: `bench/TAXONOMY.md`.

## Decyzje

| decyzja | błędów | co to znaczy |
| --- | ---: | --- |
| `model` | 261 | błąd rozpoznania — reguła tego nie odzyska |
| `script` | 126 | reguła deterministyczna w pipeline |
| `redactor` | 125 | potrzebny osąd redaktora / Fix flow |

## Kategorie

| kategoria | błędów | decyzja | przykład |
| --- | ---: | --- | --- |
| `missing_content` | 163 | model: 163 | fears they may not be well treated This Mission is transmitted to  Ros |
| `extra_text` | 107 | redactor: 86, script: 21 | 69430 |
| `character_errors` | 92 | model: 92 | Recently, the Service's Alabama Ecological Services Field Office learn |
| `duplicated_blocks` | 40 | script: 40 | Tuesday, May 15, 2012 - 13:23 |
| `wrong_heading_levels` | 32 | redactor: 32 | text: 89,000 |
| `spacing_in_numbers_hyphens` | 24 | script: 24 | Highlands Tiger Beetle ( Cicindela highlandensis ) |
| `column_order` | 17 | script: 12, redactor: 5 | (6) He spent much time working in a garage workshop. → ( ) — ( ) — ( ) |
| `split_sentences` | 13 | script: 13 | AGENCY: Postal Regulatory Commission. ⏎ ACTION: Notice. |
| `joined_paragraphs` | 9 | script: 9 | As a result of the Service's 2011 multidistrict litigation settlement  |
| `lost_lists_tables` | 8 | model: 6, redactor: 2 | 4 |
| `special_token_artefacts` | 5 | script: 5 | <\|Section-Header\|> |
| `running_header_in_body` | 2 | script: 2 | Published on The Embryo Project Encyclopedia (https://embryo.asu.edu) |

## Per dataset

| dataset | kategorie |
| --- | --- |
| olmocr_bench | missing_content: 6, special_token_artefacts: 4, duplicated_blocks: 1, running_header_in_body: 1, lost_lists_tables: 1 |
| omni_parse_bench | duplicated_blocks: 4, column_order: 2, lost_lists_tables: 2, special_token_artefacts: 1, missing_content: 1, wrong_heading_levels: 1 |
| omnidocbench | missing_content: 156, extra_text: 107, character_errors: 92, duplicated_blocks: 35, wrong_heading_levels: 31, spacing_in_numbers_hyphens: 24, column_order: 15, split_sentences: 13, joined_paragraphs: 9, lost_lists_tables: 5, running_header_in_body: 1 |

## Top 8 błędów

1. **missing_content** → `model` (olmocr_bench/old_scans-018b12d7, waga 3)  
   - present: tekst nie znaleziony
   - GT: `fears they may not be well treated
This Mission is transmitted to 
Rosa, who will make inquiry`
   - uwaga: asercja tekstu nie przeszła — treść nie została odczytana
2. **extra_text** → `script` (omnidocbench/columns-083a6ecb, waga 1)  
   - linia OCR bez odpowiednika w GT (najbliższa 0.01)
   - OCR: `69430`
   - uwaga: numer strony — usuwany przy krawędzi
3. **character_errors** → `model` (omnidocbench/columns-083a6ecb, waga 1)  
   - różnica znakowa (podobieństwo 0.98)
   - GT: `Recently. the Service's Alabama Ecological Services Field Office learned that a specimen at the Museum of Comparative Zoology in Boston, Massachusetts, identified by T_A. Conrad as A. melanoides is no`
   - OCR: `Recently, the Service's Alabama Ecological Services Field Office learned that a specimen at the Museum of Comparative Zoology in Boston, Massachusetts, identified by T.A. Conrad as A. melanoides is no`
4. **duplicated_blocks** → `script` (olmocr_bench/headers_footers-008584de, waga 2)  
   - linia powtórzona 2×
   - OCR: `Tuesday, May 15, 2012 - 13:23`
5. **wrong_heading_levels** → `redactor` (omni_parse_bench/legal-00041-p1-37dd62, waga 2)  
   - layout_kind: blok 'Table' zamiast 'text'
   - GT: `text: 89,000`
   - uwaga: wymaga decyzji, czy linia jest nagłówkiem, czy akapitem
6. **spacing_in_numbers_hyphens** → `script` (omnidocbench/columns-083a6ecb, waga 1)  
   - różnica tylko w spacjach/łącznikach (podobieństwo 0.98)
   - GT: `Highlands Tiger Beetle (Cicindela highlandensis)`
   - OCR: `Highlands Tiger Beetle ( Cicindela highlandensis )`
7. **column_order** → `script` (omni_parse_bench/education-00076-p1-37db2e, waga 3)  
   - order: kolejność: before=238, after=-1
   - GT: `(6) He spent much time working in a garage workshop. → ( ) — ( ) — ( ) — ( ) — ( ) — ( ) — ( )`
8. **split_sentences** → `script` (omnidocbench/columns-0c1e187e, waga 1)  
   - zdanie GT rozbite na dwie linie OCR
   - GT: `AGENCY: Postal Regulatory Commission. ACTION: Notice.`
   - OCR: `AGENCY: Postal Regulatory Commission. ⏎ ACTION: Notice.`

## Co dalej

1. `script`: dopisz regułę w Fix flow, dodaj test jednostkowy na tej stronie, re-run benchmarku.
2. `redactor`: opisz instrukcję redaktora (kiedy linia jest nagłówkiem, żywą paginą, listą) i sprawdź na tej samej stronie.
3. `model`: zmień parametry rozpoznania (`--image-min-tokens`, DPI, chunkowanie) albo zaakceptuj stratę; reguła tu nic nie da.


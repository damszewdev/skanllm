# Klasyfikacja błędów baseline'u

Model: `datalab-to/surya-ocr-2.5-gguf`  ·  stron: 33  ·  błędów: 429

Taksonomia i zasady decyzji: `bench/TAXONOMY.md`.

## Decyzje

| decyzja | błędów | co to znaczy |
| --- | ---: | --- |
| `model` | 258 | błąd rozpoznania — reguła tego nie odzyska |
| `script` | 97 | reguła deterministyczna w pipeline |
| `redactor` | 74 | potrzebny osąd redaktora / Fix flow |

## Kategorie

| kategoria | błędów | decyzja | przykład |
| --- | ---: | --- | --- |
| `missing_content` | 160 | model: 160 | fears they may not be well treated This Mission is transmitted to  Ros |
| `character_errors` | 92 | model: 92 | Recently, the Service's Alabama Ecological Services Field Office learn |
| `extra_text` | 49 | redactor: 41, script: 8 | A-3 Find all real polynomials of degree for which there exist real num |
| `duplicated_blocks` | 33 | script: 33 | Tuesday, May 15, 2012 - 13:23 |
| `wrong_heading_levels` | 31 | redactor: 31 | text: 89,000 |
| `spacing_in_numbers_hyphens` | 25 | script: 25 | Highlands Tiger Beetle ( Cicindela highlandensis ) |
| `joined_paragraphs` | 18 | script: 18 | As a result of the Service's 2011 multidistrict litigation settlement  |
| `lost_lists_tables` | 8 | model: 6, redactor: 2 | 4 |
| `column_order` | 7 | script: 7 | (6) He spent much time working in a garage workshop. → ( ) — ( ) — ( ) |
| `split_sentences` | 5 | script: 5 | Introduction ⏎ In accordance with 39 U.S.C. 3642 and 39 CFR 3020.30 et |
| `running_header_in_body` | 1 | script: 1 | THE PROCESS OF RESEARCH |

## Per dataset

| dataset | kategorie |
| --- | --- |
| olmocr_bench | missing_content: 6, duplicated_blocks: 1, lost_lists_tables: 1 |
| omni_parse_bench | duplicated_blocks: 4, column_order: 2, lost_lists_tables: 2, missing_content: 1, wrong_heading_levels: 1 |
| omnidocbench | missing_content: 153, character_errors: 92, extra_text: 49, wrong_heading_levels: 30, duplicated_blocks: 28, spacing_in_numbers_hyphens: 25, joined_paragraphs: 18, column_order: 5, split_sentences: 5, lost_lists_tables: 5, running_header_in_body: 1 |

## Top 5 błędów

1. **missing_content** → `model` (olmocr_bench/old_scans-018b12d7, waga 3)  
   - present: tekst nie znaleziony
   - GT: `fears they may not be well treated
This Mission is transmitted to 
Rosa, who will make inquiry`
   - uwaga: asercja tekstu nie przeszła — treść nie została odczytana
2. **character_errors** → `model` (omnidocbench/columns-083a6ecb, waga 1)  
   - różnica znakowa (podobieństwo 0.98)
   - GT: `Recently. the Service's Alabama Ecological Services Field Office learned that a specimen at the Museum of Comparative Zoology in Boston, Massachusetts, identified by T_A. Conrad as A. melanoides is no`
   - OCR: `Recently, the Service's Alabama Ecological Services Field Office learned that a specimen at the Museum of Comparative Zoology in Boston, Massachusetts, identified by T.A. Conrad as A. melanoides is no`
3. **extra_text** → `redactor` (omnidocbench/columns-08bb6768, waga 1)  
   - linia OCR bez odpowiednika w GT (najbliższa 0.71)
   - OCR: `A-3 Find all real polynomials of degree for which there exist real numbers such that`
   - uwaga: nadmiarowa treść: etykieta grafiki albo halucynacja — potrzebny osąd
4. **duplicated_blocks** → `script` (olmocr_bench/headers_footers-008584de, waga 2)  
   - linia powtórzona 2×
   - OCR: `Tuesday, May 15, 2012 - 13:23`
5. **wrong_heading_levels** → `redactor` (omni_parse_bench/legal-00041-p1-37dd62, waga 2)  
   - layout_kind: blok 'Table' zamiast 'text'
   - GT: `text: 89,000`
   - uwaga: wymaga decyzji, czy linia jest nagłówkiem, czy akapitem

## Co dalej

1. `script`: dopisz regułę w Fix flow, dodaj test jednostkowy na tej stronie, re-run benchmarku.
2. `redactor`: opisz instrukcję redaktora (kiedy linia jest nagłówkiem, żywą paginą, listą) i sprawdź na tej samej stronie.
3. `model`: zmień parametry rozpoznania (`--image-min-tokens`, DPI, chunkowanie) albo zaakceptuj stratę; reguła tu nic nie da.


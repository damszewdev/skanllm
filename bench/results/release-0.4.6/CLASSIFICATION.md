# Klasyfikacja błędów baseline'u

Model: `datalab-to/surya-ocr-2.5-gguf`  ·  stron: 33  ·  błędów: 457

Taksonomia i zasady decyzji: `bench/TAXONOMY.md`.

## Decyzje

| decyzja | błędów | co to znaczy |
| --- | ---: | --- |
| `model` | 266 | błąd rozpoznania — reguła tego nie odzyska |
| `script` | 102 | reguła deterministyczna w pipeline |
| `redactor` | 89 | potrzebny osąd redaktora / Fix flow |

## Kategorie

| kategoria | błędów | decyzja | przykład |
| --- | ---: | --- | --- |
| `missing_content` | 177 | model: 177 | fears they may not be well treated This Mission is transmitted to  Ros |
| `character_errors` | 83 | model: 83 | Recently, the Service's Alabama Ecological Services Field Office learn |
| `extra_text` | 65 | redactor: 56, script: 9 | A-3 Find all real polynomials of degree for which there exist real num |
| `duplicated_blocks` | 31 | script: 31 | Tuesday, May 15, 2012 - 13:23 |
| `wrong_heading_levels` | 31 | redactor: 31 | text: 89,000 |
| `spacing_in_numbers_hyphens` | 23 | script: 23 | Highlands Tiger Beetle ( Cicindela highlandensis ) |
| `joined_paragraphs` | 17 | script: 17 | As a result of the Service's 2011 multidistrict litigation settlement  |
| `column_order` | 14 | script: 14 | What can you see in the pictures? What are → from Beijing within four  |
| `lost_lists_tables` | 8 | model: 6, redactor: 2 | 4 |
| `split_sentences` | 7 | script: 7 | Introduction ⏎ In accordance with 39 U.S.C. 3642 and 39 CFR 3020.30 et |
| `running_header_in_body` | 1 | script: 1 | THE PROCESS OF RESEARCH |

## Per dataset

| dataset | kategorie |
| --- | --- |
| olmocr_bench | missing_content: 6, duplicated_blocks: 1, lost_lists_tables: 1 |
| omni_parse_bench | duplicated_blocks: 4, column_order: 4, lost_lists_tables: 2, missing_content: 1, wrong_heading_levels: 1 |
| omnidocbench | missing_content: 170, character_errors: 83, extra_text: 65, wrong_heading_levels: 30, duplicated_blocks: 26, spacing_in_numbers_hyphens: 23, joined_paragraphs: 17, column_order: 10, split_sentences: 7, lost_lists_tables: 5, running_header_in_body: 1 |

## Top 8 błędów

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
6. **spacing_in_numbers_hyphens** → `script` (omnidocbench/columns-083a6ecb, waga 1)  
   - różnica tylko w spacjach/łącznikach (podobieństwo 0.98)
   - GT: `Highlands Tiger Beetle (Cicindela highlandensis)`
   - OCR: `Highlands Tiger Beetle ( Cicindela highlandensis )`
7. **joined_paragraphs** → `script` (omnidocbench/columns-083a6ecb, waga 2)  
   - dwa akapity GT sklejone w jedną linię OCR
   - GT: `As a result of the Service's 2011 multidistrict litigation settlement with the Center for Biological Diversity and WildEarth Guardians, the Service is required to submit a proposed listing rule or a n`
   - OCR: `As a result of the Service's 2011 multidistrict litigation settlement with the Center for Biological Diversity and WildEarth Guardians, the Service is required to submit a proposed listing rule or a n`
8. **column_order** → `script` (omni_parse_bench/education-00048-p1-6b625e, waga 3)  
   - order: kolejność: before=769, after=154
   - GT: `What can you see in the pictures? What are → from Beijing within four hours? How can you`

## Co dalej

1. `script`: dopisz regułę w Fix flow, dodaj test jednostkowy na tej stronie, re-run benchmarku.
2. `redactor`: opisz instrukcję redaktora (kiedy linia jest nagłówkiem, żywą paginą, listą) i sprawdź na tej samej stronie.
3. `model`: zmień parametry rozpoznania (`--image-min-tokens`, DPI, chunkowanie) albo zaakceptuj stratę; reguła tu nic nie da.


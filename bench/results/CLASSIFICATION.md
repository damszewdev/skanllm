# Klasyfikacja błędów baseline'u

Model: `datalab-to/surya-ocr-2.5-gguf`  ·  stron: 15  ·  błędów: 132

Taksonomia i zasady decyzji: `bench/TAXONOMY.md`.

## Decyzje

| decyzja | błędów | co to znaczy |
| --- | ---: | --- |
| `model` | 56 | błąd rozpoznania — reguła tego nie odzyska |
| `redactor` | 45 | potrzebny osąd redaktora / Fix flow |
| `script` | 31 | reguła deterministyczna w pipeline |

## Kategorie

| kategoria | błędów | decyzja | przykład |
| --- | ---: | --- | --- |
| `extra_text` | 41 | redactor: 33, script: 8 | 69430 |
| `missing_content` | 30 | model: 30 | fears they may not be well treated This Mission is transmitted to  Ros |
| `character_errors` | 23 | model: 23 | Recently, the Service's Alabama Ecological Services Field Office learn |
| `column_order` | 10 | redactor: 5, script: 5 | Telegraph boss thought sale would go quicker |
| `wrong_heading_levels` | 6 | redactor: 6 | Emma Taggart |
| `special_token_artefacts` | 5 | script: 5 | <\|Section-Header\|> |
| `lost_lists_tables` | 4 | model: 3, redactor: 1 | 4 |
| `joined_paragraphs` | 4 | script: 4 | As a result of the Service's 2011 multidistrict litigation settlement  |
| `spacing_in_numbers_hyphens` | 3 | script: 3 | Highlands Tiger Beetle ( Cicindela highlandensis ) |
| `split_sentences` | 3 | script: 3 | James Hurley ⏎ The chief executive of Telegraph Media Group has sought |
| `duplicated_blocks` | 2 | script: 2 | Tuesday, May 15, 2012 - 13:23 |
| `running_header_in_body` | 1 | script: 1 | Published on The Embryo Project Encyclopedia (https://embryo.asu.edu) |

## Per dataset

| dataset | kategorie |
| --- | --- |
| olmocr_bench | missing_content: 6, special_token_artefacts: 4, duplicated_blocks: 1, running_header_in_body: 1, lost_lists_tables: 1 |
| omni_parse_bench | special_token_artefacts: 1, lost_lists_tables: 1 |
| omnidocbench | extra_text: 41, missing_content: 24, character_errors: 23, column_order: 10, wrong_heading_levels: 6, joined_paragraphs: 4, spacing_in_numbers_hyphens: 3, split_sentences: 3, lost_lists_tables: 2, duplicated_blocks: 1 |

## Top 5 błędów

1. **extra_text** → `script` (omnidocbench/columns-083a6ecb, waga 1)  
   - linia OCR bez odpowiednika w GT (najbliższa 0.01)
   - OCR: `69430`
   - uwaga: numer strony — usuwany przy krawędzi
2. **missing_content** → `model` (olmocr_bench/old_scans-018b12d7, waga 3)  
   - present: tekst nie znaleziony
   - GT: `fears they may not be well treated
This Mission is transmitted to 
Rosa, who will make inquiry`
   - uwaga: asercja tekstu nie przeszła — treść nie została odczytana
3. **character_errors** → `model` (omnidocbench/columns-083a6ecb, waga 1)  
   - różnica znakowa (podobieństwo 0.98)
   - GT: `Recently. the Service's Alabama Ecological Services Field Office learned that a specimen at the Museum of Comparative Zoology in Boston, Massachusetts, identified by T_A. Conrad as A. melanoides is no`
   - OCR: `Recently, the Service's Alabama Ecological Services Field Office learned that a specimen at the Museum of Comparative Zoology in Boston, Massachusetts, identified by T.A. Conrad as A. melanoides is no`
4. **column_order** → `redactor` (omnidocbench/tables-0147a2fc, waga 3)  
   - linia z dalszej części strony pojawia się przed wcześniejszą
   - GT: `Wolfson tidings spell trouble ahead`
   - OCR: `Telegraph boss thought sale would go quicker`
   - uwaga: układ niejednoznaczny: wstawki i podpisy w obrębie kolumn
5. **wrong_heading_levels** → `redactor` (omnidocbench/tables-0147a2fc, waga 2)  
   - nagłówek GT nie jest nagłówkiem w OCR (jest jako zwykły tekst)
   - GT: `Emma Taggart`
   - uwaga: wymaga decyzji, czy linia jest nagłówkiem, czy akapitem

## Co dalej

1. `script`: dopisz regułę w Fix flow, dodaj test jednostkowy na tej stronie, re-run benchmarku.
2. `redactor`: opisz instrukcję redaktora (kiedy linia jest nagłówkiem, żywą paginą, listą) i sprawdź na tej samej stronie.
3. `model`: zmień parametry rozpoznania (`--image-min-tokens`, DPI, chunkowanie) albo zaakceptuj stratę; reguła tu nic nie da.


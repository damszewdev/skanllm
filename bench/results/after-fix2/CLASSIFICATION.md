# Klasyfikacja błędów baseline'u

Model: `datalab-to/surya-ocr-2.5-gguf`  ·  stron: 15  ·  błędów: 119

Taksonomia i zasady decyzji: `bench/TAXONOMY.md`.

## Decyzje

| decyzja | błędów | co to znaczy |
| --- | ---: | --- |
| `model` | 61 | błąd rozpoznania — reguła tego nie odzyska |
| `redactor` | 36 | potrzebny osąd redaktora / Fix flow |
| `script` | 22 | reguła deterministyczna w pipeline |

## Kategorie

| kategoria | błędów | decyzja | przykład |
| --- | ---: | --- | --- |
| `missing_content` | 34 | model: 34 | fears they may not be well treated This Mission is transmitted to  Ros |
| `extra_text` | 26 | redactor: 24, script: 2 | A beast and rider count with melee weapons. |
| `character_errors` | 24 | model: 24 | Recently, the Service's Alabama Ecological Services Field Office learn |
| `column_order` | 10 | redactor: 5, script: 5 | Telegraph boss thought sale would go quicker |
| `joined_paragraphs` | 8 | script: 8 | As a result of the Service's 2011 multidistrict litigation settlement  |
| `wrong_heading_levels` | 6 | redactor: 6 | Emma Taggart |
| `lost_lists_tables` | 4 | model: 3, redactor: 1 | 4 |
| `spacing_in_numbers_hyphens` | 3 | script: 3 | Highlands Tiger Beetle ( Cicindela highlandensis ) |
| `duplicated_blocks` | 2 | script: 2 | Tuesday, May 15, 2012 - 13:23 |
| `split_sentences` | 2 | script: 2 | James Hurley ⏎ The chief executive of Telegraph Media Group has sought |

## Per dataset

| dataset | kategorie |
| --- | --- |
| olmocr_bench | missing_content: 6, duplicated_blocks: 1, lost_lists_tables: 1 |
| omni_parse_bench | lost_lists_tables: 1 |
| omnidocbench | missing_content: 28, extra_text: 26, character_errors: 24, column_order: 10, joined_paragraphs: 8, wrong_heading_levels: 6, spacing_in_numbers_hyphens: 3, split_sentences: 2, lost_lists_tables: 2, duplicated_blocks: 1 |

## Top 5 błędów

1. **missing_content** → `model` (olmocr_bench/old_scans-018b12d7, waga 3)  
   - present: tekst nie znaleziony
   - GT: `fears they may not be well treated
This Mission is transmitted to 
Rosa, who will make inquiry`
   - uwaga: asercja tekstu nie przeszła — treść nie została odczytana
2. **extra_text** → `redactor` (omnidocbench/furniture-0234340f, waga 1)  
   - linia OCR bez odpowiednika w GT (najbliższa 0.40)
   - OCR: `A beast and rider count with melee weapons.`
   - uwaga: nadmiarowa treść: etykieta grafiki albo halucynacja — potrzebny osąd
3. **character_errors** → `model` (omnidocbench/columns-083a6ecb, waga 1)  
   - różnica znakowa (podobieństwo 0.98)
   - GT: `Recently. the Service's Alabama Ecological Services Field Office learned that a specimen at the Museum of Comparative Zoology in Boston, Massachusetts, identified by T_A. Conrad as A. melanoides is no`
   - OCR: `Recently, the Service's Alabama Ecological Services Field Office learned that a specimen at the Museum of Comparative Zoology in Boston, Massachusetts, identified by T.A. Conrad as A. melanoides is no`
4. **column_order** → `redactor` (omnidocbench/tables-0147a2fc, waga 3)  
   - linia z dalszej części strony pojawia się przed wcześniejszą
   - GT: `Wolfson tidings spell trouble ahead`
   - OCR: `Telegraph boss thought sale would go quicker`
   - uwaga: układ niejednoznaczny: wstawki i podpisy w obrębie kolumn
5. **joined_paragraphs** → `script` (omnidocbench/columns-083a6ecb, waga 2)  
   - dwa akapity GT sklejone w jedną linię OCR
   - GT: `As a result of the Service's 2011 multidistrict litigation settlement with the Center for Biological Diversity and WildEarth Guardians, the Service is required to submit a proposed listing rule or a n`
   - OCR: `As a result of the Service's 2011 multidistrict litigation settlement with the Center for Biological Diversity and WildEarth Guardians, the Service is required to submit a proposed listing rule or a n`

## Co dalej

1. `script`: dopisz regułę w Fix flow, dodaj test jednostkowy na tej stronie, re-run benchmarku.
2. `redactor`: opisz instrukcję redaktora (kiedy linia jest nagłówkiem, żywą paginą, listą) i sprawdź na tej samej stronie.
3. `model`: zmień parametry rozpoznania (`--image-min-tokens`, DPI, chunkowanie) albo zaakceptuj stratę; reguła tu nic nie da.


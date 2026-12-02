# Klasyfikacja błędów baseline'u

Model: `datalab-to/surya-ocr-2.5-gguf`  ·  stron: 15  ·  błędów: 79

Taksonomia i zasady decyzji: `bench/TAXONOMY.md`.

## Decyzje

| decyzja | błędów | co to znaczy |
| --- | ---: | --- |
| `model` | 49 | błąd rozpoznania — reguła tego nie odzyska |
| `script` | 18 | reguła deterministyczna w pipeline |
| `redactor` | 12 | potrzebny osąd redaktora / Fix flow |

## Kategorie

| kategoria | błędów | decyzja | przykład |
| --- | ---: | --- | --- |
| `character_errors` | 29 | model: 29 | Recently, the Service's Alabama Ecological Services Field Office learn |
| `missing_content` | 17 | model: 17 | fears they may not be well treated This Mission is transmitted to  Ros |
| `extra_text` | 9 | redactor: 8, script: 1 | A beast and rider count with melee weapons. |
| `joined_paragraphs` | 8 | script: 8 | As a result of the Service's 2011 multidistrict litigation settlement  |
| `spacing_in_numbers_hyphens` | 5 | script: 5 | Highlands Tiger Beetle ( Cicindela highlandensis ) |
| `lost_lists_tables` | 4 | model: 3, redactor: 1 | 4 |
| `wrong_heading_levels` | 3 | redactor: 3 | Emma Taggart |
| `duplicated_blocks` | 2 | script: 2 | Tuesday, May 15, 2012 - 13:23 |
| `split_sentences` | 2 | script: 2 | James Hurley ⏎ The chief executive of Telegraph Media Group has sought |

## Per dataset

| dataset | kategorie |
| --- | --- |
| olmocr_bench | missing_content: 6, duplicated_blocks: 1, lost_lists_tables: 1 |
| omni_parse_bench | lost_lists_tables: 1 |
| omnidocbench | character_errors: 29, missing_content: 11, extra_text: 9, joined_paragraphs: 8, spacing_in_numbers_hyphens: 5, wrong_heading_levels: 3, split_sentences: 2, lost_lists_tables: 2, duplicated_blocks: 1 |

## Top 5 błędów

1. **character_errors** → `model` (omnidocbench/columns-083a6ecb, waga 1)  
   - różnica znakowa (podobieństwo 0.98)
   - GT: `Recently. the Service's Alabama Ecological Services Field Office learned that a specimen at the Museum of Comparative Zoology in Boston, Massachusetts, identified by T_A. Conrad as A. melanoides is no`
   - OCR: `Recently, the Service's Alabama Ecological Services Field Office learned that a specimen at the Museum of Comparative Zoology in Boston, Massachusetts, identified by T.A. Conrad as A. melanoides is no`
2. **missing_content** → `model` (olmocr_bench/old_scans-018b12d7, waga 3)  
   - present: tekst nie znaleziony
   - GT: `fears they may not be well treated
This Mission is transmitted to 
Rosa, who will make inquiry`
   - uwaga: asercja tekstu nie przeszła — treść nie została odczytana
3. **extra_text** → `redactor` (omnidocbench/furniture-0234340f, waga 1)  
   - linia OCR bez odpowiednika w GT (najbliższa 0.40)
   - OCR: `A beast and rider count with melee weapons.`
   - uwaga: nadmiarowa treść: etykieta grafiki albo halucynacja — potrzebny osąd
4. **joined_paragraphs** → `script` (omnidocbench/columns-083a6ecb, waga 2)  
   - dwa akapity GT sklejone w jedną linię OCR
   - GT: `As a result of the Service's 2011 multidistrict litigation settlement with the Center for Biological Diversity and WildEarth Guardians, the Service is required to submit a proposed listing rule or a n`
   - OCR: `As a result of the Service's 2011 multidistrict litigation settlement with the Center for Biological Diversity and WildEarth Guardians, the Service is required to submit a proposed listing rule or a n`
5. **spacing_in_numbers_hyphens** → `script` (omnidocbench/columns-083a6ecb, waga 1)  
   - różnica tylko w spacjach/łącznikach (podobieństwo 0.98)
   - GT: `Highlands Tiger Beetle (Cicindela highlandensis)`
   - OCR: `Highlands Tiger Beetle ( Cicindela highlandensis )`

## Co dalej

1. `script`: dopisz regułę w Fix flow, dodaj test jednostkowy na tej stronie, re-run benchmarku.
2. `redactor`: opisz instrukcję redaktora (kiedy linia jest nagłówkiem, żywą paginą, listą) i sprawdź na tej samej stronie.
3. `model`: zmień parametry rozpoznania (`--image-min-tokens`, DPI, chunkowanie) albo zaakceptuj stratę; reguła tu nic nie da.


# Klasyfikacja błędów baseline'u

Model: `datalab-to/surya-ocr-2.5-gguf`  ·  stron: 15  ·  błędów: 133

Taksonomia i zasady decyzji: `bench/TAXONOMY.md`.

## Decyzje

| decyzja | błędów | co to znaczy |
| --- | ---: | --- |
| `model` | 56 | błąd rozpoznania — reguła tego nie odzyska |
| `redactor` | 44 | potrzebny osąd redaktora / Fix flow |
| `script` | 33 | reguła deterministyczna w pipeline |

## Kategorie

| kategoria | błędów | decyzja | przykład |
| --- | ---: | --- | --- |
| `extra_text` | 41 | redactor: 33, script: 8 | 69430 |
| `missing_content` | 30 | model: 30 | fears they may not be well treated This Mission is transmitted to  Ros |
| `character_errors` | 23 | model: 23 | Recently, the Service's Alabama Ecological Services Field Office learn |
| `column_order` | 11 | script: 6, redactor: 5 | 2 Department of Studies in Biochemistry, University of Mysore, Mysore, |
| `wrong_heading_levels` | 6 | redactor: 6 | Emma Taggart |
| `special_token_artefacts` | 5 | script: 5 | <\|Section-Header\|> |
| `joined_paragraphs` | 4 | script: 4 | As a result of the Service's 2011 multidistrict litigation settlement  |
| `duplicated_blocks` | 3 | script: 3 | Tuesday, May 15, 2012 - 13:23 |
| `lost_lists_tables` | 3 | model: 3 | 4 |
| `spacing_in_numbers_hyphens` | 3 | script: 3 | Highlands Tiger Beetle ( Cicindela highlandensis ) |
| `split_sentences` | 3 | script: 3 | James Hurley ⏎ The chief executive of Telegraph Media Group has sought |
| `running_header_in_body` | 1 | script: 1 | Published on The Embryo Project Encyclopedia (https://embryo.asu.edu) |

## Per dataset

| dataset | kategorie |
| --- | --- |
| olmocr_bench | missing_content: 6, special_token_artefacts: 4, duplicated_blocks: 1, running_header_in_body: 1, column_order: 1, lost_lists_tables: 1 |
| omni_parse_bench | special_token_artefacts: 1, duplicated_blocks: 1 |
| omnidocbench | extra_text: 41, missing_content: 24, character_errors: 23, column_order: 10, wrong_heading_levels: 6, joined_paragraphs: 4, spacing_in_numbers_hyphens: 3, split_sentences: 3, lost_lists_tables: 2, duplicated_blocks: 1 |

## Top 5 błędów

1. **column_order** → `script` (olmocr_bench/multi_column-005b7d31, waga 3)  
   - order: kolejność: before=-1, after=2901
   - GT: `2 Department of Studies in Biochemistry, University of Mysore, Mysore, India; → The prevalence of hypertension (HTN) among adults is expected to rise by 60% resulting in a total of 1.56 billion affect`
2. **missing_content** → `model` (olmocr_bench/old_scans-018b12d7, waga 3)  
   - present: tekst nie znaleziony
   - GT: `fears they may not be well treated
This Mission is transmitted to 
Rosa, who will make inquiry`
   - uwaga: asercja tekstu nie przeszła — treść nie została odczytana
3. **missing_content** → `model` (olmocr_bench/old_scans-018b12d7, waga 3)  
   - order: brak obu fragmentów w OCR
   - GT: `As a preface 
to a request that I desire to make
at your hnds, allow me without charge → - Whn our first regt of troop enterss ths city came to the defen of Washington I commenced to look after ther w`
   - uwaga: asercja tekstu nie przeszła — treść nie została odczytana
4. **missing_content** → `model` (olmocr_bench/old_scans-018b12d7, waga 3)  
   - present: tekst nie znaleziony
   - GT: `dance They must address their letter to Mrs. Nellie Churchill`
   - uwaga: asercja tekstu nie przeszła — treść nie została odczytana
5. **missing_content** → `model` (olmocr_bench/old_scans-018b12d7, waga 3)  
   - present: tekst nie znaleziony
   - GT: `Fairfax Station with a car load of`
   - uwaga: asercja tekstu nie przeszła — treść nie została odczytana

## Co dalej

1. `script`: dopisz regułę w Fix flow, dodaj test jednostkowy na tej stronie, re-run benchmarku.
2. `redactor`: opisz instrukcję redaktora (kiedy linia jest nagłówkiem, żywą paginą, listą) i sprawdź na tej samej stronie.
3. `model`: zmień parametry rozpoznania (`--image-min-tokens`, DPI, chunkowanie) albo zaakceptuj stratę; reguła tu nic nie da.


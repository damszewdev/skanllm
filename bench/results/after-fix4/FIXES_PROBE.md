# Sondy poprawek pipeline'u

Poprawki: **17/17** sond zaliczonych. Ograniczenia: **0/0** potwierdzone. Regresje: **0/2** czystych.

| sonda | oczekiwano | wynik | status |
| --- | --- | --- | --- |
| `strip_special_tokens` | ∅ | ∅ | ✓ |
| `strip_special_tokens` | ∅ | ∅ | ✓ |
| `strip_special_tokens` | tekst dalej | tekst dalej | ✓ |
| `strip_special_tokens` | opis | opis | ✓ |
| `strip_special_tokens` | zwykły tekst bez tokenów | zwykły tekst bez tokenów | ✓ |
| `repeated_blocks_digit_collapse` | 2 | 2 | ✓ |
| `repeated_blocks_no_false_positive` | 0 | 0 | ✓ |
| `repeated_markdown_digit_collapse` | 2 | 2 | ✓ |
| `redactor_heading_prompt` | wszystkie 3 zdania obecne | mówi o numerowanej linii=True, mówi o liście=True, mówi o kilku liniach pod rząd=True | ✓ |
| `plain_list_lines_heading_html` | None — resolver list tego nie widzi | ∅ | ✓ |
| `plain_list_lines_paragraph_html` | ['1. Intentional Torts'] | ['1. Intentional Torts'] | ✓ |
| `numbered_plain_blocks_become_ol` | 0 nagłówków, <ol> w HTML | nagłówki=0, ol=True | ✓ |
| `numbered_run_three_sectionheaders` | 0 nagłówków w FlowReport, HTML z <ol> | nagłówki=0, ol=True | ✓ |
| `numbered_run_markdown_output` | 0 linii nagłówkowych w Markdownie | 0 linii: [] | ✓ |
| `single_numbered_sectionheader_stays` | 1 nagłówek (pojedynczy tytuł rozdziału zostaje) | nagłówki=1, ol=False | ✓ |
| `numbered_intro_before_lettered_list` | 0 nagłówków — introduktor listy jest demotowany pojedynczo | nagłówki=0, md_headings=[] | ✓ |
| `known_gap_between_numbered_headings` | 2 nagłówki — reguła wymaga ≥2 KOLEJNYCH bloków | nagłówki=0, html2='ough words that it is clearly not a heading.</p> <ol start="2"> <li>Chapter Two</li> </ol>' | ✗ |
| `roman_regex_ignores_words` | brak dopasowania (DC to słowo, nie liczba rzymska) | DC Date Accessioned | ✗ |
| `roman_regex_matches_real_numeral` | dopasowanie IV. EXPERIMENTS | IV. EXPERIMENTS | ✓ |

## Szczegóły

### `known_gap_between_numbered_headings`
- wejście: 1. Chapter One, akapit, 2. Chapter Two (nie są kolejne)
- oczekiwano: 2 nagłówki — reguła wymaga ≥2 KOLEJNYCH bloków
- wynik: nagłówki=0, html2='ough words that it is clearly not a heading.</p> <ol start="2"> <li>Chapter Two</li> </ol>'
- uwaga: flush() wraca przy len(run)<2 bez run.clear(), więc dowolne dwa numerowane nagłówki na stronie tworzą parę

### `roman_regex_ignores_words`
- wejście: „DC Date Accessioned"
- oczekiwano: brak dopasowania (DC to słowo, nie liczba rzymska)
- wynik: DC Date Accessioned
- uwaga: wzorzec to daszek + [IVXLCDM]{1,7} z opcjonalną kropką; łapie każde słowo z liter I,V,X,L,C,D,M, np. DC


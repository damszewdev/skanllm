# Sondy poprawek pipeline'u

Poprawki: **21/21** sond zaliczonych. Ograniczenia: **0/0** potwierdzone. Regresje: **3/3** czystych.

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
| `known_gap_between_numbered_headings` | 2 nagłówki — reguła wymaga ≥2 KOLEJNYCH bloków | nagłówki=2, html2='ith enough words that it is clearly not a heading.</p> <h2 id="flow-1">2. Chapter Two</h2>' | ✓ |
| `roman_words_not_demoted` | 2 nagłówki, 0 democji — DC to słowo, nie liczba rzymska | nagłówki=2, demoted=0 | ✓ |
| `uppercase_intro_not_list_caption` | IV. EXPERIMENTS zostaje nagłówkiem (mała litera wymagana dla introduktora) | nagłówki=2, md=['##### IV. EXPERIMENTS', '##### A. INTRODUCTION'] | ✓ |
| `number_after_lettered_list` | 0 nagłówków — 2. kontynuuje listę literową | nagłówki=0, md=[] | ✓ |
| `number_after_indented_list` | 0 nagłówków — wcięcie 0..100 px i odstęp pionowy kwalifikują kontynuację | nagłówki=0, demoted=2 | ✓ |
| `xycut_newspaper_regions` | A1, A2, B1, B2, C1 (artykuły nie przeplatają się) | A1, A2, B1, B2, C1 | ✓ |
| `xycut_two_columns_column_major` | L1, L2, R1, R2 | L1, L2, R1, R2 | ✓ |
| `xycut_single_column_returns_none` | None — brak kandydata, kolejność Suryi zostaje (walidator może ją poprawić) | None | ✓ |

## Szczegóły

### `known_gap_between_numbered_headings`
- wejście: 1. Chapter One, akapit, 2. Chapter Two (nie są kolejne)
- oczekiwano: 2 nagłówki — reguła wymaga ≥2 KOLEJNYCH bloków
- wynik: nagłówki=2, html2='ith enough words that it is clearly not a heading.</p> <h2 id="flow-1">2. Chapter Two</h2>'
- uwaga: flush() czyści run także przy len(run)<2, więc akapit kończy serię

### `roman_words_not_demoted`
- wejście: DC Date Accessioned + DC Date Available (SectionHeader)
- oczekiwano: 2 nagłówki, 0 democji — DC to słowo, nie liczba rzymska
- wynik: nagłówki=2, demoted=0

### `uppercase_intro_not_list_caption`
- wejście: IV. EXPERIMENTS + A. INTRODUCTION (wersaliki)
- oczekiwano: IV. EXPERIMENTS zostaje nagłówkiem (mała litera wymagana dla introduktora)
- wynik: nagłówki=2, md=['##### IV. EXPERIMENTS', '##### A. INTRODUCTION']


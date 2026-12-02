# Sondy poprawek pipeline'u

Poprawki: **12/12** sond zaliczonych. Ograniczenia: **1/1** potwierdzone.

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
| `numbered_heading_blocks_limitation` | 3 nagłówki — bez walidatora LLM nic ich nie zdejmie | nagłówki=3, ol=False | ✓ |

## Szczegóły

### `repeated_markdown_digit_collapse`
- wejście: 2 strony markdown (LightOnOCR), nagłówek różni się tylko datą
- oczekiwano: 2
- wynik: 2
- uwaga: porównanie z cyframi zamienionymi na # — luka domknięta

### `numbered_heading_blocks_limitation`
- wejście: 3 bloki SectionHeader/<h5> numerowane (realny Surya)
- oczekiwano: 3 nagłówki — bez walidatora LLM nic ich nie zdejmie
- wynik: nagłówki=3, ol=False
- markdown: `# page.png |  | ## 1. Intentional Torts |  | ## 2. Negligence |  | ## 3. Damages`


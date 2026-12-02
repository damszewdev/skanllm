# Sondy poprawek (commit f0c7dca)

Wynik: **8/9** sond zaliczonych.

| sonda | oczekiwano | wynik | status |
| --- | --- | --- | --- |
| `strip_special_tokens` | ∅ | ∅ | ✓ |
| `strip_special_tokens` | ∅ | ∅ | ✓ |
| `strip_special_tokens` | tekst dalej | tekst dalej | ✓ |
| `strip_special_tokens` | opis | opis | ✓ |
| `strip_special_tokens` | zwykły tekst bez tokenów | zwykły tekst bez tokenów | ✓ |
| `repeated_blocks_digit_collapse` | 2 | 2 | ✓ |
| `repeated_blocks_no_false_positive` | 0 | 0 | ✓ |
| `repeated_markdown_digit_collapse` | 2 | 0 | ✗ |
| `redactor_heading_prompt` | wszystkie 3 zdania obecne | mówi o numerowanej linii=True, mówi o liście=True, mówi o kilku liniach pod rząd=True | ✓ |

## Szczegóły

### `repeated_markdown_digit_collapse`
- wejście: 2 strony markdown (LightOnOCR), nagłówek różni się tylko datą
- uwaga: ścieżka markdown nadal porównuje dokładny tekst


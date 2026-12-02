# olmocr_bench/headers_footers-008584de

- strona: `bench_data/pdfs/headers_footers/06f8837dfd6ffb7b8b93427f047f0aa456af2e23_page_1_processed.pdf`
- silnik: **cli**, czas: 6.1 s
- CER: **—**, WER: **—**, kolejność: **—**
- linie GT/OCR: —/—
- nagłówki GT/OCR: 0/10
- testy: 1/2 zaliczone
- błędy: 6 (waga 12)

## Błędy

- **special_token_artefact** (waga 2): w treści został token specjalny modelu
  - OCR: `<|Section-Header|>`
- **special_token_artefact** (waga 2): w treści został token specjalny modelu
  - OCR: `<|71|>`
- **special_token_artefact** (waga 2): w treści został token specjalny modelu
  - OCR: `<|566|>`
- **special_token_artefact** (waga 2): w treści został token specjalny modelu
  - OCR: `<|159|>`
- **duplicate_block** (waga 2): linia powtórzona 2×
  - OCR: `Tuesday, May 15, 2012 - 13:23`
- **test_absent_fail** (waga 2): absent: tekst obecny, choć miał być nieobecny (tolerancja 2)
  - GT: `06f8837dfd6ffb7b8b93427f047f0aa456af2e23_page_1_processed_pg1_header_00`

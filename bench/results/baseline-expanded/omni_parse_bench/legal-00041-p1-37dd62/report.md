# omni_parse_bench/legal-00041-p1-37dd62

- strona: `pages/docparsing_images-images_6332fb94_images_legal_legal_provision_00041-p1.png`
- silnik: **direct**, czas: 4.53 s
- CER: **—**, WER: **—**, kolejność: **—**
- linie GT/OCR: —/—
- nagłówki GT/OCR: 0/7
- testy: 8/10 zaliczone
- błędy: 2 (waga 5)

## Błędy

- **test_order_fail** (waga 3): order: kolejność: before=473, after=370
  - GT: `4170 Transfers – Current-Year Authority 7,000 → 4201 Total Actual Resources - Collected 22,000`
- **test_layout_kind_fail** (waga 2): layout_kind: blok 'Table' zamiast 'text'
  - GT: `text: 89,000`

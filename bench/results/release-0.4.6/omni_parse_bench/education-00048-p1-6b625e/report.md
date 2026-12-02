# omni_parse_bench/education-00048-p1-6b625e

- strona: `pages/docparsing_images-images_00f3716a_images_education_english_00048-p1.png`
- silnik: **?**, czas: None s
- CER: **—**, WER: **—**, kolejność: **—**
- linie GT/OCR: —/—
- nagłówki GT/OCR: 0/11
- testy: 0/3 zaliczone
- błędy: 5 (waga 13)

## Błędy

- **test_present_fail** (waga 3): present: tekst nie znaleziony
  - GT: `问题：What can you do in Sichuan?`
- **test_order_fail** (waga 3): order: kolejność: before=769, after=154
  - GT: `What can you see in the pictures? What are → from Beijing within four hours? How can you`
- **test_order_fail** (waga 3): order: kolejność: before=560, after=154
  - GT: `Where did you go last summer vacation? → from Beijing within four hours? How can you`
- **duplicate_block** (waga 2): linia powtórzona 2×
  - OCR: `Where is it?`
- **duplicate_block** (waga 2): linia powtórzona 2×
  - OCR: `What is it famous for?`

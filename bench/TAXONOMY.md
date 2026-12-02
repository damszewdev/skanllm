# Taksonomia błędów OCR

Wspólna, clean-room lista kategorii. Bez tytułów książek, bez nazw wydawnictw — tylko
kształty błędów, które widać na dowolnej stronie. Każdy błąd z `diff.py` dostaje
**jedną** kategorię i **jedną** decyzję: `script`, `redactor` albo `model`.

## Decyzja

| decyzja | znaczy | gdzie naprawiać |
| --- | --- | --- |
| `script` | reguła deterministyczna, ten sam błąd na każdej stronie | `flow.py` / `markdown.py` / eksport, nie model |
| `redactor` | wymaga decyzji człowieka lub modelu-redaktora z kontekstem | Fix flow + AI editor, instrukcja redaktora |
| `model` | brak treści albo zły odczyt znaków; żadna reguła tego nie odzyska | prompt/parametry Suryi, rozdzielczość, ewentualnie inny silnik |

`redactor` nie znaczy „ręcznie przepisz". To znaczy: potrzebny kontekst całej strony
(albo książki) i osąd, którego nie da się zapisać jako `if`. Przykład: czy linia
„12" na górze strony to numer rozdziału, czy żywa pagina.

## Kategorie

### 1. `joined_paragraphs` — sklejone akapity
Dwie osobne linie/akapity GT zlane w jedną linię OCR, zwykle gdy Surya widzi blok
tekstu bez odstępu. Sygnał: linia OCR ≈ `linia_gt[i] + " " + linia_gt[i+1]`.
Decyzja: **script** (podział po granicy akapitu z geometrii bloków) albo
**redactor**, gdy bloki sąsiadują bez marginesu i tylko sens zdania rozstrzyga.

### 2. `split_sentences` — rozbite zdania
Jedno zdanie GT pocięte na dwie linie OCR w środku frazy (albo odwrotnie: koniec
zdania sklejony z następnym). Sygnał: `ocr[i] + " " + ocr[i+1] ≈ linia_gt`.
Decyzja: **script** — sklejanie miękkich łamań linii jest deterministyczne
(z wyjątkiem skrótów `ang.`, `np.`, `tzn.`).

### 3. `running_header_in_body` — żywa pagina w treści
Tekst nagłówka/stopki lub numer strony (`PageHeader`, `PageFooter`, `PageNumber`
w layoutcie) trafia do treści zamiast zostać odfiltrowany. Sygnał: linia OCR równa
żywej paginie GT, ale jej bbox leży w środkowej części strony.
Decyzja: **script** — usuwanie powtarzających się linii przy krawędziach strony.
Jeżeli ta sama linia jest też prawdziwym nagłówkiem rozdziału (np. tytuł bieżący),
decyzja: **redactor**.

### 4. `wrong_heading_levels` — błędne poziomy nagłówków
Nagłówek istnieje, ale ma zły poziom (`##` vs `###`), jest zdemotowany do tekstu
albo awansowany z akapitu. Sygnał: `title` w GT bez odpowiednika w nagłówkach OCR;
nagłówek OCR bez odpowiednika w GT; przeskok H2→H4.
Decyzja: **script** dla normalizacji poziomów (ciągłość, deduplikacja),
**redactor** dla rozstrzygnięcia „czy to nagłówek".

### 5. `lost_lists_tables` — zgubione listy i tabele
Pozycje listy GT nie występują w OCR albo nie mają markerów; tabela GT nie ma
wierszy `|` albo brakuje >30% komórek. Sygnał: `list_group`/`table` w GT,
ich treść nieobecna lub bez struktury w Markdown.
Decyzja: **model** dla brakującej treści, **script** dla odbudowy markerów
z wcięć i rodzin punktorów, **redactor** dla decyzji „lista czy dialog”.

### 6. `duplicated_blocks` — zduplikowane bloki
Ta sama linia/blok pojawia się w OCR więcej razy niż w GT (typowe przy
nakładających się chunkach albo nagłówku powtórzonym w treści).
Decyzja: **script** — deduplikacja identycznych znormalizowanych linii w obrębie
strony; **redactor**, gdy powtórzenie jest zamierzone (refren, tabela).

### 7. `column_order` — kolejność kolumn
Linie z drugiej kolumny trafiają przed końcem pierwszej; inwersje w kolejności
czytania. Sygnał: `order_violation`, `order_score` < 1, strona `multi_column`
w atrybutach GT.
Decyzja: **script** — XY-cut po geometrii bloków; **redactor**, gdy układ jest
niejednoznaczny (ramki, wstawki, podpisy).

### 8. `spacing_in_numbers_hyphens` — spacje w liczbach i łącznikach
`12 000` vs `12000`, `2019 - 2021` vs `2019-2021`, `co- operation` vs
`co-operation`, `s. 12` vs `s.12`. Sygnał: po usunięciu spacji i łączników
łańcuchy są identyczne.
Decyzja: **script** — normalizacja liczb, zakresów i dzielenia wyrazów.

### 9. `diacritics_swap` — wymiana znaków diakrytycznych
`ą↔a`, `ł↔l`, `ó↔o`, `ż↔z`, `š↔s`, `ğ↔g`. Sygnał: po zdjęciu znaków
diakrytycznych łańcuchy są identyczne, a różnią się wyłącznie diakrytykiem.
Decyzja: **model** — to błąd rozpoznania obrazu, nie reguła; ewentualnie
**redactor** ze słownikiem języka, gdy Surya myli się systematycznie na jednym
znaku w całym dokumencie.

### 10. `special_token_artefacts` — artefakty tokenów specjalnych
W treści zostaje `<|...|>`, `[EOF]`, powtórzony token sterujący. Sygnał: regex
`<\|[^|>]{1,40}\|>` w Markdown.
Decyzja: **script** — usuwanie tokenów sterujących z wyjścia przed eksportem.

### 11. `character_errors` — pozostałe błędy znakowe
Literówka OCR niebędąca diakrytykiem ani spacją (`m`↔`rn`, `l`↔`I`, `0`↔`O`).
Decyzja: **model** (jakość rozpoznania) albo **redactor** przy korekcie z
kontekstem; nigdy ślepa reguła.

### 12. `missing_content` — brakująca treść
Cała linia lub blok GT nie występuje w OCR (przycięta strona, zjedzony fragment,
odmowa modelu). Decyzja: **model**.

### 13. `extra_text` — nadmiarowa treść
Treść, której nie ma w GT: żywa pagina wciągnięta do środka strony, numer strony,
etykieta infografiki, placeholder obrazu, halucynacja. Sygnał: linia OCR bez
odpowiednika w GT, która nie jest duplikatem ani przesunięciem.
Decyzja: **script**, gdy to numer strony / powtarzalna żywa pagina / placeholder
(`[Obraz]`); **redactor**, gdy to etykieta grafiki albo niejasny nadmiar;
**model**, gdy treść wygląda na wymyśloną.

## Reguły przypisania

`classify.py` mapuje `kind` z `diff.py` na kategorię, a dla `char_diff` dopina
podtyp (`diacritic` / `spacing` / `character`) wyliczony już w diffie. Gdy sygnały
się nakładają, wygrywa ten o wyższej wadze:

1. brak treści (`missing_line`, `lost_table`) → `missing_content` / `lost_lists_tables`,
2. kolejność (`order_violation`) → `column_order`,
3. struktura (`heading_*`, `lost_list`, `duplicate_block`, `malformed_table`),
4. znaki (`char_diff` z podtypem),
5. artefakty (`special_token_artefact`),
6. nadmiar (`extra_line` → `extra_text`, decyzja z treści linii).

Decyzja jest funkcją kategorii i kontekstu (czy strona ma referencyjny tekst, czy
występuje wielokolumnowość, czy linia jest jedynym wystąpieniem). Nie zależy od
tytułu dokumentu ani języka treści.

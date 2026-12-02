# Plan: kolejność czytania na stronie gazetowej (`tables-0147a2fc`)

Cel: przestać mieszać artykuły na stronie wielokolumnowej. Dokument opisuje
**co** zmienić w `flow.py::_spatial_order` / `_reorder_pages` i **jaki dokładnie
wynik** ma wyjść, na podstawie bloków OCR i ground truth z
`bench/corpus/omnidocbench/tables-0147a2fc` (The Times, 1798 × 2289 px).

Nie implementujemy tego w `packages/` — to plan dla rundy 7.

## Diagnoza: obecny kod nic nie robi na tej stronie

`_spatial_order` (`flow.py:1721`) wymaga przerwy między kolumnami większej niż
`width * 0.04`:

```
width = 1798  →  próg = 72 px
```

Zmierzone przerwy między blokami tekstu (bez żywej paginy i tabeli):

| przerwa | zakres x | px | co rozdziela |
| --- | --- | ---: | --- |
| 1 | 719–735 | 16 | lewą część (A) od środkowej (B), tylko w górnym pasie |
| 2 | 1061–1084 | 23 | całą lewą część (A+B+C) od prawej kolumny (D), pełna wysokość |

Żadna nie przekracza 72 px → `has_gutter = False` → `_spatial_order` zwraca
`None` → `_reorder_pages` nic nie zmienia (`pages_reordered: 0` w
`replay.flow.json`). Kolejność zostaje taka, jaką dała Surya: **kolumna po
kolumnie**, a nie artykuł po artykule.

Efekt w diffie: `order_score` 0,849, 10 `order_violation`, 8 linii `extra_text`
to treść, która istnieje w GT, ale w innej kolejności. Przykłady par (OCR stawia
prawą kolumnę przed dolnym pasem):

| GT wcześniej | OCR wcześniej |
| --- | --- |
| `Wolfson tidings spell trouble ahead` (x1084, y169) | `Telegraph boss thought sale would go quicker` (x63, y1639) |
| `Wolfson tidings…` | `James Hurley` (x65, y1929) |
| `Wolfson tidings…` | `The chief executive of Telegraph Media Group…` (x63, y1965) |

## Kolejność oczekiwana (ground truth)

GT czyta **regiony**, nie kolumny. Cztery regiony i ich zakresy:

| region | artykuł | x | y | bloki GT |
| --- | --- | --- | --- | --- |
| A | `How budget will affect labour costs` (infografika + 3 podkolumny) | 49–719 | 163–1604 | order 0–9 |
| B | `Asda trails the pack for festive sales` | 735–1061 | 149–1605 | order 10–22 |
| C | `Telegraph boss thought sale would go quicker` (3 podkolumny) | 59–1063 | 1634–2225 | order 23–35 |
| D | `Wolfson tidings spell trouble ahead` (2 podkolumny) | 1084–1737 | 169–2202 | order 36–55 |

Kolejność czytania: **A → B → C → D**. To dokładnie rekurencyjny XY-cut:

1. **pionowy** cięcie przy x ≈ 1072 (przerwa 23 px, pełna wysokość) → lewa część
   (A+B+C) i prawa kolumna (D);
2. w lewej: **poziome** cięcie przy y ≈ 1617 (A+B vs C);
3. w górnej lewej: **pionowe** cięcie przy x ≈ 727 → A, B;
4. w A: pionowe cięcia przy x ≈ 275 i 503 → trzy podkolumny, każda czytana
   z góry na dół;
5. w C: pionowe cięcia przy x ≈ 390 i 730 → trzy podkolumny;
6. w D: pionowe cięcie przy x ≈ 1405 → lewa podkolumna (order 36–46), potem
   prawa (order 47–55).

Konkretne bloki graniczne (bbox z OCR, `[x0,y0,x1,y1]`):

| krok | blok | bbox |
| --- | --- | --- |
| start A | `How budget…` (Table) | `[49,163,712,510]` |
| A → B | ostatni blok A: `Higher costs…` | `[282,1476,491,1602]` |
| start B | `Asda trails…` (SectionHeader) | `[743,149,1041,327]` |
| B → C | ostatni blok B: `The German discount chains…` | `[735,1515,1061,1602]` |
| start C | `Telegraph boss…` | `[59,1634,381,1902]` |
| C, kolumna 2 | `process, which was called…` | `[397,1637,719,1721]` |
| C, kolumna 3 | `Ministers blocked…` | `[735,1637,1061,1845]` |
| C → D | ostatni blok C: `Jones, a former chief executive…` | `[735,2017,1061,2220]` |
| start D | `Wolfson tidings…` | `[1084,169,1737,323]` |
| D, prawa podkolumna | `cent versus 2024-25's…` | `[1411,414,1737,602]` |

## Proponowana zmiana

### 1. `_spatial_order` — rekurencyjny XY-cut zamiast progu 4% strony

- Próg przerwy: `max(8, 0.10 * mediana szerokości bloku)` zamiast `width * 0.04`.
  Dla tej strony mediana szerokości to 322 px → próg ≈ 32 px; przerwy 16 i 23 px
  nadal są mniejsze, więc **próg nie wystarczy** — potrzebny scoring pokrycia.
- Kandydaci na cięcie: wszystkie przerwy w rzutach x i y (bez bloków żywej
  paginy i tabel, żeby nie rozcinać infografiki).
- Ocena cięcia: `score = szerokość_przerwy * pokrycie_wysokości * min(lewo, prawo)`,
  gdzie `pokrycie_wysokości` to część wysokości regionu, na której po obu
  stronach cięcia są bloki. Dla x≈1072 pokrycie ≈ 1,0 (bloki od y169 do y2202),
  dla x≈727 pokrycie ≈ 0,65 (tylko górny pas) — dlatego pierwsze cięcie wypada
  przy 1072, a nie przy 727.
- Rekurencja: po cięciu sortuj lewą i prawą grupę tym samym algorytmem; liść
  (brak cięcia o pokryciu ≥ 0,5) sortuj po `y`, potem `x`.
- Wynik: lista indeksów bloków w kolejności A, B, C, D z podkolumnami.

### 2. `_reorder_pages` — zastosuj drzewo i sprawdź ciągłość artykułu

- Zamień `spatial == current` na porównanie sekwencji; jeśli różne, ustaw
  `reading_order` zgodnie z drzewem (jak dziś, `copy.copy` + numeracja).
- Zanim zatwierdzisz: jeśli pierwszy blok prawego poddrzewa zaczyna się z małej
  litery albo nie kończy zdania poprzedniego bloku lewego poddrzewa (istniejące
  `_join_paragraph` / `_SENTENCE_END`), **nie rozdzielaj** ich na dwa artykuły —
  scal kolejność (lewa podkolumna → prawa) zamiast wstawiać nowy nagłówek.
  Na tej stronie dotyczy to `She said that there was…` → `process, which was
  called…` (C, kolumna 1 → 2).
- Walidator (`validator.order_page`) zostaje ostatecznym arbitrem; bez walidatora
  (replay) działa drzewo.

### 3. Czego nie ruszać

- `_merge_blocks` i scalanie akapitów — obecne +8 `joined_paragraphs` to
  artefakt segmentacji, nie błąd (CER/WER spadają).
- `_demote_numbered_runs` — niezależne, już domknięte poza jednym wcięciem.
- Kolejność bloków w tabelach/infografikach (region A) — czytana wierszami,
  zostaje w jednym liściu.

## Kryteria akceptacji (do sprawdzenia replayem, bez OCR)

| metryka | teraz | cel |
| --- | ---: | ---: |
| `order_violation` (tables-0147a2fc) | 10 | **0** |
| `order_score` (tables-0147a2fc) | 0,849 | **≥ 0,98** |
| CER tej strony | 0,4648 | **≤ 0,06** |
| `extra_text` (łącznie) | 26 | **≤ 18** |
| błędy łącznie | 117 | **≤ 101** |
| `columns-083a6ecb` order_score | 1,0 | **1,0 (bez zmiany)** |
| `joined_paragraphs` / `missing_content` | 8 / 34 | bez wzrostu |

## Ryzyka

- Dwie kolumny „akademickie" (np. `columns-083a6ecb`) mają GT w kolejności
  kolumnowej; drzewo daje tam to samo, bo nie ma cięcia poziomego o dużym
  pokryciu — ale to trzeba potwierdzić na obu stronach wielokolumnowych.
- Strony z ramkami i wstawkami (figury w kolumnie) mogą wymagać wyłączenia
  bloków obrazów z cięć — inaczej drzewo potnie tekst wokół figury.
- Zmiana nie dotyka OCR: cały pomiar to `replay.py` + `diff.py` (~1,5 s + 70 s).

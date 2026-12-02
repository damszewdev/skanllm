# Projekt: XY-cut dla `_spatial_order` (kolejność czytania)

> **Status: wdrożone** w `flow.py` (commit fc40629), zwalidowane replayem w rundzie 8:
> `order_violation` 10 → 0, `order_score` gazety 0,849 → 1,0, CER strony 0,465 → 0,0192,
> `extra_text` 26 → 9, błędy 116 → 79, `columns-083a6ecb` bez regresji.
> Poniższy tekst zostaje jako dokumentacja projektu i progów.

Cel: przestać mieszać artykuły na stronie wielokolumnowej. Dokument jest
**gotowy do wdrożenia**: pseudokod, dokładne progi wyprowadzone z realnych przerw,
lista bboxów i oczekiwana kolejność A→B→C→D dla `tables-0147a2fc`.

Implementacja referencyjna (bench-only, nie importowana przez `packages/`):
`bench/xycut_prototype.py` → `bench/results/XYCUT_PROTOTYPE.json`.
Nie ruszamy `packages/` w tej rundzie.

## 1. Diagnoza obecnego kodu

`_spatial_order` (`flow.py:1721`) wymaga przerwy `> width * 0.04`:

```
width = 1798  →  próg = 72 px
```

Zmierzone przerwy między blokami tekstu na `tables-0147a2fc`:

| przerwa | zakres x | px | co rozdziela |
| --- | --- | ---: | --- |
| 1 | 719–735 | 16 | A od B, tylko w górnym pasie |
| 2 | 1061–1084 | 23 | A+B+C od prawej kolumny D, pełna wysokość |

Żadna nie przekracza 72 px → `has_gutter = False` → `_spatial_order` zwraca `None`
→ `pages_reordered: 0` (potwierdzone w `replay.flow.json`). Kolejność zostaje
kolumnowa (Surya), a GT czyta artykułami.

Na `columns-083a6ecb` przerwy mają **8 i 14 px** — jeszcze mniej, więc próg
procentowy tym bardziej nie działa.

## 2. Algorytm (pseudokod gotowy do wdrożenia)

```python
FURNITURE = {"pageheader", "pagefooter", "pagenumber", "header", "footer"}
MIN_GAP_PX = 6.0          # najwęższa realna przerwa: 8 px (columns-083a6ecb)
GAP_RATIO = 0.015         # 1,5% mediany szerokości bloku tekstowego
MIN_COVERAGE = 0.55       # cięcie musi biec przez ≥55% rozpiętości węzła
SPANNING_WIDTH = 1.25     # blok szerszy niż 1.25 × mediana = spanning
MAX_DEPTH = 12

def spatial_order(blocks) -> list[int] | None:
    if len(blocks) < 4:
        return None
    texts = [b for b in blocks if text(b) and label(b) not in FURNITURE]
    if len(texts) < 4:
        return None
    median_w = median(b.x1 - b.x0 for b in texts)
    min_gap = max(MIN_GAP_PX, GAP_RATIO * median_w)   # 6,0–17,5 px na korpusie
    order = cut(list(range(len(blocks))), blocks, min_gap)
    return order

def cut(items, blocks, min_gap, depth=0):
    if len(items) <= 1 or depth > MAX_DEPTH:
        return sort_by_y_then_x(items)

    content  = [i for i in items if text(blocks[i]) and label(blocks[i]) not in FURNITURE]
    cut_set  = [i for i in content if width(blocks[i]) <= SPANNING_WIDTH * median_w]
    spanning = [i for i in items if i not in cut_set]

    if len(cut_set) < 2:
        return sort_by_y_then_x(items)

    candidates = []
    # --- pionowe cięcia: przerwy w rzucie x bloków cut_set
    for (start, end, gap) in x_gaps(cut_set):
        if gap < min_gap: continue
        first  = [i for i in cut_set if blocks[i].x1 <= start]
        second = [i for i in cut_set if blocks[i].x0 >= end]
        if not first or not second: continue
        span_a = vertical_span(first); span_b = vertical_span(second)
        share = min(span_a, span_b) / node_height(cut_set)   # OBIE strony
        if share >= MIN_COVERAGE:
            candidates.append((gap * share, "x", start, end, first, second))
    # --- poziome cięcia: analogicznie w rzucie y, share = min(span_x) / node_width
    for (start, end, gap) in y_gaps(cut_set):
        ... candidates.append((gap * share, "y", start, end, top, bottom))

    if not candidates:
        return sort_by_y_then_x(items)

    # największy wynik; przy remisie pion (kolumny są częstsze niż pasy)
    score, axis, start, end, first, second = max(
        candidates, key=lambda c: (c[0], c[1] == "x")
    )

    # bloki spanning: przypisz do dziecka po bboxie; tylko te, które PRZECINAJĄ
    # cięcie, zostają w węźle (glue) i wejdą w miejscu y
    glue = []
    for i in spanning:
        if axis == "x":
            if blocks[i].x1 <= start: first.append(i)
            elif blocks[i].x0 >= end: second.append(i)
            else: glue.append(i)
        else:
            if blocks[i].y1 <= start: first.append(i)
            elif blocks[i].y0 >= end: second.append(i)
            else: glue.append(i)

    # dzieci zostają zwartymi jednostkami (A przed B, B przed C);
    # glue wchodzi przed pierwsze dziecko, którego górna krawędź jest niżej
    result = []
    glue.sort(key=lambda i: (blocks[i].y0, blocks[i].x0))
    for child in (cut(first,...), cut(second,...)):
        if not child: continue
        top = min(blocks[i].y0 for i in child)
        while glue and blocks[glue[0]].y0 <= top:
            result.append(glue.pop(0))
        result.extend(child)
    result.extend(glue)
    return result
```

Kluczowe różnice względem obecnego kodu:

1. Próg przerwy **6 px / 1,5% mediany** zamiast 4% szerokości strony (72 px).
2. `coverage = min(span_lewej, span_prawej) / span_węzła` — obie strony cięcia
   muszą jechać przez większość wysokości (dzięki temu poziome cięcie przy
   y≈1617 nie wygrywa z pionowym przy x≈1072, bo tnie kolumnę D).
3. Bloki szerokie (tytuł przez dwie kolumny, tabela, figura) nie biorą udziału
   w wykrywaniu przerw; trafiają do dziecka albo w miejsce y w węźle.
4. Dzieci są zwartymi jednostkami — bez sortowania między nimi po y (inaczej
   tytuł B na y149 wyprzedza cały artykuł A).

## 3. Integracja w `flow.py`

- `_spatial_order` zachowuje sygnaturę `(blocks, size) -> list[int] | None`.
  Zwraca `None`, gdy `< 4` bloków albo brak cięcia (wtedy działa obecny
  fallback `_order_is_uncertain` + walidator).
- `_reorder_pages` bez zmian poza wywołaniem: `spatial = _spatial_order(...)`;
  jeśli `spatial is not None and spatial != current`, ustaw `reading_order`
  i `report.pages_reordered += 1` (jak dziś).
- Walidator (`FlowEditor.order_page`) zostaje nadrzędny — dostaje propozycję
  i może ją odrzucić.
- Nie ruszać `_merge_blocks`, `_demote_numbered_runs`, normalizacji list.

## 4. Oczekiwana kolejność A→B→C→D (`tables-0147a2fc`)

Regiony GT:

| region | artykuł | x | y | bloki GT |
| --- | --- | --- | --- | --- |
| A | `How budget will affect labour costs` | 49–719 | 163–1604 | order 0–9 |
| B | `Asda trails the pack for festive sales` | 735–1061 | 149–1605 | order 10–22 |
| C | `Telegraph boss thought sale would go quicker` | 59–1063 | 1634–2225 | order 23–35 |
| D | `Wolfson tidings spell trouble ahead` | 1084–1737 | 169–2202 | order 36–55 |

Pierwsze 18 pozycji z prototypu (pełna lista w `XYCUT_PROTOTYPE.json`):

| # | blok | bbox `[x0,y0,x1,y1]` | tekst |
| ---: | --- | --- | --- |
| 1 | table | `[49,163,712,510]` | `How budget will affect labour costs…` |
| 2 | text | `[151,588,306,662]` | `£26m Total impact of national insurance changes…` |
| 3 | text | `[151,863,306,1009]` | `£18m Effect of normal inflation…` |
| 4 | text | `[629,513,708,533]` | `Source: Next` |
| 5 | text | `[450,678,606,801]` | `£21m Total effect of national living wage…` |
| 6 | text | `[444,950,601,1071]` | `£65m Total wage cost increase…` |
| 7 | text | `[59,1135,264,1405]` | `In a detailed report, Next also warned…` |
| 8 | text | `[59,1396,264,1602]` | `Next said the rise in national insurance…` |
| 9 | text | `[282,1135,491,1481]` | `industry. To highlight the point…` |
| 10 | text | `[282,1476,491,1602]` | `Higher costs of employing low-paid…` |
| 11 | text | `[509,1135,708,1280]` | `seeking flexible roles to re-enter…` |
| 12 | text | `[509,1275,714,1602]` | `The high street leader has added…` |
| 13 | sectionheader | `[743,149,1041,327]` | `Asda trails the pack for festive sales` |
| 14 | text | `[735,357,865,385]` | `Emma Taggart` |
| 18 | text | `[735,657,1061,840]` | `The Leeds-based grocer has struggled…` |
| … | | | C: `[59,1634,381,1902]` → `[397,1637,719,1721]` → `[735,1637,1061,1845]` |
| … | | | D: `[1084,169,1737,323]` → `[1084,414,1397,618]` → `[1411,414,1737,602]` |

Kolejność cięć: **x≈1072** (A+B+C | D) → **y≈1617** (A+B | C) → **x≈727** (A | B)
→ x≈275/503 (podkolumny A) → x≈390/730 (podkolumny C) → x≈1405 (podkolumny D).

## 5. Walidacja prototypu (zmierzona, bez OCR)

`order_score` liczony jak w `diff.py` (inwersje dopasowanych linii GT):

| strona | obecna kolejność | prototyp | inwersje |
| --- | ---: | ---: | --- |
| `tables-0147a2fc` (gazeta) | 0,8923 | **1,0000** | 35 → **0** |
| `columns-083a6ecb` (2-kolumnowy FR) | 0,8095 | 0,8095 | 4 → 4 |
| `furniture-0234340f` | 1,0000 | 1,0000 | 0 → 0 |
| `lists-06bec611` | 1,0000 | 1,0000 | 0 → 0 |
| `tables-038ecb4c` | 0,9286 | 0,9286 | 2 → 2 |

Żadna strona się nie pogarsza; gazeta wychodzi w kolejności dokładnie jak GT.

## 6. Kryteria akceptacji (replay, bez OCR)

| metryka | teraz | cel |
| --- | ---: | ---: |
| `order_violation` (tables-0147a2fc) | 10 | **0** |
| `order_score` (tables-0147a2fc) | 0,849 | **≥ 0,98** |
| CER tej strony | 0,4648 | **≤ 0,06** |
| `extra_text` (łącznie) | 26 | **≤ 18** |
| błędy łącznie | 116 | **≤ 101** |
| `columns-083a6ecb` order_score | 1,0 | **1,0** |
| `joined_paragraphs` / `missing_content` | 8 / 34 | bez wzrostu |

## 7. Ryzyka i zabezpieczenia

- Strony z ramkami/wstawkami: bloki obrazów są `spanning` i nie tworzą cięć —
  jeśli figura stoi w kolumnie, węzeł może się nie pociąć; wtedy zwracany jest
  `None`/sort po y (bez zmiany względem dziś).
- Tabele wielokolumnowe: `table` jest `spanning`, więc nie rozcina się jej
  w środku; komórki zostają w jednym liściu.
- Walidator nadal może odrzucić propozycję; replay (bez LLM) mierzy samą
  heurystykę, więc wynik jest dolnym oszacowaniem jakości w produkcji.
- Po wdrożeniu: `replay.py`, `diff.py`, `audit.py` (czy `extra_text` spadło),
  `audit_headings.py` (czy nie zniknęły nagłówki) — wszystkie bez OCR.

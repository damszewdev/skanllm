# skanllm-redactor

Instrukcje (prompty) redaktora AI dla skanLLM. Pakiet nie woła modelu i nie importuje reszty
skanLLM — składa wyłącznie tekst promptu, więc testuje się go bez serwera i bez Ramalama.

Redaktor nigdy nie przepisuje treści. Decyduje tylko o strukturze: kolejności bloków,
scalaniu fragmentów, dialogach, poziomach list i nagłówkach. Wynik zawsze jest jednym
obiektem JSON w schemacie podanym w promptcie, a walidacja wyniku należy do skryptu.

## Struktura

```
pyproject.toml
src/skanllm_redactor/
  __init__.py   # publiczne API i __version__
  rules.py      # SYSTEM_RULES, TASK_RULES, SCHEMAS, system_prompt(), schema_block()
  prompts.py    # build_*_prompt()
tests/
  test_prompts.py
```

## API

Wszystkie buildery zwracają gotowy prompt tekstowy: reguły systemowe, reguły zadania,
schemat JSON, język dokumentu i dane wejściowe jako JSON. Parametr `language` domyślnie
ma wartość `"pl"`.

| Funkcja | Dane wejściowe | Odpowiedź modelu |
| --- | --- | --- |
| `build_reorder_prompt(blocks, page=..., size=..., language="pl")` | `{"id", "bbox", "text"}` | `{"order": [ids]}` |
| `build_merge_prompt(pairs, language="pl")` | `{"id", "left", "right"}` | `{"reject": [ids]}` |
| `build_image_break_prompt(items, language="pl")` | `{"id", "before", "after"}` | `{"actions": [{"id", "action"}]}` |
| `build_list_prompt(groups, language="pl")` | `{"id", "items": [...]}` | `{"groups": [{"id", "levels"}]}` |
| `build_dialogue_prompt(groups, language="pl")` | `{"id", "items": [...]}` | `{"groups": [{"id", "dialogue"}]}` |
| `build_heading_prompt(blocks, previous_level=0, language="pl")` | `{"id", "text"}` | `{"headings": [{"id", "level"}]}` |

Przykład:

```python
from skanllm_redactor import build_reorder_prompt

prompt = build_reorder_prompt(
    [{"id": 0, "bbox": [10, 20, 200, 60], "text": "..."}],
    page=1,
    size=(400, 600),
    language="pl",
)
```

Jeśli klient chce wysłać instrukcję jako osobną wiadomość `system`, może użyć stałych:
`SYSTEM_RULES` (reguły wspólne), `TASK_RULES[zadanie]`, `SCHEMAS[zadanie]` oraz
`system_prompt(zadanie)`. Buildery i tak zwracają pełny prompt, bo taki kontrakt testują.

## Jak dodać nową instrukcję

1. Dopisz zadanie do `TASK_RULES` w `src/skanllm_redactor/rules.py` (krótko: cel, reguły,
   zachowanie konserwatywne przy niepewności).
2. Dopisz schemat odpowiedzi do `SCHEMAS` w tym samym pliku.
3. Dodaj `build_<zadanie>_prompt(...)` w `src/skanllm_redactor/prompts.py`, które woła
   `_prompt("<zadanie>", language, payload)`.
4. Wyeksportuj funkcję w `src/skanllm_redactor/__init__.py` i dopisz ją do `__all__`.
5. Dopisz builder do `builders()` w `tests/test_prompts.py`. Testy kontraktowe sprawdzają,
   że każde zadanie ma builder, schemat i reguły.

Nie dodawaj do promptów tytułów książek, nazw wydawnictw, rozdziałów ani przykładów z jednego
dokumentu. Instrukcje mają być uniwersalne; dane konkretnej książki trafiają tylko do JSON-a
wejściowego.

## Testy

```bash
cd packages/skanllm-redactor
PYTHONPATH=src ../../.venv/bin/python -m unittest discover -s tests -q
```

`PYTHONPATH=src` jest potrzebne, dopóki pakiet nie jest zainstalowany w `.venv`. Testy nie
wymagają modelu ani sieci: sprawdzają treść promptów i to, że dane wejściowe przechodzą do
JSON-a bez zmian.

## Błąd OCR → skrypt czy redaktor

Tabela opisuje docelowy podział. W obecnym `flow.py` dialogi i nagłówki są w całości
skryptowe; buildery w tym pakiecie są gotowe, ale niepodłączone.

| Problem | Kto decyduje | Dlaczego |
| --- | --- | --- |
| Powtórzony nagłówek, stopka, numer strony | skrypt | wzorce i geometria są jednoznaczne |
| Złamane zdanie po skanie (mała litera, myślnik) | skrypt, redaktor tylko para niejasna | heurystyka jest tania i powtarzalna |
| Tekst rozdzielony obrazem | skrypt wstępnie, redaktor `merge/split/keep` | wymaga zrozumienia ciągłości zdania |
| Kolejność bloków w dwóch kolumnach | skrypt (XY-cut), redaktor tylko strona niejasna | geometria rozstrzyga większość przypadków |
| Poziom listy z wcięć lub znaczników | skrypt | wcięcie to dane, nie semantyka |
| Poziom listy bez wcięć | redaktor | trzeba ocenić strukturę treści |
| Lista czy dialog | skrypt dla jasnych przypadków (pauza, cudzysłowy), redaktor dla niejasnych | dialog bywa zapisany jako lista |
| Poziom nagłówka | skrypt normalizuje i pilnuje ciągłości, redaktor tylko niejasne | wymaga kontekstu dokumentu |
| Spis treści i jego wpisy | skrypt | reguły dokumentu, nie treść |
| Literówka lub błąd OCR w słowie | nikt automatycznie — zostaje | redaktor nie poprawia OCR |
| Zmiana sensu, dopisanie zdania | zabronione; walidacja odrzuca wynik | redaktor nie tworzy treści |
| Błędny JSON lub spoza schematu | skrypt odrzuca odpowiedź i zostawia wynik deterministyczny | model nie jest źródłem prawdy |
| Tłumaczenie lub zmiana języka | zabronione | język dokumentu jest parametrem |

Zasada: jeśli decyzję da się zapisać deterministycznie, robi to skrypt. Redaktor dostaje tylko
niejednoznaczne przypadki i zwraca identyfikatory, akcje, flagi lub poziomy — nigdy tekst.

## Status przenoszenia z `flow.py`

Przeniesione bez zmiany semantyki: walidacja kolejności bloków (`order_page`), naprawa tekstu
po obrazie (`image_breaks`), poziomy list (`list_levels`) i scalanie par (`merge_pairs`).
`build_dialogue_prompt` i `build_heading_prompt` są nowe: dotąd dialogi i nagłówki rozstrzygały
heurystyki w skryptach. Podłączenie tych builderów do `flow.py` wymaga zmian poza tym pakietem.

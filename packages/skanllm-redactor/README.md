# skanllm-redactor

Prompty redaktora AI dla skanLLM. Pakiet nie woła modelu ani nie importuje reszty aplikacji — buduje
tekst instrukcji i schemat JSON, więc testuje się go bez serwera i bez Ramalama.

Redaktor nigdy nie przepisuje treści. Zwraca wyłącznie identyfikatory, akcje, flagi lub poziomy
jako jeden obiekt JSON; walidację wyniku robi skrypt.

## Struktura i API

```text
src/skanllm_redactor/
  __init__.py   # publiczne API i __version__
  rules.py      # SYSTEM_RULES, TASK_RULES, SCHEMAS, system_prompt(), schema_block()
  prompts.py    # build_*_prompt()
tests/test_prompts.py
```

| Funkcja | Wejście | Odpowiedź modelu |
| --- | --- | --- |
| `build_reorder_prompt(blocks, page=..., size=..., language="pl")` | `{"id", "bbox", "text"}` | `{"order": [ids]}` |
| `build_merge_prompt(pairs, language="pl")` | `{"id", "left", "right"}` | `{"reject": [ids]}` |
| `build_image_break_prompt(items, language="pl")` | `{"id", "before", "after"}` | `{"actions": [{"id", "action"}]}` |
| `build_list_prompt(groups, language="pl")` | `{"id", "items": [...]}` | `{"groups": [{"id", "levels"}]}` |
| `build_dialogue_prompt(groups, language="pl")` | `{"id", "items": [...]}` | `{"groups": [{"id", "dialogue"}]}` |
| `build_heading_prompt(blocks, previous_level=0, language="pl")` | `{"id", "text"}` | `{"headings": [{"id", "level"}]}` |

`language` domyślnie wynosi `"pl"`. Dostępne są też stałe `SYSTEM_RULES`, `TASK_RULES[zadanie]`,
`SCHEMAS[zadanie]`, `system_prompt(zadanie)` i `schema_block(zadanie)`.

## Dodanie instrukcji

1. Dopisz zadanie do `TASK_RULES` i schemat do `SCHEMAS` w `src/skanllm_redactor/rules.py`.
2. Dodaj `build_<zadanie>_prompt(...)` w `prompts.py`, wołające `_prompt("<zadanie>", language, payload)`.
3. Wyeksportuj funkcję w `__init__.py` i `__all__`.
4. Dopisz builder do `builders()` w `tests/test_prompts.py` (testy sprawdzają kompletność zadań).

Prompt musi być uniwersalny — bez tytułów, nazw wydawnictw i przykładów z jednego dokumentu.

## Testy

```bash
cd packages/skanllm-redactor
PYTHONPATH=src ../../.venv/bin/python -m unittest discover -s tests -q
```

Zasada: decyzje deterministyczne robią skrypty w `flow.py`; redaktor dostaje tylko niejednoznaczne
przypadki i nigdy nie zmienia treści ani języka dokumentu.

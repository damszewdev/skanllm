# skanLLM — backend

[![Build AppImage](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml/badge.svg)](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml)

Minimalny backend do lokalnego OCR skanów i PDF-ów, z poprawkami skryptowymi, opcjonalnym redaktorem AI i eksportem do Markdown, HTML, przeszukiwalnego PDF, DOCX, ODT, EPUB lub DocLang. Dziewięć silników działa na jednej ścieżce CPU/GPU, bez chmury i bez kluczy API, chyba że wybierzesz Chrome Lens. Licencja MIT.

To repozytorium zawiera wyłącznie pakiet backendu i CLI (`skanllm`) dla użytkowników CLI i agentów. Dwa frontendy desktopowe są w osobnych repozytoriach:

- **Frontend Qt** — [`damszewdev/skanllm-qt`](https://github.com/damszewdev/skanllm-qt) (polecenie `skanllm-qt`, UI PySide6, wpis w menu, pakowanie AppImage). Nazwa w menu programów to **skanLLM**.
- **Frontend NativeShell** — [`damszewdev/skanLLM-nsh`](https://github.com/damszewdev/skanLLM-nsh) (pełny port layoutu Qt w NSH TSX dla GPUI i Linux GTK, nazwa w menu **skanLLM**).

[English](README.md) · [Dokumentacja CLI](docs/CLI.pl.md) · [Notatki architektury](PROJECT.md) · [Zasady UX Qt](https://github.com/damszewdev/skanllm-qt/blob/main/docs/UX.md) · [Benchmark](bench/COMPARISON.md)

## Jak działa program

![Działanie skanLLM](docs/workflow.pl.png)

`clean OCR/` zawsze przechowuje surowy wynik wybranego silnika. `redaction/` dostaje HTML po redakcji i opcjonalny `.dclg` DocLang; `export/` dostaje wybrany format końcowy. Ukryte `.skanllm-session/`, `.skanllm-archive/` i `.skanllm-workflow/` trzymają surowe strony, dzienniki sesji i checkpointy wznowienia; `skanllm recover` odbudowuje dokumenty z checkpointów. Wstrzymane przebiegi i awarie wznawiają się od ostatniej zapisanej strony/etapu. Duże PDF-y są przetwarzane strona po stronie lub w partiach.

## Szybki start

Wymagania: Python 3.11+, [Ramalama](https://ramalama.ai/) 0.26+ oraz Podman/Docker dla Suryi/LightOnOCR/Chandra; GPU jest opcjonalne. Dla OCRia/PaddleOCR/Pleias/Myna wystarczą Python i ONNX Runtime (biblioteka jest w AppImage).

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[pdf]'               # backend CLI (Python 3.11–3.14 dla warstwy PDF)
.venv/bin/skanllm doctor
.venv/bin/skanllm serve --detach                # Surya przez Ramalemę; pomiń dla silników lokalnych
.venv/bin/skanllm ocr dokument.pdf --format pdf
```

`serve` pobiera Suryę i uruchamia `http://127.0.0.1:8080/v1`; `stop` go zatrzymuje. Pakiet backendu nie ma zależności PySide6/Qt, a `skanllm` nie uruchamia niejawnie GUI; `skanllm desktop` i `skanllm-desktop` zostały usunięte.

Frontend desktop instaluje się osobno:

```bash
# frontend Qt (sąsiedni checkout damszewdev/skanllm-qt)
.venv/bin/pip install -e '../skanllm-qt'
.venv/bin/skanllm-qt

# frontend NativeShell (sąsiedni checkout damszewdev/skanLLM-nsh)
cd ../skanLLM-nsh && nsh check && nsh test && nsh run
```

AppImage zawiera backend CLI (`skanllm`) i frontend Qt (`skanllm-qt`): `./skanllm-0.5.12-x86_64.AppImage` otwiera UI Qt, a `./skanllm-0.5.12-x86_64.AppImage ocr …` uruchamia backend CLI. Przy pierwszym uruchomieniu kreator Qt wykrywa CPU, RAM i GPU, rekomenduje silnik OCR i model redakcji AI dla tego sprzętu i pozwala wybrać oba. Ze źródeł potrzebne są: `pandoc` do DOCX/ODT/EPUB, `caesiumclt` do WebP i `djvulibre` do DjVu. Dodatek `[pdf]` instaluje `ocrgraft` (Apache-2.0) do eksportu przeszukiwalnego PDF; wymaga na razie Pythona 3.11–3.14, bo `onnxruntime` nie ma jeszcze koła dla 3.15, i jest dołączony w AppImage.

## CLI

Pełne flagi, kody wyjścia i rozwiązywanie problemów: [`docs/CLI.pl.md`](docs/CLI.pl.md).

```bash
skanllm ocr dokument.pdf                      # pojedynczy plik
skanllm ocr ./skany -o wynik                  # folder: pliki per dokument + index + scalony
skanllm ocr dokument.pdf --format epub        # format końcowy od razu
skanllm ocr dokument.pdf --format pdf         # przeszukiwalny PDF z warstwą OCR
skanllm ocr dokument.pdf --engine paddle --no-edit --no-fix
skanllm ocr dokument.pdf --engine chrome-lens --no-export
skanllm ocr dokument.pdf --events             # postęp NDJSON dla agentów/frontendów
skanllm ocr dokument.pdf --manage-server      # automatyczne uruchamianie/zwalnianie lokalnego modelu
skanllm run skany/ -o wynik --format pdf --events --manage-server
skanllm info --json                           # silniki, redaktor, rekomendacja sprzętowa
skanllm ready output/ksiazka.html -o out --format docx
skanllm edit output/ksiazka.dclg --editor nanbeige-4.3-3b
skanllm export output/ksiazka.dclg --format epub
skanllm models list
skanllm models install paddle
skanllm models install pleias
skanllm models install pleias-extended
skanllm models install myna
skanllm models install ocria --accept-license
```

Obsługiwane wejścia: PDF, DjVu, PNG, JPG/JPEG, GIF, WEBP, TIFF/TIF, BMP. Folder daje osobny plik na każde wejście, `export/index.md` i scalony dokument nazwany jak folder; `--no-batch` tworzy jeden scalony dokument. Istniejące wyniki są pomijane, chyba że podasz `--overwrite`. `--no-export` zatrzymuje się po OCR/edycji z samym `.dclg`; `ready`, `edit` i `export` działają na HTML/DocLang bez OCR.

## Silniki

| Silnik | `--engine` | Serwer / sieć | Uwagi |
| --- | --- | --- | --- |
| **Surya 2.5 Q8_0** (domyślny) | `surya` | Ramalama, lokalnie | Układ, tabele, wycinki grounding |
| **LightOnOCR 3 Q4_K_M** | `lighton` | Ramalama, lokalnie | Tekst/reflow lub bloki z groundingiem; spekulacja MTP |
| **Chandra OCR 2 IQ4_NL** | `chandra` | Ramalama, lokalnie | Bloki układu, tabele, matematyka i 90+ języków; spekulacja MTP |
| **Chrome Lens** | `chrome-lens` | Chmura, obrazy trafiają do Google | Geometria akapitów, bez groundingu |
| **OCRia-nano** | `ocria` | Brak, CPU | LiteParse; instalacja z `--accept-license` (~134 MB) |
| **PaddleOCR** | `paddle` | Brak, CPU ONNX | Układ + detekcja + rozpoznawanie (~270 MB) |
| **Pleias-OCR** | `pleias` | Brak, CPU ONNX | Modularny model 28M (~110 MB) |
| **Pleias-OCR-Extended** | `pleias-extended` | Brak, CPU ONNX | 60M + leniwe czytniki pisma/specjalistyczne (~233 MB) |
| **Myna OCR 1.1.0** | `myna` | Brak, CPU ONNX | Kompaktowy parser dokumentów: warstwa tekstu, układ, tabele i matematyka (~70 MB) |

Modele pobierzesz i usuniesz przez `skanllm models` albo Menedżer modeli we frontendzie. AppImage zawiera bibliotekę ONNX Runtime; ze źródeł zainstaluj ONNX Runtime lub ustaw `SKANLLM_ONNXRUNTIME_LIB=/ścieżka/do/libonnxruntime.so`. Myna pobiera na żądanie koło `myna_ocr` oraz przypięty pakiet modelu z Hugging Face. Domyślne DPI renderowania PDF to 192 (`--dpi`). Grounding jest domyślnie włączony tam, gdzie jest wspierany (ilustracje Suryi, obrazy LightOnOCR i Chandra). Redaktor AI używa domyślnie **LFM3 1.7B** albo **Nanbeige 4.3 3B**; długie książki są redagowane w częściach po 300 stron (`SKANLLM_LLM_MAX_PAGES`, `0` wyłącza poprawki LLM).

## Formaty, redakcja i ponowny eksport

- `--fix/--no-fix` steruje wszystkimi poprawkami skryptowymi; każda poprawka ma własną flagę `--flaga/--no-flaga` (czyszczenie tokenów, nagłówki żywe, metadane, scalanie list/tabel, kolejność XY-cut, spis treści, przebiegi LLM). `--edit/--no-edit` steruje redaktorem AI; `--editor` wybiera model.
- Każdy eksport zapisuje też zwalidowany DocLang `.dclg` w `redaction/` (przełącznik `--doclang/--no-doclang`; edytowany HTML jest zawsze zachowany). `skanllm doclang`, `skanllm shrink` i `skanllm recover` służą do ponownego eksportu i naprawy bez powtarzania OCR.
- `--format pdf` nakłada surowy tekst OCR stron na oryginalne skany przez `ocrgraft` (`fill=False`), więc niewidoczna warstwa tekstowa zgadza się ze skanem nawet po poprawkach/redakcji. Bez `--batch` wszystkie pliki sesji są scalane w jeden przeszukiwalny PDF; z `--batch` każdy obraz i każdy dokument dostaje własny PDF. Wejściem mogą być PDF-y, DjVu i obrazy; gotowe importy HTML/DocLang nie mają skanu do nałożenia.
- Frontend Qt daje przycisk „Pełny przebieg” (OCR/import → poprawki/redaktor → eksport) z checkpointami, pauzą/wznowieniem i paskami postępu oraz osobne przyciski ręczne, metadane i powiadomienia o zakończeniu etapu. Zobacz [repozytorium Qt](https://github.com/damszewdev/skanllm-qt).

## Rozwój

```text
packages/skanllm-core/        wspólna biblioteka OCR/edycji/eksportu (skanllm_core)
packages/skanllm-cli/         minimalny backend CLI dla CLI/agentów (skanllm_cli, polecenie skanllm)
packages/skanllm-redactor/    reguły promptów redaktora AI (skanllm_redactor)
packages/skanllm-scripts/     narzędzia validate, export, toc, stats (skanllm_scripts)
tests/                        testy jednostkowe backendu
docs/                         dokumentacja CLI (angielska i polska)
bench/                        pętla benchmarku replay OCR
```

Testy: `.venv/bin/python -m unittest discover -s tests -q`. `tests/test_model_proof.py` sprawdza każdy zainstalowany silnik OCR na jednym przykładowym pliku dla każdego obsługiwanego formatu (`tests/model_proof/`, oczekiwany tekst w `expected.txt`); silniki bez modeli/środowiska są pomijane, a Chrome Lens wymaga `SKANLLM_PROOF_CLOUD=1`. Narzędzia naprawcze: `skanllm-scripts validate plik.dclg`, `skanllm-scripts toc plik.html`. Testy frontendów są w ich repozytoriach (`skanllm-qt`: `QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -q`; `skanLLM-nsh`: `nsh check && nsh test`).

## Wydania

Wydania to wyłącznie AppImage. Workflow wydania mieszka w tym repozytorium (`.github/workflows/appimage.yml`): po tagu `v*` pobiera pasujący tag z `damszewdev/skanllm-qt`, buduje AppImage skryptami z repozytorium Qt, uruchamia testy backendu i Qt, podpisuje AppImage przez GPG i wgrywa `.AppImage`, podpis `.asc` oraz sumę kontrolną do [GitHub Releases](https://github.com/damszewdev/skanllm/releases). Lokalnie użyj `../skanllm-qt/scripts/build_appimage.sh` ze `SKANLLM_BACKEND` wskazującym to repozytorium (lub sąsiedni checkout). Wynik: `dist/skanllm-<wersja>-x86_64.AppImage`. Weryfikacja: `gpg --import skanllm-signing-key.asc` oraz `gpg --verify skanllm-<wersja>-x86_64.AppImage.asc skanllm-<wersja>-x86_64.AppImage`; klucz publiczny jest w [repozytorium Qt](https://github.com/damszewdev/skanllm-qt/blob/main/packaging/appimage-signing-key.asc).

## Licencja

Kod jest na MIT ([`LICENSE`](LICENSE)). Kod Suryi jest na Apache 2.0, a jej wagi GGUF na zmodyfikowanej licencji OpenRAIL-M; wagi Chandra OCR 2 na OpenRAIL-M; PP-DocLayoutV4/PP-OCRv6 na Apache 2.0; pakiety Pleias-OCR na MIT; Myna OCR i jej wagi na Apache 2.0; ocrgraft na Apache 2.0; ONNX Runtime na MIT. OCR może się mylić — sprawdź wynik przed publikacją.

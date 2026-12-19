# skanLLM

[![Build AppImage](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml/badge.svg)](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml)

Lokalny OCR skanów i PDF-ów z poprawkami skryptów, opcjonalnym redaktorem AI i eksportem do Markdown, HTML, przeszukiwalnego PDF, DOCX, ODT, EPUB lub DocLang. Osiem silników działa na jednej ścieżce CPU/GPU, bez chmury i bez kluczy API — chyba że wybierzesz Chrome Lens. Licencja MIT.

[English version](README.md) · [Dokumentacja CLI](docs/CLI.pl.md) · [Notatki architektury](PROJECT.md) · [Zasady UX](docs/UX.md) · [Benchmark](bench/COMPARISON.md)

## Jak działa program

![Działanie skanLLM](docs/workflow.pl.png)

Repozytorium ma trzy osobne części na jednym `skanllm_core`:

- **skanLLM** (`skanllm`) — minimalny backend dla CLI i agentów (bez zależności Qt).
- **skanLLM-qt** (`skanllm-qt`) — dotychczasowy frontend PySide6.
- **skanLLM-nativeshell** (`packages/skanllm-nativeshell`) — frontend NativeShell (NSH) w TSX; nazwa w menu programów zostaje **skanLLM**.

`clean OCR/` zawsze przechowuje surowy wynik wybranego silnika. `redaction/` dostaje HTML po redakcji i opcjonalny `.dclg` DocLang; `export/` dostaje wybrany format końcowy. Ukryte `.skanllm-session/`, `.skanllm-archive/` i `.skanllm-workflow/` trzymają surowe strony, dzienniki sesji i checkpointy wznowienia; `skanllm recover` odbudowuje dokumenty z checkpointów. Wstrzymane przebiegi i awarie wznawiają się od ostatniej zapisanej strony/etapu. Duże PDF-y są przetwarzane strona po stronie lub w partiach.

## Szybki start

Wymagania: Python 3.11+, [Ramalama](https://ramalama.ai/) 0.26+ oraz Podman/Docker dla Suryi/LightOnOCR/Chandra; GPU jest opcjonalne. Dla OCRia/PaddleOCR/Pleias wystarczą Python i ONNX Runtime (biblioteka jest w AppImage).

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[pdf]'               # backend CLI (Python 3.11–3.14 dla warstwy PDF)
.venv/bin/pip install -e packages/skanllm-qt    # frontend Qt
.venv/bin/skanllm doctor
.venv/bin/skanllm serve --detach                # Surya przez Ramalemę; pomiń dla silników lokalnych
.venv/bin/skanllm-qt                            # UI Qt
```

`serve` pobiera Suryę i uruchamia `http://127.0.0.1:8080/v1`; `stop` go zatrzymuje. AppImage wykonuje te same polecenia wprost: `./skanllm-0.5.3-x86_64.AppImage` otwiera UI Qt, a `./skanllm-0.5.3-x86_64.AppImage ocr …` uruchamia backend CLI; w AppImage `skanllm` to CLI, a `skanllm-qt` otwiera UI Qt. Frontend NativeShell: `cd packages/skanllm-nativeshell && nsh check && nsh test && nsh run`. Przy pierwszym uruchomieniu kreator Qt wykrywa CPU, RAM i GPU, rekomenduje silnik OCR i model redakcji AI dla tego sprzętu i pozwala wybrać oba. Ze źródeł potrzebne są: `pandoc` do DOCX/ODT/EPUB, `caesiumclt` do WebP i `djvulibre` do DjVu. Dodatek `[pdf]` instaluje `ocrgraft` (Apache-2.0) do eksportu przeszukiwalnego PDF; wymaga na razie Pythona 3.11–3.14, bo `onnxruntime` nie ma jeszcze koła dla 3.15, i jest dołączony w AppImage.

## CLI

Wszystkie flagi, kody wyjścia i diagnostyka: [`docs/CLI.pl.md`](docs/CLI.pl.md).

```bash
skanllm ocr dokument.pdf                      # pojedynczy plik
skanllm ocr ./skany -o wynik                  # folder: osobne pliki + index + scalony
skanllm ocr dokument.pdf --format epub        # od razu format końcowy
skanllm ocr dokument.pdf --format pdf         # przeszukiwalny PDF z warstwą OCR
skanllm ocr dokument.pdf --engine paddle --no-edit --no-fix
skanllm ocr dokument.pdf --engine chrome-lens --no-export
skanllm ready output/ksiazka.html -o out --format docx
skanllm edit output/ksiazka.dclg --editor nanbeige-4.3-3b
skanllm export output/ksiazka.dclg --format epub
skanllm models list
skanllm models install paddle
skanllm models install pleias
skanllm models install pleias-extended
skanllm models install ocria --accept-license
skanllm-qt                                     # frontend Qt
```

Po podziale wywołania CLI się zmieniły: `skanllm` to teraz wyłącznie backend (`skanllm desktop` i `skanllm-desktop` zniknęły), `skanllm-qt` otwiera UI Qt, a frontend NativeShell uruchamia się przez `nsh run` w `packages/skanllm-nativeshell` (albo pakuje jako `skanLLM`). Backend udostępnia też `--events` (postęp NDJSON dla agentów) i `--manage-server` (automatyczne uruchamianie/zwalnianie lokalnego modelu).

Obsługiwane wejścia: PDF, DjVu, PNG, JPG/JPEG, GIF, WEBP, TIFF/TIF, BMP. Folder daje osobny plik na każde wejście, `export/index.md` i scalony dokument nazwany jak folder; `--no-batch` tworzy jeden scalony dokument. Istniejące wyniki są pomijane, chyba że podasz `--overwrite`. `--no-export` zatrzymuje się po OCR/edycji z samym `.dclg`; `ready`, `edit` i `export` działają na HTML/DocLang bez OCR.

## Silniki

| Silnik | `--engine` | Serwer / sieć | Uwagi |
| --- | --- | --- | --- |
| **Surya 2.5 Q8_0** (domyślny) | `surya` | Ramalama, lokalnie | Układ, dekoder tabel, wycinki ilustracji (grounding) |
| **LightOnOCR 3 Q4_K_M** | `lighton` | Ramalama, lokalnie | Tekst/reflow albo bloki z grounding; spekulacja MTP |
| **Chandra OCR 2 IQ4_NL** | `chandra` | Ramalama, lokalnie | Bloki układu, tabele, wzory i 90+ języków; spekulacja MTP |
| **Chrome Lens** | `chrome-lens` | Chmura, obrazy trafiają do Google | Geometria akapitów, bez groundingu |
| **OCRia-nano** | `ocria` | Brak, CPU | Runtime LiteParse; instalacja z `--accept-license` (~134 MB) |
| **PaddleOCR** | `paddle` | Brak, CPU ONNX | Układ + detekcja + rozpoznawanie (~270 MB) |
| **Pleias-OCR** | `pleias` | Brak, CPU ONNX | Modularny model 28M (~110 MB) |
| **Pleias-OCR-Extended** | `pleias-extended` | Brak, CPU ONNX | 60M + leniwe czytniki pisma odręcznego/specjalistyczne (~233 MB) |

Modele pobierzesz i usuniesz w Ustawienia → Modele albo przez `skanllm models`. AppImage zawiera bibliotekę ONNX Runtime C; ze źródeł zainstaluj ONNX Runtime lub wskaż `SKANLLM_ONNXRUNTIME_LIB=/ścieżka/libonnxruntime.so`. Domyślne DPI renderowania PDF to 192 (`--dpi`). Grounding jest domyślnie włączony tam, gdzie jest obsługiwany (ilustracje Suryi, obrazy LightOnOCR i Chandra). Redaktor AI używa domyślnie **LFM3 1.7B** albo **Nanbeige 4.3 3B**; długie książki są edytowane w blokach po 300 stron (`SKANLLM_LLM_MAX_PAGES`, `0` wyłącza poprawki LLM).

## Formaty, edycja i ponowny eksport

- `--fix/--no-fix` steruje wszystkimi poprawkami skryptów; każda ma własną flagę `--flaga/--no-flaga` (tokeny, żywa pagina, metadane, scalanie list/tabel, kolejność XY-cut, spis treści, przebiegi LLM). `--edit/--no-edit` steruje redaktorem AI; `--editor` wybiera model.
- Każdy eksport zapisuje też walidowany `.dclg` DocLang w `redaction/` (przełącznik `--doclang/--no-doclang`; HTML po redakcji zawsze zostaje). Do ponownego eksportu i naprawy bez OCR służą `skanllm doclang`, `skanllm shrink` i `skanllm recover`.
- `--format pdf` nakłada surowy tekst OCR per strona z powrotem na oryginalne skany przez `ocrgraft` (`fill=False`), więc niewidoczna warstwa tekstowa pasuje do skanu nawet po poprawkach/redakcji. Bez `--batch` wszystkie pliki sesji są scalane w jeden przeszukiwalny PDF; z `--batch` każdy obraz i każdy dokument dostaje osobny przeszukiwalny PDF. Źródła to PDF, DjVu i obrazy; gotowy import HTML/DocLang nie ma skanu do nałożenia.
- Desktop: „Pełny przebieg” jednym kliknięciem robi OCR/import → poprawki/redaktor → eksport, z checkpointami, pauzą/wznowieniem i paskami postępu. Osobne przyciski zostają do ręcznej kontroli. Ustawienia przechowują silnik, poprawki, model redaktora, folder/format wyjściowy; metadane (tytuł, autor, wydawca, rok, ISBN/DOI, język, okładka) ustawiasz na przebieg. Powiadomienia desktop są tylko po zakończeniu etapu.

## Rozwój

```text
packages/skanllm-core/        wspólna biblioteka OCR/edycji/eksportu (skanllm_core)
packages/skanllm-cli/         minimalny backend CLI dla CLI/agentów (skanllm_cli, polecenie skanllm)
packages/skanllm-qt/          frontend Qt (skanllm_qt, polecenie skanllm-qt)
packages/skanllm-nativeshell/ frontend NativeShell w TSX (nsh, nazwa w menu skanLLM)
packages/skanllm-redactor/    reguły promptów redaktora AI (skanllm_redactor)
packages/skanllm-scripts/     narzędzia validate, export, toc, stats (skanllm_scripts)
tests/                        testy jednostkowe
docs/                         dokumentacja CLI (angielska i polska)
bench/                        pętla benchmarku replay OCR
```

Testy: `.venv/bin/python -m unittest discover -s tests -q` oraz `cd packages/skanllm-nativeshell && nsh check && nsh test`. `tests/test_model_proof.py` sprawdza każdy zainstalowany silnik OCR na jednym pliku próbnym dla każdego obsługiwanego formatu wejścia (`tests/model_proof/`, oczekiwany tekst w `expected.txt`); silniki bez modeli/runtime są pomijane, a Chrome Lens wymaga `SKANLLM_PROOF_CLOUD=1`. Narzędzia naprawy: `skanllm-scripts validate plik.dclg`, `skanllm-scripts toc plik.html`.

Wydania zawierają tylko AppImage: zbuduj przez `scripts/build_appimage.sh` lub workflow `.github/workflows/appimage.yml`; wynik to `dist/skanllm-<wersja>-x86_64.AppImage` z podpisem GPG `.asc`. Weryfikacja: `gpg --import skanllm-signing-key.asc` oraz `gpg --verify skanllm-<wersja>-x86_64.AppImage.asc skanllm-<wersja>-x86_64.AppImage`. Klucz publiczny: [`packaging/appimage-signing-key.asc`](packaging/appimage-signing-key.asc). Wydania: [GitHub Releases](https://github.com/damszewdev/skanllm/releases).

## Licencja

Kod jest na licencji MIT ([`LICENSE`](LICENSE)). Kod Suryi — Apache 2.0, a wagi GGUF mają zmodyfikowaną licencję OpenRAIL-M; wagi Chandra OCR 2 — OpenRAIL-M; PP-DocLayoutV4/PP-OCRv6 — Apache 2.0; pakiety Pleias-OCR — MIT; ocrgraft — Apache 2.0; ONNX Runtime — MIT. OCR może się mylić — wynik zweryfikuj przed publikacją.

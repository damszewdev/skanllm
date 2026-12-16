# skanLLM

[![Build AppImage](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml/badge.svg)](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml)

Lokalny OCR skanów i PDF-ów z poprawkami skryptów, opcjonalnym redaktorem AI i eksportem do Markdown, HTML, DOCX, ODT, EPUB lub DocLang. Siedem silników działa na jednej ścieżce CPU/GPU, bez chmury i bez kluczy API — chyba że wybierzesz Chrome Lens. Licencja MIT.

[English version](README.md) · [Dokumentacja CLI](docs/CLI.pl.md) · [Notatki architektury](PROJECT.md) · [Benchmark](bench/COMPARISON.md)

## Jak działa program

```text
  PDF / DjVu / obraz / folder                   gotowy .html / .dclg
               │                                            │
               ▼                                            │
  ┌──────────────────────────────┐                          │
  │ Silnik OCR                   │  Surya, LightOnOCR,      │
  │ clean OCR/<nazwa>.html       │  Chrome Lens, OCRia,     │
  └──────────────┬───────────────┘  PaddleOCR, Pleias       │
                 └──────────────────────────┬───────────────┘
                                            ▼
  ┌──────────────────────────────────────────────────────────────────┐
  │ Poprawki: skrypty + opcjonalny redaktor AI                       │
  │ checkpointy w .skanllm-workflow/, pauza / wznowienie             │
  └──────────────────────────────────┬───────────────────────────────┘
                                     ▼
  ┌──────────────────────────────────────────────────────────────────┐
  │ redaction/<nazwa>.html  (+ .dclg przy „Eksportuj DocLang”)       │
  │ export/<nazwa>.md .html .docx .odt .epub  (format końcowy)       │
  └──────────────────────────────────────────────────────────────────┘
```

`clean OCR/` zawsze przechowuje surowy wynik wybranego silnika. `redaction/` dostaje HTML po redakcji i opcjonalny `.dclg` DocLang; `export/` dostaje wybrany format końcowy. Ukryte `.skanllm-session/`, `.skanllm-archive/` i `.skanllm-workflow/` trzymają surowe strony, dzienniki sesji i checkpointy wznowienia; `skanllm recover` odbudowuje dokumenty z checkpointów. Wstrzymane przebiegi i awarie wznawiają się od ostatniej zapisanej strony/etapu. Duże PDF-y są przetwarzane strona po stronie lub w partiach.

## Szybki start

Wymagania: Python 3.11+, [Ramalama](https://ramalama.ai/) 0.26+ oraz Podman/Docker dla Suryi/LightOnOCR; GPU jest opcjonalne. Dla OCRia/PaddleOCR/Pleias wystarczą Python i ONNX Runtime (biblioteka jest w AppImage).

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[desktop]'
.venv/bin/skanllm doctor
.venv/bin/skanllm serve --detach     # Surya przez Ramalemę; pomiń dla silników lokalnych
.venv/bin/skanllm desktop
```

`serve` pobiera Suryę i uruchamia `http://127.0.0.1:8080/v1`; `stop` go zatrzymuje. AppImage wykonuje te same polecenia wprost: `./skanllm-0.5.0-x86_64.AppImage ocr …` (bez argumentów otwiera UI desktop). Ze źródeł potrzebne są: `pandoc` do DOCX/ODT/EPUB, `caesiumclt` do WebP i `djvulibre` do DjVu.

## CLI

Wszystkie flagi, kody wyjścia i diagnostyka: [`docs/CLI.pl.md`](docs/CLI.pl.md).

```bash
skanllm ocr dokument.pdf                      # pojedynczy plik
skanllm ocr ./skany -o wynik                  # folder: osobne pliki + index + scalony
skanllm ocr dokument.pdf --format epub        # od razu format końcowy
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
```

Obsługiwane wejścia: PDF, DjVu, PNG, JPG/JPEG, GIF, WEBP, TIFF/TIF, BMP. Folder daje osobny plik na każde wejście, `export/index.md` i scalony dokument nazwany jak folder; `--no-batch` tworzy jeden scalony dokument. Istniejące wyniki są pomijane, chyba że podasz `--overwrite`. `--no-export` zatrzymuje się po OCR/edycji z samym `.dclg`; `ready`, `edit` i `export` działają na HTML/DocLang bez OCR.

## Silniki

| Silnik | `--engine` | Serwer / sieć | Uwagi |
| --- | --- | --- | --- |
| **Surya 2.5 Q8_0** (domyślny) | `surya` | Ramalama, lokalnie | Układ, dekoder tabel, wycinki ilustracji (grounding) |
| **LightOnOCR 3 Q4_K_M** | `lighton` | Ramalama, lokalnie | Tekst/reflow albo bloki z grounding; spekulacja MTP |
| **Chrome Lens** | `chrome-lens` | Chmura, obrazy trafiają do Google | Geometria akapitów, bez groundingu |
| **OCRia-nano** | `ocria` | Brak, CPU | Runtime LiteParse; instalacja z `--accept-license` (~134 MB) |
| **PaddleOCR** | `paddle` | Brak, CPU ONNX | Układ + detekcja + rozpoznawanie (~270 MB) |
| **Pleias-OCR** | `pleias` | Brak, CPU ONNX | Modularny model 28M (~110 MB) |
| **Pleias-OCR-Extended** | `pleias-extended` | Brak, CPU ONNX | 60M + leniwe czytniki pisma odręcznego/specjalistyczne (~233 MB) |

Modele pobierzesz i usuniesz w Ustawienia → Modele albo przez `skanllm models`. AppImage zawiera bibliotekę ONNX Runtime C; ze źródeł zainstaluj ONNX Runtime lub wskaż `SKANLLM_ONNXRUNTIME_LIB=/ścieżka/libonnxruntime.so`. Domyślne DPI renderowania PDF to 192 (`--dpi`). Grounding jest domyślnie włączony tam, gdzie jest obsługiwany (ilustracje Suryi, obrazy LightOnOCR). Redaktor AI używa domyślnie **LFM3 1.7B** albo **Nanbeige 4.3 3B**; długie książki są edytowane w blokach po 300 stron (`SKANLLM_LLM_MAX_PAGES`, `0` wyłącza poprawki LLM).

## Formaty, edycja i ponowny eksport

- `--fix/--no-fix` steruje wszystkimi poprawkami skryptów; każda ma własną flagę `--flaga/--no-flaga` (tokeny, żywa pagina, metadane, scalanie list/tabel, kolejność XY-cut, spis treści, przebiegi LLM). `--edit/--no-edit` steruje redaktorem AI; `--editor` wybiera model.
- Każdy eksport zapisuje też walidowany `.dclg` DocLang w `redaction/` (przełącznik `--doclang/--no-doclang`; HTML po redakcji zawsze zostaje). Do ponownego eksportu i naprawy bez OCR służą `skanllm doclang`, `skanllm shrink` i `skanllm recover`.
- Desktop: „Pełny przebieg” jednym kliknięciem robi OCR/import → poprawki/redaktor → eksport, z checkpointami, pauzą/wznowieniem i paskami postępu. Osobne przyciski zostają do ręcznej kontroli. Ustawienia przechowują silnik, poprawki, model redaktora, folder/format wyjściowy; metadane (tytuł, autor, wydawca, rok, ISBN/DOI, język, okładka) ustawiasz na przebieg. Powiadomienia desktop są tylko po zakończeniu etapu.

## Rozwój

```text
packages/skanllm-core/     adaptery silników/redaktora, pipeline, runner, DocLang, eksport (skanllm_core)
packages/skanllm-app/      desktop Qt i CLI (skanllm_app)
packages/skanllm-redactor/ reguły promptów redaktora AI (skanllm_redactor)
packages/skanllm-scripts/  narzędzia validate, export, toc, stats (skanllm_scripts)
tests/                     testy jednostkowe
docs/                      dokumentacja CLI (angielska i polska)
bench/                     pętla benchmarku replay OCR
```

Testy: `.venv/bin/python -m unittest discover -s tests -q`. Narzędzia naprawy: `skanllm-scripts validate plik.dclg`, `skanllm-scripts toc plik.html`.

Wydania zawierają tylko AppImage: zbuduj przez `scripts/build_appimage.sh` lub workflow `.github/workflows/appimage.yml`; wynik to `dist/skanllm-<wersja>-x86_64.AppImage` z podpisem GPG `.asc`. Weryfikacja: `gpg --import skanllm-signing-key.asc` oraz `gpg --verify skanllm-<wersja>-x86_64.AppImage.asc skanllm-<wersja>-x86_64.AppImage`. Klucz publiczny: [`packaging/appimage-signing-key.asc`](packaging/appimage-signing-key.asc). Wydania: [GitHub Releases](https://github.com/damszewdev/skanllm/releases).

## Licencja

Kod jest na licencji MIT ([`LICENSE`](LICENSE)). Kod Suryi — Apache 2.0, a wagi GGUF mają zmodyfikowaną licencję OpenRAIL-M; PP-DocLayoutV4/PP-OCRv6 — Apache 2.0; pakiety Pleias-OCR — MIT; ONNX Runtime — MIT. OCR może się mylić — wynik zweryfikuj przed publikacją.

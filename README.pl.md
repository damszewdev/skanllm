# skanLLM

[![Build AppImage](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml/badge.svg)](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml)

Lokalny OCR skanów i PDF-ów: Surya 2.5, LightOnOCR 3 albo Chrome Lens. Domyślnie wszystko działa na Twojej maszynie, bez chmury i kluczy API. Wynik zapiszesz jako Markdown, HTML, DOCX, ODT lub EPUB, a obok zawsze powstaje walidowany DocLang XML. Licencja MIT, status: 0.4.x, aktywnie rozwijany.

[English version](README.md)

**Dlaczego to, a nie OCR w chmurze:** dokumenty nie opuszczają maszyny, działa też na CPU (GPU tylko przyspiesza), a po rozpoznaniu skrypty i redaktor AI poprawiają kolejność czytania, żywą paginę, listy i spis treści. Na 15-stronicowym zestawie benchmarkowym CER spada z 0,134 do 0,030 bez ponownego OCR — szczegóły w [`bench/results/COMPARISON.md`](bench/results/COMPARISON.md).

## Szybki start

Wymagania: Python 3.11+, [Ramalama](https://ramalama.ai/) 0.26+ oraz Podman lub Docker. GPU (AMD, NVIDIA, Intel) jest opcjonalne.

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[desktop]'
.venv/bin/skanllm doctor
.venv/bin/skanllm serve --detach
.venv/bin/skanllm desktop
```

Dalej używamy skrótu `skanllm`. W świeżym venv aktywuj go (`source .venv/bin/activate`) albo pisz `.venv/bin/skanllm`. `serve` pobiera model Suryi przez Ramalamę i uruchamia lokalny serwer pod `http://127.0.0.1:8080/v1`; `desktop` otwiera natywny interfejs Qt. Serwer zatrzymasz przez `skanllm stop`, a `doctor` sprawdzi zależności, model i połączenie.

## OCR z terminala

```bash
skanllm ocr dokument.pdf                  # pojedynczy plik
skanllm ocr ./skany -o wynik              # folder, przeszukiwany rekurencyjnie
skanllm ocr dokument.pdf --format epub    # od razu EPUB
```

Obsługiwane wejścia: PDF, DjVu, PNG, JPG, JPEG, GIF, WEBP, TIFF, TIF i BMP. Strony DjVu renderuje DjVuLibre (`ddjvu`); przy braku zainstaluj pakiet `djvulibre`. Kolejność plików jest naturalna (`strona2.png` przed `strona10.png`). Dla folderu powstają osobne dokumenty, `index.md` oraz scalony dokument nazwany jak folder (`skany.md` dla folderu `skany`); PDF dostaje nagłówki `## Strona N`. Istniejące wyniki są pomijane — nadpiszesz je przez `--overwrite`.

## Formaty, DocLang i ponowny eksport

```bash
skanllm ocr dokument.pdf --format html   # html, docx, odt, epub
skanllm doclang output/ksiazka.dclg --format epub
```

Przy każdym eksporcie powstaje `.dclg`: samodzielny XML z obrazami w `data:` URI, sprawdzany XSD i Schematronem. To kanoniczne źródło do późniejszego eksportu bez OCR.

W aplikacji desktopowej wybierasz dokumenty w dwóch zakładkach: „Import do OCR” oraz „Gotowy OCR (HTML/DocLang)”, gdzie kilka plików można scalić w jeden dokument. Format wyjściowy, metadane (autor, wydawca, ISBN/DOI, język, okładka) i poprawki po OCR ustawiasz w oknie głównym i w Ustawieniach; każdą poprawkę skryptu lub redaktora AI można wyłączyć osobno. DOCX, ODT i EPUB wymagają `pandoc` w `PATH` — AppImage ma go w środku.

## Silniki

- **Surya 2.5 Q8_0** — domyślny, zachowuje układ strony i wycina ilustracje (grounding).
- **LightOnOCR 3 Q4_K_M** — szybszy wariant tekstowy: `skanllm serve --detach --model 'hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M'`.
- **Chrome Lens** — opcjonalny tryb chmurowy; obrazy trafiają do Google, więc aplikacja ostrzega przed włączeniem. Nie obsługuje groundingu.

Ramalama jest potrzebna dla Suryi i LightOnOCR (uruchamia model lokalnie); Chrome Lens działa bez niej. Tryb tekstowy działa w reflow, bez współrzędnych bloków. Domyślny DPI renderingu PDF to 192 (`--dpi`). Model OCR nie jest częścią pakietu — Ramalama pobiera go osobno.

## Struktura projektu

```text
packages/
  skanllm-core/      OCR, przepływ dokumentu, DocLang, eksport (skanllm_core)
  skanllm-app/       interfejs Qt i CLI (skanllm_app)
  skanllm-redactor/  reguły redaktora AI po OCR (skanllm_redactor)
  skanllm-scripts/   validate, export, toc, stats (skanllm_scripts)
tests/               testy jednostkowe
bench/               replay benchmarku OCR: dane, baseline, diff
```

Testy: `.venv/bin/python -m unittest discover -s tests -q`. Narzędzia naprawy: `skanllm-scripts validate plik.dclg`, `skanllm-scripts toc plik.html`.

## Pakiety

- **AppImage**: `scripts/build_appimage.sh`, workflow `.github/workflows/appimage.yml`; plik `dist/skanllm-<wersja>-x86_64.AppImage`. Zawiera Qt, pandoc i caesiumclt.
- **Windows**: [`packaging/windows/README.md`](packaging/windows/README.md) — portable `.zip` z `skanLLM.exe`.
- **macOS**: [`packaging/macos/README.md`](packaging/macos/README.md) — `.app` dla arm64.

Wydania z gotowymi plikami: [Releases](https://github.com/damszewdev/skanllm/releases).

## Licencja

Kod jest na licencji MIT ([`LICENSE`](LICENSE)). Wagi [datalab-to/surya-ocr-2.5-gguf](https://huggingface.co/datalab-to/surya-ocr-2.5-gguf) mają zmodyfikowaną licencję OpenRAIL-M, a kod Suryi — Apache 2.0; warunki komercyjne sprawdź na stronie modelu. OCR może się mylić na małych lub rozmytych skanach — wynik zweryfikuj przed publikacją.

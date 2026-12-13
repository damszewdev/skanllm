# skanLLM

[![Build AppImage](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml/badge.svg)](https://github.com/damszewdev/skanllm/actions/workflows/appimage.yml)

Lokalny OCR skanów i PDF-ów: Surya 2.5, LightOnOCR 3, PaddleOCR albo Chrome Lens. Domyślnie wszystko działa na Twojej maszynie, bez chmury i kluczy API. Wynik zapiszesz jako Markdown, HTML, DOCX, ODT lub EPUB, a w `redaction/` możesz zachować walidowany DocLang XML. Licencja MIT, status: 0.4.x, aktywnie rozwijany.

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

Dalej używamy skrótu `skanllm`. W świeżym venv aktywuj go (`source .venv/bin/activate`) albo pisz `.venv/bin/skanllm`. `serve` pobiera model Suryi przez Ramalamę i uruchamia lokalny serwer pod `http://127.0.0.1:8080/v1`; `desktop` otwiera natywny interfejs Qt. Serwer zatrzymasz przez `skanllm stop`, a `doctor` sprawdzi zależności, model i połączenie. W AppImage te same polecenia działają wprost (`./skanllm-*.AppImage ocr …`) od 0.4.39; starsze wydania wymagają `./skanllm-*.AppImage python3 -m skanllm_app ocr …`.

## OCR z terminala

Pełna dokumentacja poleceń, wszystkich flag i rozwiązywania problemów: [`docs/CLI.pl.md`](docs/CLI.pl.md).

```bash
skanllm ocr dokument.pdf                  # pojedynczy plik
skanllm ocr ./skany -o wynik              # folder, przeszukiwany rekurencyjnie
skanllm ocr dokument.pdf --format epub    # od razu EPUB
skanllm ocr dokument.pdf --engine paddle --no-edit --no-fix
skanllm ocr dokument.pdf --engine chrome-lens --no-export
skanllm ready output/ksiazka.html -o out --format docx
skanllm edit output/ksiazka.dclg --editor nanbeige-4.3-3b
skanllm export output/ksiazka.dclg --format epub
skanllm models list
skanllm models install paddle
skanllm models install ocria --accept-license
skanllm models remove lighton
```

Obsługiwane wejścia: PDF, DjVu, PNG, JPG, JPEG, GIF, WEBP, TIFF, TIF i BMP. Strony DjVu renderuje DjVuLibre (`ddjvu`); przy braku zainstaluj pakiet `djvulibre`. Kolejność plików jest naturalna (`strona2.png` przed `strona10.png`). Dla folderu powstają osobne dokumenty, `export/index.md` oraz scalony dokument nazwany jak folder w `export/` (`export/skany.md` dla folderu `skany`); PDF dostaje nagłówki `## Strona N`. Istniejące wyniki są pomijane — nadpiszesz je przez `--overwrite`. `--engine` wybiera Suryę, LightOnOCR, Chrome Lens, OCRia-nano albo PaddleOCR. `--fix/--no-fix` steruje poprawkami skryptów, `--edit/--no-edit` redaktorem AI, a `--no-export` zatrzymuje się po OCR/edycji i zostawia tylko `.dclg`. `ready`, `edit` i `export` wczytują gotowy HTML/DocLang bez OCR; `models` listuje, pobiera i usuwa modele.

## Formaty, DocLang i ponowny eksport

```bash
skanllm ocr dokument.pdf --format html   # html, docx, odt, epub
skanllm doclang output/ksiazka.dclg --format epub
```

Przy każdym eksporcie powstaje `.dclg`: samodzielny XML z obrazami w `data:` URI, sprawdzany XSD i Schematronem. To kanoniczne źródło do późniejszego eksportu bez OCR.

W aplikacji desktopowej wybierasz dokumenty w dwóch zakładkach: „Import do OCR” oraz „Gotowy OCR (HTML/DocLang)”, gdzie kilka plików można scalić w jeden dokument. Przycisk „Pełny przebieg” uruchamia OCR, redakcję AI i eksport w jednej sekwencji; „Uruchom OCR”, „Uruchom redakcję AI” i „Eksportuj” pozostają osobnymi etapami do ręcznej kontroli. Pełny przebieg zapisuje checkpoint `.skanllm-workflow/` po OCR i po redakcji, pozwala wstrzymać się między etapami/stronami i oferuje wznowienie po awarii lub restarcie. Folder `clean OCR/` zawsze zawiera surowy wynik wybranego silnika OCR, sprzed poprawek i redakcji AI; HTML po redakcji trafia do `redaction/`, opcjonalny `.dclg` również (przełącznik „Eksportuj DocLang”), a wybrany format końcowy do `export/`. Format wyjściowy, metadane (autor, wydawca, ISBN/DOI, język, okładka) i poprawki po OCR ustawiasz w oknie głównym i w Ustawieniach; każdą poprawkę skryptu lub redaktora AI można wyłączyć osobno. DOCX, ODT i EPUB wymagają `pandoc` w `PATH` — AppImage ma go w środku.

## Silniki

- **Surya 2.5 Q8_0** — domyślny, zachowuje układ strony i wycina ilustracje (grounding).
- **LightOnOCR 3 Q4_K_M** — szybszy wariant tekstowy: `skanllm serve --detach --model 'hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M'`.
- **PaddleOCR lokalnie** — PP-DocLayoutV4 + PP-OCRv6 det + PP-OCRv6 rec na CPU przez ONNX Runtime. Model przewiduje klasy układu, czworokąty i kolejność czytania, a potem rozpoznaje linie tekstu. Modele (~270 MB, Apache 2.0) pobierasz w Ustawienia → Modele; bez serwera i bez chmury.
- **Chrome Lens** — opcjonalny tryb chmurowy; obrazy trafiają do Google, więc aplikacja ostrzega przed włączeniem. Używa jednego zapytania na stronę w trybie `detailed`, więc zachowuje akapity, linie i współrzędne bez dodatkowych requestów. Tabele są przepisywane jako tekst, bez odtwarzania siatki.

Ramalama jest potrzebna dla Suryi i LightOnOCR (uruchamia model lokalnie); Chrome Lens i PaddleOCR działają bez niej. Chrome Lens i PaddleOCR zachowują współrzędne bloków i kolejność czytania; LightOnOCR bez groundingu działa w czystym reflow. Domyślny DPI renderingu PDF to 192 (`--dpi`). Modele OCR nie są częścią pakietu: Ramalama pobiera Suryę, a modele PaddleOCR (~270 MB) pobierasz w Ustawienia → Modele. AppImage zawiera bibliotekę ONNX Runtime potrzebną PaddleOCR. Poza AppImage zainstaluj ONNX Runtime dla swojego systemu albo wskaż `SKANLLM_ONNXRUNTIME_LIB` na `libonnxruntime.so`.

## Struktura projektu

```text
packages/
  skanllm-core/      OCR, przepływ dokumentu, DocLang, eksport (skanllm_core)
  skanllm-app/       interfejs Qt i CLI (skanllm_app)
  skanllm-redactor/  reguły redaktora AI po OCR (skanllm_redactor)
  skanllm-scripts/   validate, export, toc, stats (skanllm_scripts)
tests/               testy jednostkowe
docs/                dokumentacja CLI (angielska i polska)
bench/               replay benchmarku OCR: dane, baseline, diff
```

Testy: `.venv/bin/python -m unittest discover -s tests -q`. Narzędzia naprawy: `skanllm-scripts validate plik.dclg`, `skanllm-scripts toc plik.html`.

## Pakiety

- **AppImage**: `scripts/build_appimage.sh`, workflow `.github/workflows/appimage.yml`; plik `dist/skanllm-<wersja>-x86_64.AppImage`. Zawiera Qt, pandoc i caesiumclt.
Wydania zawierają tylko AppImage; paczki Windows i macOS nie są już budowane. Aplikacja w Pythonie nadal działa ze źródeł na każdej platformie z Pythonem 3.11+.

Wydania z gotowymi plikami: [Releases](https://github.com/damszewdev/skanllm/releases).

## Licencja

Kod jest na licencji MIT ([`LICENSE`](LICENSE)). Wagi [datalab-to/surya-ocr-2.5-gguf](https://huggingface.co/datalab-to/surya-ocr-2.5-gguf) mają zmodyfikowaną licencję OpenRAIL-M, a kod Suryi — Apache 2.0; warunki komercyjne sprawdź na stronie modelu. Modele PP-DocLayoutV4 i PP-OCRv6 są na licencji Apache 2.0, a ONNX Runtime — MIT. OCR może się mylić na małych lub rozmytych skanach — wynik zweryfikuj przed publikacją.

# skanllm

OCR dokumentów PDF i folderów z obrazami przez Surya 2.5, lokalny LightOnOCR 3 lub Chrome Lens. Wynik można zapisać jako Markdown, HTML, DOCX, ODT lub EPUB, a obok zawsze powstaje dodatkowy DocLang XML.

## Windows i macOS

Poza AppImage repo buduje paczki portable na tagach `v*`:

- Windows: `packaging/windows/` (PyInstaller onedir, `SkanLLM.exe` + `skanllm.exe`, dołączony pandoc i caesiumclt), workflow `release-windows.yml`, artefakt `skanllm-<wersja>-windows-x86_64.zip`.
- macOS: `packaging/macos/` (PyInstaller `.app` + zip, arm64), workflow `release-macos.yml`, artefakt `skanllm-<wersja>-macos-arm64.zip`.

Model OCR (Surya przez Ramalama) nie jest bundlowany — instaluje się go osobno, a aplikacja łączy się z lokalnym serwerem. Szczegóły i znane ograniczenia (podpisywanie, Gatekeeper, SmartScreen) są w README każdego pakietu.

## Jakość OCR i pętla regresji

W repo jest `bench/` — lokalna pętla oceny na OmniParseBench, OmniDocBench i olmOCR-Bench (15 stron, CPU). Zasada: **OCR wykonuje się raz**, a kolejne iteracje to replay zapisanych bloków (`blocks.json`) przez `fix_document_flow` i ponowny diff. Re-OCR tylko przy zmianie modelu, DPI lub limitu tokenów.

Wyniki po pięciu rundach poprawek (te same bloki OCR):

| przebieg | CER | mediana CER | testy | błędy |
| --- | ---: | ---: | ---: | ---: |
| surowy OCR | 0,134 | 0,063 | 30/39 | 127 |
| po poprawkach | **0,030** | **0,019** | **31/39** | **79** |

Największe zyski: kolejność czytania w układzie wielokolumnowym (XY-cut; CER strony gazetowej 0,465 → 0,019, `column_order` 10 → 0), usuwanie tokenów specjalnych modelu (5 → 0), żywa pagina ze zmieniającą się datą (41 → 9 `extra_text`), numerowane listy przestają być nagłówkami (6 → 3 `wrong_heading_levels`). Szczegóły i taksonomia błędów: `bench/results/COMPARISON.md`, `bench/TAXONOMY.md`.

## Struktura projektu

```text
packages/
  skanllm-core/      OCR, przepływ dokumentu, DocLang, eksport (import: skanllm_core)
  skanllm-app/       interfejs Qt i CLI (import: skanllm_app)
  skanllm-redactor/  instrukcje dla modelu redaktora po OCR (import: skanllm_redactor)
  skanllm-scripts/   narzędzia naprawy OCR: validate, export, toc, stats
tests/               testy jednostkowe całego projektu
bench/               pętla benchmarkowa OCR (dane, baseline, diff)
```

Instalacja developerska: `.venv/bin/pip install -e .`. Uruchomienie: `python -m skanllm_app desktop`.
Narzędzia naprawy: `skanllm-scripts toc plik.html`, `skanllm-scripts validate plik.dclg`.

## Wymagania

- Python 3.11 lub nowszy.
- Ramalama 0.26.0 lub nowszy.
- Podman lub Docker.
- Opcjonalnie GPU AMD, NVIDIA lub Intel. Bez GPU działa CPU, ale wolniej.
- CaesiumCLT do automatycznej konwersji obrazów do WebP.
- Dostęp do internetu tylko dla pobierania modeli i opcjonalnego trybu Chrome Lens.

## Instalacja

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[desktop]'
.venv/bin/skanllm doctor
```

## Uruchomienie

Najpierw serwer:

```bash
.venv/bin/skanllm serve --detach
```

Możesz też użyć skrótu:

```bash
scripts/start_ramalama.sh
```

Potem OCR:

```bash
.venv/bin/skanllm ocr obrazy
```

Domyślny adres serwera to `http://127.0.0.1:8080/v1`. Zatrzymanie serwera:

```bash
.venv/bin/skanllm stop
```

Możesz też uruchomić serwer w pierwszym planie, bez `--detach`. Wtedy logi są widoczne na bieżąco, a `Ctrl+C` przerywa działanie.

LightOnOCR 3 Q4_K_M:

```bash
.venv/bin/skanllm serve --detach --model 'hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M'
```

Dla LightOnOCR domyślnie włączane jest spekulacyjne dekodowanie `draft-mtp`. Można je wyłączyć flagą `--no-mtp`. Strony PDF są renderowane partiami, aby duże dokumenty nie zapełniały pamięci przed OCR.

## Wejście i wynik

Jedna komenda przyjmuje pojedynczy PDF, pojedynczy obraz albo folder:

```bash
.venv/bin/skanllm ocr dokument.pdf
.venv/bin/skanllm ocr skany.pdf -o wynik
.venv/bin/skanllm ocr ./skany --output ./markdown
```

Folder jest przeszukiwany rekurencyjnie. Obsługiwane są PDF, PNG, JPG, JPEG, GIF, WEBP, TIFF, TIF i BMP. Kolejność plików jest naturalna, więc `strona2.png` występuje przed `strona10.png`.

Dla folderu wynik ma taką strukturę:

```text
output/
├── index.md
├── scany.md
├── dokument.md
└── podfolder/
    └── skan.md
```

Dla pojedynczego pliku powstaje jeden dokument Markdown. Dla folderu wszystkie zakończone dokumenty są dodatkowo scalane w `scany.md`, w naturalnej kolejności plików. `index.md` prowadzi do osobnych wyników. Dokumenty PDF otrzymują nagłówki `## Strona N`. Tabele, listy, nagłówki i wzory są konwertowane do Markdown. Bloki oznaczone jako obrazy otrzymują placeholder `*[Obraz]*`.

Istniejące pliki Markdown są pomijane, żeby nie powtarzać drogiego OCR. Aby je nadpisać:

```bash
.venv/bin/skanllm ocr obrazy --overwrite
```

Wyłączenie rekurencji:

```bash
.venv/bin/skanllm ocr obrazy --no-recursive
```

## Eksport dokumentów

Oprócz Markdownu aplikacja może tworzyć:

- HTML z układem strony, osadzonymi obrazami, tabelami i równaniami,
- DOCX i ODT jako edytowalne dokumenty,
- EPUB jako książkę z obrazami i okładką z pierwszej strony dokumentu,
- DocLang XML (`.dclg`) jako kanoniczny, walidowany artefakt do późniejszego re-eksportu.

Możesz też wczytać HTML z poprzedniego OCR przyciskiem „Wczytaj OCR (DocLang/HTML)”, przepuścić go przez Fix flow i redaktora AI, a następnie wyeksportować ponownie do Markdown, HTML, DOCX, ODT lub EPUB. Ten tryb nie wykonuje OCR od nowa. Dialogi zapisane w starym HTML jako listy punktowane są przywracane do akapitów z myślnikiem, a prawdziwe listy pozostają listami. Spis treści jest ujednolicany do części i rozdziałów, z fałszywymi nagłówkami odsuniętymi z nawigacji. Jeśli OCR zawiera skanowany spis treści, jest on zastępowany wygenerowanym w tym samym miejscu; jeśli nie, spis jest wstawiany przed pierwszą częścią lub rozdziałem. Plik wybierasz natywnym oknem systemowym (XDG/Zenity); pole nazwy wyników uzupełnia się z pierwszego wgranego dokumentu.

Przy każdym eksporcie powstaje dodatkowy plik `.dclg` DocLang: samodzielny XML z obrazami w `data:` URI, walidowany XSD i Schematron. To kanoniczne źródło do późniejszego re-eksportu:

```bash
.venv/bin/skanllm doclang output/ksiazka.dclg --format epub
```

Reguły redaktora dla DocLang: TOC tylko z `<heading>`, strony z `<page_break/>`, page header/footer poza TOC, scalanie numeru z tytułem, deduplikacja i poziomy bez przeskoków. Autorzy rozdziałów mogą być pominięci w TOC — to nie jest błąd.

Wybór dokumentów ma dwie zakładki: „Import do OCR” (skany do rozpoznania) i „Gotowy OCR (HTML/DocLang)”, gdzie można wczytać kilka plików i scalić je w jeden dokument; przy jednym pliku nazwa, typ i metadane wypełniają się automatycznie. W ustawieniach „Eksportuj też HTML i DocLang” wyłącza dodatkowe artefakty i zostawia tylko format końcowy. W polu „Metadane” można wybrać typ dokumentu i uzupełnić tytuł, autora, wydawcę, rok, ISBN/DOI oraz język. Przy jednym pliku tytuł jest automatycznie pobierany z nazwy pliku. Format „HTML (edytowalny)” tworzy samodzielny plik do redakcji po zamknięciu aplikacji. Wartości trafiają do YAML w Markdown, znaczników HTML oraz właściwości DOCX, ODT i EPUB. Dla książki wybierz „Książka”, a dla artykułu „Artykuł”.

Przykłady:

```bash
.venv/bin/skanllm ocr dokument.pdf --format html
.venv/bin/skanllm ocr dokument.pdf --format docx
.venv/bin/skanllm ocr dokument.pdf --format odt
.venv/bin/skanllm ocr dokument.pdf --format epub
```

Formaty DOCX, ODT i EPUB wymagają programu `pandoc` w `PATH`. AppImage ma go dołączone. Przy eksporcie edytowalnym obok dokumentu powstaje również plik HTML. Przed Pandoc osadzone obrazy base64 są wypakowywane do tymczasowych plików, a z kopii roboczej usuwane są atrybuty układu absolutnego. Oryginalny HTML pozostaje bez zmian. Duże dokumenty są dzielone na partie stron, a Pandoc używa `--file-scope` i ścieżki do tymczasowych obrazów.

Konwersja obrazów do WebP przez `caesiumclt` jest włączona automatycznie. Konwersja odbywa się po zbudowaniu HTML: osadzone PNG są zbierane, przetwarzane jednym wywołaniem CaesiumCLT i podmieniane na WebP. Wymaga to CaesiumCLT w `PATH`; AppImage ma go dołączone. WebP zmniejsza głównie pliki z dużą liczbą zdjęć i zrzutów, ale starsze wersje Worda lub LibreOffice mogą go nie obsługiwać.

Surya zachowuje układ strony. LightOnOCR i Chrome Lens zwracają tekst, więc ich eksporty działają w trybie reflow bez absolutnych współrzędnych bloków. Domyślnie włączony jest grounding: Surya osadza wycinki ilustracji, a LightOnOCR uruchamia tryb `grounding`, pobiera etykiety i współrzędne bloków oraz opisy obrazów, a następnie wycina ilustracje. Eksporty pozostają w trybie reflow. Szerokość obrazu jest zapisywana jako procent szerokości strony, dzięki czemu DOCX, ODT i EPUB dopasowują ilustracje do kolumny tekstu zamiast wstawiać je w pełnej rozdzielczości. Wyłączenie grounding pomija obrazy w Suryi albo przełącza LightOnOCR na zwykłą transkrypcję. Chrome Lens nie obsługuje groundingu.

## Interfejs HTML

W osobnym terminalu uruchom lokalny interfejs:

```bash
.venv/bin/skanllm web
```

Następnie otwórz `http://127.0.0.1:8766`. Możesz przeciągnąć pliki, wybrać je z dysku lub wskazać cały folder. Wybór folderu jest dostępny w przeglądarkach opartych na Chromium. Domyślnie wyniki trafiają do jednego dokumentu. Tryb „Batch: osobne pliki” zachowuje nazwy plików źródłowych, pokazuje osobny postęp bieżącego pliku i całej kolejki, a w przeglądarce pozwala pobrać wyniki jako ZIP. Nazwa dokumentu nie wymaga rozszerzenia, aplikacja dobiera je do wybranego formatu.

Podczas OCR bieżący plik pokazuje liczbę przetworzonych stron, średnią prędkość w stronach na sekundę i ETA. Postęp całej kolejki jest osobny. W ustawieniach wybiera się jeden silnik wraz z jego modelem, DPI, równoległość, rozmiar partii Pandoca, grounding, Fix flow oraz aktywnego redaktora AI. Wspólny przycisk „Przywróć domyślne” resetuje równoległość, DPI i rozmiar partii Pandoca. Przed OCR aplikacja sama ładuje model przez Ramalama, a po zakończeniu zwalnia go z pamięci. Domyślnym redaktorem jest LFM3 1.7B Q4_K_M; można też wybrać Qwen3.5 9B Q4_K_M albo wyłączyć redaktora. WebP jest konwertowane automatycznie. Górny pasek pokazuje aktywny silnik, redaktora i opcje (`grounding`, `MTP`, `fix-flow`). Interfejs respektuje systemowy tryb jasny lub ciemny.

Fix flow działa po zakończeniu wszystkich OCR. Skrypty wykrywają powtarzane nagłówki, stopki i numery stron, łączą złamane zdania bez dzielenia po skrótach takich jak „ang.”, odtwarzają zagnieżdżone listy z jawnych znaczników i wcięć oraz scalają tabele kontynuowane przez strony, także po etykiecie „cd. tabeli”. Dialogi zaczynające się od pauzy nie są już zamieniane na listy punktowane, a krótki tekst po obrazie jest łączony tylko wtedy, gdy zaczyna się małą literą albo zdanie przed obrazem jest niedokończone. Porządkują oczywiste kolumny, normalizują poziomy nagłówków i budują spis treści bez dialogów, pytań i powtarzanych wpisów. Skanowany spis treści jest usuwany. HTML i Markdown dostają spis z odnośnikami, DOCX/EPUB używają pola Pandoc `--toc`, a ODT dostaje statyczną, zagnieżdżoną listę z odnośnikami, która renderuje się od razu bez ręcznej aktualizacji indeksu. Redaktor AI sprawdza niejednoznaczne przypadki: płaskie listy, podział tekstu obrazem, nagłówki oraz kolejność bloków na stronach bez wyraźnych dwóch kolumn. Domyślnie używa LFM3 1.7B Q4_K_M, który obsługuje polski i zajmuje około 1 GB. Opcjonalny Qwen3.5 9B Q4_K_M zużywa około 6,6 GB i może być lepszy w trudnych tekstach. Aplikacja zatrzymuje model OCR, ładuje wybranego redaktora, a po walidacji zwalnia modele. Model Ternary Bonsai 2 9B nie jest jeszcze domyślnie obsługiwany, bo Ramalama wybiera jego wariant PQ2_0 wymagający osobistego fork llama.cpp.

Chrome Lens jest opcjonalnym trybem chmurowym. Obrazy są wysyłane do Google, dlatego interfejs pokazuje wyraźne ostrzeżenie przed jego użyciem.

Interfejs korzysta z tego samego serwera OCR pod `http://127.0.0.1:8080/v1`. Inny adres ustawisz poleceniem:

```bash
.venv/bin/skanllm web --url http://127.0.0.1:8081/v1
```

Limit jednego żądania to 200 MB. Pliki są zapisywane w katalogu tymczasowym tylko na czas przetwarzania.

## Aplikacja desktopowa i AppImage

Interfejs jest dostępny po polsku i angielsku. Domyślnie używa języka systemowego, a wybór można zmienić w ustawieniach. Tłumaczenia są w `packages/skanllm-core/src/skanllm_core/locales/`; nowy język dodaje się przez nowy plik JSON, bez zmian w kodzie.

Aplikacja desktopowa PySide6 ma własny natywny interfejs Qt Widgets i korzysta ze wspólnego backendu `skanllm_core`. Układ jest dwukolumnowy: dokumenty wejściowe i eksport po lewej, postęp i wynik po prawej; Korzysta ze stylu i motywu hosta, bez własnego przełącznika jasnego i ciemnego. Wybór plików wejściowych i folderu zapisu korzysta z natywnego dialogu XDG/GTK przez Zenity, więc w KDE, GNOME i innych środowiskach pulpitowych pojawia się standardowy picker; jeśli Zenity nie jest dostępny, aplikacja wraca do natywnego `QFileDialog`. Domyślnie wynik trafia do folderu pobierania, a ścieżkę można zmienić przyciskiem „Zmień”. Po OCR można wybrać inny format i użyć „Eksportuj ponownie”, bez ponownego rozpoznawania dokumentów. Backend Python z obsługą Surya, LightOnOCR i Chrome Lens jest instalowany w systemie builda i pakowany przez `quick-sharun` z `DEPLOY_PYTHON=1`. Aplikacja desktopowa jest uruchamiana jako `python3 -m skanllm_app desktop`, więc użytkownik AppImage nie potrzebuje lokalnego środowiska `.venv`. 

Wymagania runtime:

- [Ramalama](https://ramalama.ai/) i Podman lub Docker.
- Ramalama uruchamia lokalny model automatycznie przed OCR i zwalnia go po zakończeniu. Domyślny adres to `http://127.0.0.1:8080/v1`.
- System x86_64.

Model, Ramalama, Podman lub Docker oraz wagi modeli pozostają zależnościami hosta. AppImage zawiera PySide6 Essentials, biblioteki i wtyczki Qt, Pandoca oraz CaesiumCLT. Build odbywa się na Arch Linux zgodnie z wytycznymi [PkgForge AnyLinux-AppImages](https://github.com/pkgforge-dev/Anylinux-AppImages/blob/main/HOW-TO-MAKE-THESE.md). `quick-sharun` pakuje biblioteki aplikacji, a runtime AppImage nie wymaga FUSE.

Zalecany build w kontenerze Arch:

```bash
scripts/build_appimage.sh
```

Wynik:

```text
dist/skanllm-0.3.9-x86_64.AppImage
```

Uruchomienie:

```bash
dist/skanllm-0.3.9-x86_64.AppImage
```

Pipeline uruchamia również `quick-sharun --test` pod Xvfb. Workflow GitHub Actions w `.github/workflows/appimage.yml` buduje AppImage przy pushu do `main`, w pull requestach i na tagach `v*`. Każdy build publikuje artefakt `skanllm-appimage`, a tag tworzy GitHub Release z plikiem AppImage i sumą `sha256`.

Development bez kontenera:

```bash
source .venv/bin/activate
.venv/bin/python -m pip install -e '.[desktop]'
.venv/bin/python -m skanllm_app desktop
```

Ikona źródłowa znajduje się w `desktop/icons/skanllm.svg`. Rozmiary 32, 128, 256 i 512 px są generowane z tego pliku i instalowane w motywie ikon XDG.

## Opcje serwera

```bash
.venv/bin/skanllm serve --port 8081 --detach
.venv/bin/skanllm ocr obrazy --url http://127.0.0.1:8081/v1
```

Przy starcie program pobiera:

- `surya-2.5-Q8_0.gguf`,
- `surya-2.5-mmproj.gguf`.

Ramalama sam wykrywa projektor wizyjny i przekazuje go do `llama-server`. Kluczowe dla Suryi są `--jinja` i `--special`. Domyślny kontekst to `98304` tokenów, a liczba równoległych żądań to `4`.

Backend GPU wybiera się automatycznie. Można go też wymusić:

```bash
.venv/bin/skanllm serve --backend vulkan --detach
.venv/bin/skanllm serve --backend rocm --detach
```

## PDF i jakość OCR

PDF-y są renderowane domyślnie z rozdzielczością `192 DPI`. Można ją zmienić:

```bash
.venv/bin/skanllm ocr dokument.pdf --dpi 150
```

OCR może popełniać błędy, szczególnie przy małych, rozmytych lub obciętych skanach. Wynik należy weryfikować przed wykorzystaniem. Model jest przeznaczony do dokumentów, nie do zdjęć ze scen codziennych.

## Testy

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## Model i licencja

Kod skanllm jest dostępny na licencji MIT. Model: [datalab-to/surya-ocr-2.5-gguf](https://huggingface.co/datalab-to/surya-ocr-2.5-gguf).

Kod Suryi ma licencję Apache 2.0. Wagi modelu używają zmodyfikowanej licencji OpenRAIL-M. Warunki komercyjne należy sprawdzić na stronie modelu.

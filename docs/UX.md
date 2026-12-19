# Zasady UX skanLLM

Punkt wyjścia: [Laws of UX](https://lawsofux.com/) (Jon Yablonski). Zasady są
stosowane do desktopowego interfejsu PySide6 (`skanllm-qt`), dialogów i tekstów — nie tylko do
strony internetowej. Wspólny styl to `UX_STYLESHEET` i `install_ux_style()` w
`packages/skanllm-qt/src/skanllm_qt/qt.py`; pilnują go testy
`tests/test_ui_layout.py` i `tests/test_ux.py`.

| prawidłowość | zasada w skanLLM | gdzie widać |
| --- | --- | --- |
| **Aesthetic-Usability Effect** | ciepła paleta papieru/atramentu, spokojne grupy, czytelne kontrasty, spójne promienie i odstępy | `UX_STYLESHEET`, wszyscy dialogi |
| **Choice Overload / Hick's Law** | pierwszy start zadaje tylko dwie decyzje (OCR i redakcja AI) z gotową rekomendacją; szczegółowe poprawki są schowane za „Poprawki po OCR…” | `FirstRunDialog`, `SettingsDialog`, `FixesDialog` |
| **Chunking / Miller's Law** | ustawienia podzielone na 3 grupy (OCR, redakcja AI, interfejs/eksport); poprawki na 2 grupy; główny ekran na 3 zakładki | `SettingsDialog`, `FixesDialog`, `MainWindow` |
| **Law of Common Region / Proximity / Similarity** | powiązane kontrolki mieszkają w jednym `QGroupBox`; akcje pomocnicze są obok siebie, a akcja główna oddzielona | grupy i pasek akcji |
| **Von Restorff Effect / Selective Attention** | dokładnie jeden niebieski przycisk główny w oknie/dialogu (`primary-action`); status modelu to chip; czerwony/zielony ton tylko dla błędu/sukcesu | główny CTA, `server-state`, `stage-status` |
| **Fitts's Law** | duże cele akcji głównej, przyciski dialogów na dole, skróty `Ctrl+O`, `Ctrl+Enter`, `Ctrl+,` | `MainWindow`, dialogi |
| **Goal-Gradient Effect / Zeigarnik / Peak-End** | paski postępu, ETA, checkpointy i wznowienie; zakończenie zostawia wyraźny zielony komunikat sukcesu i powiadomienie; błąd zostaje czerwony bez utraty wyniku | `Progress`, `stage-status`, `workflow` |
| **Jakob's Law / Mental Model** | natywne selektory plików (Zenity/kdialog z fallbackiem Qt), standardowe „Zapisz / Zamknij / Anuluj”, nazwy modeli z wersją | `pick_*`, dialogi, etykiety modeli |
| **Paradox of the Active User** | działające domyślne wartości, rekomendacja na pierwszym starcie, podpowiedzi w tooltipach i placeholderach zamiast obowiązkowego czytania instrukcji | `FirstRunDialog`, tooltipy, placeholdery |
| **Doherty Threshold** | natychmiastowa reakcja wizualna (focus/hover/disabled), blokada sprzecznych akcji podczas pracy | QSS i `set_work_controls` |
| **Postel's Law / Occam's Razor** | akceptujemy naturalne wejście i skróty, ale wynik jest przewidywalny; długie wyjaśnienia trafiają do tooltipów, nie do głównego formularza | `SettingsDialog` (notatka w tooltipie `Silnik`) |
| **Tesler's Law** | złożoność (grounding, DPI, równoległość, poprawki) zostaje w Ustawieniach; główny ekran prowadzi jednym przepływem OCR → AI → eksport | podział główny ekran / Ustawienia |
| **Serial Position Effect** | akcja główna po lewej stronie paska akcji; w dialogach „Zamknij” i „Zapisz” na końcu, z „Zapisz” jako akcją domyślną | `MainWindow`, `_scroll_body` |
| **Parkinson's Law / Pareto Principle** | domyślny pełny przebieg i automatyczne uzupełnianie nazwy/metadanych dla jednego pliku; większość pracy wymaga jednego kliknięcia | `MainWindow`, `run_all` |
| **Empty State / Uploading media** | pusty obszar plików ma czytelny stan pusty z obsługiwanymi formatami i alternatywą „Wybierz pliki / folder”; upuszczenie plików podświetla grupę; zakładka gotowego OCR ma własny stan pusty | `HintListWidget`, `dropActive`, locale `main.drop_empty` / `main.ready_empty` |
| **Onboarding / Multi-step form** | pasek kroków `1 · OCR → 2 · Redakcja AI → 3 · Eksport` pokazuje aktywny i ukończony etap; zakończenie pierwszego uruchomienia potwierdza zapis konfiguracji | `set_workflow_step`, `FirstRunDialog`, `main.setup_complete` |

## Zasady dla przyszłych zmian UI

1. Jedna akcja główna na widok/dialog; reszta to przyciski drugorzędne.
2. Nowa opcja trafia do istniejącej grupy albo jest ujawniana stopniowo
   (checkbox/„…”/tooltip), zamiast dokładać kolejny wiersz do płaskiej listy.
3. Każda operacja > 0,4 s ma widoczny stan pracy i możliwość pauzy/wznowienia,
   jeśli może trwać długo; zakończenie musi być czytelne (tekst + kolor + powiadomienie).
4. Komunikat błędu mówi, co się stało i co zrobić dalej; nie kasuje wyników ani checkpointów.
5. Etykieta modelu w wyborze zawiera jego wersję (np. `PaddleOCR PP-DocLayoutV4 + PP-OCRv6`,
   `LFM3 1.7B Q4_K_M`, rewizję Pleias).
6. Nowe kontrolki dostają teksty w `pl.json` i `en.json` oraz przechodzą
   `tests/test_ui_layout.py` (brak przyciętych kontrolek) i `tests/test_ux.py`.
7. Nie dodawaj nowego wyjątku stylu bez uzasadnienia w tej tabeli — używaj
   `UX_STYLESHEET`, `primary-action`, `hint-label`, `recommendation`, `stage-status`.

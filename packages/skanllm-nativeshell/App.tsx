import { mount, signal, Scroll, Text, View } from "nsh";
import { Button, Input, Progress, Select, Switch } from "nsh/base";
import process from "process";

type Option = { value: string; title: string };

const ENGINES: Option[] = [
  { value: "surya", title: "Surya 2.5 Q8_0" },
  { value: "pleias", title: "Pleias-OCR (CPU)" },
  { value: "paddle", title: "PaddleOCR (CPU)" },
  { value: "chandra", title: "Chandra OCR 2 IQ4_NL" },
  { value: "lighton", title: "LightOnOCR 3 Q4_K_M" },
  { value: "ocria", title: "OCRia-nano 1.5" },
  { value: "pleias-extended", title: "Pleias-OCR-Extended" },
  { value: "chrome-lens", title: "Chrome Lens (cloud)" },
];

const FORMATS: Option[] = [
  { value: "pdf", title: "PDF z warstwą OCR" },
  { value: "markdown", title: "Markdown" },
  { value: "html", title: "HTML" },
  { value: "docx", title: "Word DOCX" },
  { value: "odt", title: "OpenDocument ODT" },
  { value: "epub", title: "EPUB" },
  { value: "doclang", title: "DocLang XML" },
];

const TITLE_OF = (items: Option[], value: string) => items.find((item) => item.value === value)?.title ?? value;

function defaultOutputDir(): string {
  const base = process.dataDir || ".";
  return `${base}/output`;
}

function App() {
  const inputPath = signal("");
  const outputDir = signal(defaultOutputDir());
  const documentName = signal("");
  const engine = signal("surya");
  const format = signal("pdf");
  const batch = signal(false);
  const fixFlow = signal(true);
  const aiEdit = signal(false);
  const manageServer = signal(true);
  const running = signal(false);
  const progress = signal(0);
  const status = signal("Wybierz plik lub folder i uruchom OCR.");
  const log = signal("");
  let child: ReturnType<typeof process.spawn> | null = null;

  const appendLog = (line: string) => {
    log.set((log() + line + "\n").slice(-30000));
  };

  const choosePath = async (target: "input" | "output", folder: boolean) => {
    const title =
      target === "output"
        ? "Wybierz folder wyników"
        : folder
          ? "Wybierz folder skanów"
          : "Wybierz skan do OCR";
    const args = ["--file-selection", `--title=${title}`];
    if (folder) args.push("--directory");
    if (target === "input" && !folder) {
      args.push("--file-filter=PDF, DjVu i obrazy | *.pdf *.djvu *.djv *.png *.jpg *.jpeg *.tif *.tiff *.webp *.bmp");
    }
    try {
      const result = await process.run("zenity", args);
      if (result.code === 0 && result.stdout.trim()) {
        const value = result.stdout.trim();
        if (target === "output") outputDir.set(value);
        else inputPath.set(value);
        status.set(target === "output" ? `Folder wyników: ${value}` : `Wybrany skan: ${value}`);
      } else if (result.stderr.trim()) {
        status.set(result.stderr.trim());
      }
    } catch (error) {
      status.set(`Nie udało się otworzyć okna wyboru (${String(error)}). Wpisz ścieżkę ręcznie.`);
    }
  };

  const args = () => {
    const list = [
      "ocr",
      inputPath().trim(),
      "-o",
      outputDir().trim() || defaultOutputDir(),
      "--engine",
      engine(),
      "--format",
      format(),
      "--events",
    ];
    const name = documentName().trim();
    if (name) list.push("--name", name);
    list.push(batch() ? "--batch" : "--no-batch");
    list.push(fixFlow() ? "--fix" : "--no-fix");
    list.push(aiEdit() ? "--edit" : "--no-edit");
    list.push(manageServer() ? "--manage-server" : "--no-manage-server");
    return list;
  };

  const updateProgress = (line: string) => {
    try {
      const event = JSON.parse(line);
      const type = String(event.type || "");
      if (type === "page-progress") {
        const total = Math.max(1, Number(event.total_pages || 1));
        progress.set(Math.min(100, Math.round((Number(event.processed_pages || 0) / total) * 100)));
        status.set(`${event.name || "OCR"}: ${event.processed_pages || 0}/${event.total_pages || 0} stron`);
      } else if (type === "pdf-progress") {
        const total = Math.max(1, Number(event.total || 1));
        progress.set(Math.min(100, Math.round((Number(event.current || 0) / total) * 100)));
        status.set(`Warstwa OCR PDF: ${event.name || ""} ${event.current || 0}/${event.total || 0}`);
      } else if (type === "file-done") {
        status.set(`Gotowe: ${event.name || ""}`);
      } else if (type === "edit-document") {
        status.set(`Redakcja AI: ${event.name || ""}`);
      } else if (type === "output-stage" || type === "flow-stage" || type === "model-stage") {
        status.set(String(event.stage || event.stage_key || "Przetwarzanie…"));
      }
    } catch {
      // Human-readable CLI lines go to the log unchanged.
    }
  };

  const run = () => {
    if (running()) return;
    if (!inputPath().trim()) {
      status.set("Najpierw wybierz plik lub folder.");
      return;
    }
    running.set(true);
    progress.set(0);
    log.set("");
    status.set("Uruchamiam skanLLM…");
    try {
      child = process.spawn("skanllm", args(), { lines: true });
      child.on("stdout", (line) => {
        appendLog(line);
        if (line.startsWith("{")) updateProgress(line);
        else if (line.startsWith("Zapisano:")) status.set(line);
      });
      child.on("stderr", (line) => {
        appendLog(line);
      });
      child.on("exit", ({ code, error }) => {
        child = null;
        running.set(false);
        if (error) {
          status.set(`Błąd: ${error}`);
        } else if (code === 0) {
          progress.set(100);
          status.set("Gotowe — wynik zapisany w folderze wyników.");
        } else {
          status.set(`OCR zakończył się kodem ${code ?? "?"}.`);
        }
      });
    } catch (error) {
      running.set(false);
      status.set(`Nie udało się uruchomić skanllm: ${String(error)}`);
    }
  };

  const stop = () => {
    if (child) {
      child.kill();
      status.set("Zatrzymuję…");
    }
  };

  const fieldLabel = (text: string) => <Text class="text-sm font-medium text-foreground">{text}</Text>;
  const selectClass = "w-full";
  const inputClass = "w-full rounded-md border border-input bg-background px-3 py-2 text-sm text-foreground";
  const triggerClass =
    "w-full flex-row items-center justify-between rounded-md border border-input bg-background px-3 py-2";
  const popupClass = "rounded-lg border border-border bg-popover p-1 shadow-md";
  const itemClass = "rounded-md px-2 py-1.5 text-sm text-popover-foreground focus:bg-accent";

  return (
    <View class="flex-1 bg-background">
      <Scroll style={{ flex: 1 }}>
        <View class="gap-4 p-6">
          <View class="gap-1">
            <Text class="text-3xl font-bold text-foreground">skanLLM</Text>
            <Text class="text-sm text-muted-foreground">
              NativeShell frontend · lokalny OCR, redakcja AI i eksport przez backend CLI
            </Text>
          </View>

          <View class="gap-2 rounded-xl border border-border bg-card p-4">
            <Text class="text-lg font-semibold text-card-foreground">1 · Skan i wyjście</Text>
            {fieldLabel("Plik lub folder wejściowy")}
            <View class="flex-row items-center gap-2">
              <View class="flex-1">
                <Input
                  testID="input-path"
                  value={inputPath()}
                  onChange={({ value }) => inputPath.set(value)}
                  placeholder="/ścieżka/do/skan.pdf albo folderu"
                  class={inputClass}
                />
              </View>
              <Button
                disabled={running()}
                onPress={() => choosePath("input", false)}
                class="rounded-md border border-input bg-background px-3 py-2 hover:bg-accent"
              >
                <Text class="text-sm text-foreground">Plik…</Text>
              </Button>
              <Button
                disabled={running()}
                onPress={() => choosePath("input", true)}
                class="rounded-md border border-input bg-background px-3 py-2 hover:bg-accent"
              >
                <Text class="text-sm text-foreground">Folder…</Text>
              </Button>
            </View>

            {fieldLabel("Folder wyników")}
            <View class="flex-row items-center gap-2">
              <View class="flex-1">
                <Input
                  testID="output-path"
                  value={outputDir()}
                  onChange={({ value }) => outputDir.set(value)}
                  class={inputClass}
                />
              </View>
              <Button
                disabled={running()}
                onPress={() => choosePath("output", true)}
                class="rounded-md border border-input bg-background px-3 py-2 hover:bg-accent"
              >
                <Text class="text-sm text-foreground">Zmień…</Text>
              </Button>
            </View>

            {fieldLabel("Nazwa dokumentu (opcjonalnie)")}
            <Input
              testID="document-name"
              value={documentName()}
              onChange={({ value }) => documentName.set(value)}
              placeholder="np. gazeta-1925"
              class={inputClass}
            />
          </View>

          <View class="gap-3 rounded-xl border border-border bg-card p-4">
            <Text class="text-lg font-semibold text-card-foreground">2 · OCR i eksport</Text>
            <View class="flex-row gap-4">
              <View class="flex-1 gap-2">
                {fieldLabel("Silnik OCR")}
                <Select
                  items={ENGINES}
                  value={engine()}
                  onChange={({ value }) => value && engine.set(value)}
                  accessibilityLabel="Silnik OCR"
                  class={selectClass}
                  trigger={
                    <View class={triggerClass}>
                      <Text class="text-sm text-foreground">{TITLE_OF(ENGINES, engine())}</Text>
                      <Text class="text-sm text-muted-foreground">▾</Text>
                    </View>
                  }
                  popupClass={popupClass}
                  itemClass={itemClass}
                />
              </View>
              <View class="flex-1 gap-2">
                {fieldLabel("Format eksportu")}
                <Select
                  items={FORMATS}
                  value={format()}
                  onChange={({ value }) => value && format.set(value)}
                  accessibilityLabel="Format eksportu"
                  class={selectClass}
                  trigger={
                    <View class={triggerClass}>
                      <Text class="text-sm text-foreground">{TITLE_OF(FORMATS, format())}</Text>
                      <Text class="text-sm text-muted-foreground">▾</Text>
                    </View>
                  }
                  popupClass={popupClass}
                  itemClass={itemClass}
                />
              </View>
            </View>
            <Text class="text-xs text-muted-foreground">
              {format() === "pdf"
                ? "PDF z warstwą OCR: bez batch łączy wszystkie pliki w jeden PDF; w batch tworzy osobny PDF dla każdego obrazu lub dokumentu."
                : "Wynik trafi do folderu export/ w wybranym folderze wyników."}
            </Text>

            <Switch checked={batch()} onChange={({ checked }) => batch.set(checked)}>
              <Text class="text-sm text-foreground">Batch: osobny plik dla każdego dokumentu</Text>
            </Switch>
            <Switch checked={fixFlow()} onChange={({ checked }) => fixFlow.set(checked)}>
              <Text class="text-sm text-foreground">Poprawki po OCR (fix flow)</Text>
            </Switch>
            <Switch checked={aiEdit()} onChange={({ checked }) => aiEdit.set(checked)}>
              <Text class="text-sm text-foreground">Redakcja z modelem AI</Text>
            </Switch>
            <Switch checked={manageServer()} onChange={({ checked }) => manageServer.set(checked)}>
              <Text class="text-sm text-foreground">Automatycznie uruchamiaj i zwalniaj lokalny serwer OCR</Text>
            </Switch>
          </View>

          <View class="gap-3 rounded-xl border border-border bg-card p-4">
            <Text class="text-lg font-semibold text-card-foreground">3 · Uruchomienie</Text>
            <View class="flex-row items-center gap-3">
              <Button
                disabled={running()}
                onPress={run}
                class="rounded-lg bg-primary px-5 py-2.5 active:bg-primary/90 disabled:opacity-40"
              >
                <Text class="font-semibold text-primary-foreground">{running() ? "Przetwarzam…" : "Uruchom OCR"}</Text>
              </Button>
              {running() && (
                <Button onPress={stop} class="rounded-lg border border-input bg-background px-4 py-2.5 hover:bg-accent">
                  <Text class="text-sm text-foreground">Zatrzymaj</Text>
                </Button>
              )}
            </View>
            <Progress
              value={progress()}
              accessibilityLabel="Postęp OCR"
              class="gap-2"
              trackClass="h-2 overflow-hidden rounded-full bg-muted"
              indicatorClass="h-full rounded-full bg-primary"
            >
              <Text class="text-xs text-muted-foreground">{`${progress()}%`}</Text>
            </Progress>
            <Text testID="status" class="text-sm text-foreground">
              {status()}
            </Text>
            <Input
              testID="log"
              value={log()}
              multiline
              readonly
              placeholder="Dziennik uruchomienia…"
              class="h-40 w-full rounded-md border border-input bg-background px-3 py-2 text-xs text-foreground"
            />
          </View>
        </View>
      </Scroll>
    </View>
  );
}

mount(App);

const $ = (id) => document.getElementById(id);
const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });
const supported = /\.(pdf|png|jpe?g|gif|webp|tiff?|bmp)$/i;
const maxBytes = 200 * 1024 * 1024;
const tauri = window.__TAURI__;
const nativePicker = Boolean(tauri?.dialog && tauri?.fs && tauri?.path);
const canStartModel = Boolean(tauri?.core?.invoke);
const canChooseOutputFolder = Boolean(tauri?.dialog && tauri?.path?.downloadDir);
const formatExtensions = { markdown: "md", html: "html", docx: "docx", odt: "odt", epub: "epub" };
const documentFilters = [
  { name: "PDF", extensions: ["pdf", "PDF"] },
  {
    name: "Obrazy",
    extensions: ["png", "PNG", "jpg", "JPG", "jpeg", "JPEG", "gif", "GIF", "webp", "WEBP", "tif", "TIF", "tiff", "TIFF", "bmp", "BMP"],
  },
  { name: "Wszystkie pliki", extensions: ["*"] },
];
const mimeTypes = {
  pdf: "application/pdf",
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  gif: "image/gif",
  webp: "image/webp",
  tif: "image/tiff",
  tiff: "image/tiff",
  bmp: "image/bmp",
};
const state = {
  files: [],
  busy: false,
  markdown: "",
  startingModel: false,
  format: "markdown",
  outputDir: "",
  downloadUrl: "",
  batch: false,
  singleFilename: "scany",
  results: [],
  selectedResult: 0,
};

const fileInput = $("file-input");
const folderInput = $("folder-input");
const fileList = $("file-list");
const runButton = $("run-ocr");
const output = $("markdown-output");
const copyButton = $("copy-markdown");
const downloadButton = $("download-markdown");
const startModelButton = $("start-model");
const formatSelect = $("export-format");
const filenameInput = $("filename");
const outputFolderButton = $("choose-output-folder");
const outputFolderPath = $("output-folder-path");
const modeInputs = [...document.querySelectorAll('input[name="output-mode"]')];
const batchResults = $("batch-results");
const currentProgress = $("current-file-progress");
const currentProgressBlock = $("current-progress-block");
const currentProgressCount = $("current-progress-count");
const currentFileLabel = $("current-file-label");
const queueProgress = $("queue-progress");
const queueProgressBlock = $("queue-progress-block");
const queueProgressCount = $("queue-progress-count");

if (!nativePicker && !("webkitdirectory" in folderInput)) $("choose-folder").hidden = true;

function fileName(file) {
  return file.webkitRelativePath || file.name;
}

function mimeType(name) {
  return mimeTypes[name.split(".").pop().toLowerCase()] || "application/octet-stream";
}

function outputName(value) {
  return value.trim().replace(/\.(md|html|docx|odt|epub)$/i, "") || "scany";
}

function updateFormat() {
  state.format = formatSelect.value;
  downloadButton.textContent = state.batch ? "Pobierz ZIP" : `Pobierz .${formatExtensions[state.format]}`;
  downloadButton.disabled = true;
}

function setOutputMode(batch) {
  state.batch = batch;
  state.results = [];
  state.selectedResult = 0;
  state.markdown = "";
  state.downloadUrl = "";
  filenameInput.disabled = state.busy || batch;
  filenameInput.value = batch ? "" : state.singleFilename;
  filenameInput.placeholder = batch ? "Nazwy plików źródłowych" : "np. skany";
  $("filename-help").textContent = batch
    ? "Każdy wynik zachowa nazwę pliku źródłowego."
    : "Rozszerzenie doda aplikacja.";
  $("result-status").textContent = batch ? "Osobne pliki w nazwach źródłowych." : "Jeden scalony dokument.";
  output.hidden = true;
  batchResults.hidden = true;
  $("result-empty").hidden = false;
  copyButton.disabled = true;
  updateFormat();
}

function updateControls() {
  runButton.disabled = state.busy || !state.files.length;
  $("choose-files").disabled = state.busy;
  $("choose-folder").disabled = state.busy;
  fileInput.disabled = state.busy;
  folderInput.disabled = state.busy;
  formatSelect.disabled = state.busy;
  outputFolderButton.disabled = state.busy;
  filenameInput.disabled = state.busy || state.batch;
  for (const input of modeInputs) input.disabled = state.busy;
  for (const button of fileList.querySelectorAll("button")) button.disabled = state.busy;
}

async function initOutputFolder() {
  if (!canChooseOutputFolder) return;
  outputFolderButton.hidden = false;
  try {
    state.outputDir = await tauri.path.downloadDir();
    outputFolderPath.textContent = state.outputDir;
  } catch {
    outputFolderPath.textContent = "Plik zostanie pobrany przez przeglądarkę";
  }
}

async function pickOutputFolder() {
  if (!canChooseOutputFolder) return;
  try {
    const selected = await tauri.dialog.open({
      title: "Wybierz folder zapisu",
      directory: true,
      multiple: false,
    });
    if (!selected) return;
    state.outputDir = String(selected);
    outputFolderPath.textContent = state.outputDir;
  } catch (error) {
    showError(`Nie udało się wybrać folderu zapisu: ${error.message || error}`);
  }
}

function formatBytes(bytes) {
  if (bytes < 1024 * 1024) return `${Math.ceil(bytes / 1024)} kB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function renderFiles() {
  fileList.replaceChildren();
  if (!state.files.length) {
    const empty = document.createElement("li");
    empty.className = "file-list__empty";
    empty.id = "files-empty";
    empty.textContent = "Wybrane dokumenty pojawią się w tej liście.";
    fileList.append(empty);
  }
  for (const file of state.files) {
    const item = document.createElement("li");
    const name = document.createElement("span");
    name.className = "file-name";
    name.textContent = fileName(file);
    const size = document.createElement("span");
    size.className = "file-size";
    size.textContent = formatBytes(file.size);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "remove-file";
    remove.textContent = "×";
    remove.setAttribute("aria-label", `Usuń ${fileName(file)}`);
    remove.disabled = state.busy;
    remove.addEventListener("click", () => {
      state.files = state.files.filter((entry) => entry !== file);
      renderFiles();
    });
    item.append(name, size, remove);
    fileList.append(item);
  }
  const total = state.files.reduce((sum, file) => sum + file.size, 0);
  $("file-summary").textContent = state.files.length
    ? `${state.files.length} plików · ${formatBytes(total)}`
    : "Nie wybrano plików.";
  updateControls();
}

function addFiles(files) {
  if (state.busy) return;
  const incoming = [...files].filter((file) => supported.test(file.name) && file.size > 0);
  if (files.length && !incoming.length) showError("Wybierz PDF lub obsługiwany plik graficzny.");
  const known = new Set(state.files.map((file) => `${fileName(file)}:${file.size}:${file.lastModified}`));
  for (const file of incoming) {
    const key = `${fileName(file)}:${file.size}:${file.lastModified}`;
    if (!known.has(key)) {
      state.files.push(file);
      known.add(key);
    }
  }
  state.files.sort((a, b) => collator.compare(fileName(a), fileName(b)));
  const total = state.files.reduce((sum, file) => sum + file.size, 0);
  const requestSize = total + state.files.length * 1024 + 65536;
  if (requestSize > maxBytes) {
    state.files = [];
    showError("Wybrane pliki przekraczają 200 MB po uwzględnieniu danych przesyłania.");
  }
  renderFiles();
}

async function collectNativeFolder(root) {
  const entries = [];
  async function walk(directory, prefix) {
    const items = await tauri.fs.readDir(directory);
    items.sort((a, b) => collator.compare(a.name, b.name));
    for (const item of items) {
      if (item.isSymlink) continue;
      const path = await tauri.path.join(directory, item.name);
      const name = prefix ? `${prefix}/${item.name}` : item.name;
      if (item.isDirectory) await walk(path, name);
      else if (item.isFile && supported.test(item.name)) entries.push({ path, name });
    }
  }
  await walk(root, "");
  return entries;
}

async function loadNativeEntries(entries) {
  const described = [];
  for (const entry of entries) {
    const info = await tauri.fs.stat(entry.path);
    if (info.isFile && info.size > 0) described.push({ ...entry, info });
  }
  if (!described.length) {
    showError("Nie wybrano obsługiwanych plików.");
    return;
  }

  const total = state.files.reduce((sum, file) => sum + file.size, 0)
    + described.reduce((sum, entry) => sum + entry.info.size, 0)
    + (state.files.length + described.length) * 1024 + 65536;
  if (total > maxBytes) {
    showError("Wybrane pliki przekraczają 200 MB po uwzględnieniu danych przesyłania.");
    return;
  }

  const files = [];
  const errors = [];
  for (const entry of described) {
    try {
      const data = await tauri.fs.readFile(entry.path);
      const modified = entry.info.mtime ? new Date(entry.info.mtime).getTime() : 0;
      files.push(new File([data], entry.name, {
        type: mimeType(entry.name),
        lastModified: modified || Date.now(),
      }));
    } catch (error) {
      errors.push(`${entry.name}: ${error.message || error}`);
    }
  }
  addFiles(files);
  if (errors.length) showError(`Nie udało się odczytać: ${errors.join("; ")}`);
}

async function pickNativeFiles() {
  const selected = await tauri.dialog.open({
    title: "Wybierz dokumenty",
    multiple: true,
    filters: documentFilters,
  });
  if (!selected) return;
  const paths = (Array.isArray(selected) ? selected : [selected]).map(String);
  const entries = paths
    .map((path) => ({ path, name: path.split(/[/\\]/).pop() }))
    .filter((entry) => supported.test(entry.name));
  await loadNativeEntries(entries);
}

async function pickNativeFolder() {
  const selected = await tauri.dialog.open({
    title: "Wybierz folder",
    directory: true,
    multiple: false,
    recursive: true,
  });
  if (!selected) return;
  await loadNativeEntries(await collectNativeFolder(String(selected)));
}

async function runNativePicker(pick) {
  try {
    await pick();
  } catch (error) {
    showError(`Nie udało się użyć natywnego wyboru plików: ${error.message || error}`);
  }
}

function showError(message) {
  $("error-message").textContent = message;
  $("error-message").hidden = false;
}

function clearError() {
  $("error-message").hidden = true;
  $("error-message").textContent = "";
}

function showResult(markdown) {
  state.markdown = markdown;
  state.results = [];
  state.selectedResult = 0;
  batchResults.hidden = true;
  output.textContent = markdown;
  output.hidden = false;
  $("result-empty").hidden = true;
  copyButton.disabled = false;
}

function selectBatchResult(index) {
  const result = state.results[index];
  if (!result) return;
  state.selectedResult = index;
  state.markdown = result.markdown || "";
  output.textContent = state.markdown;
  output.hidden = false;
  $("result-empty").hidden = true;
  copyButton.disabled = !state.markdown;
  for (const [itemIndex, item] of [...batchResults.children].entries()) {
    item.classList.toggle("is-selected", itemIndex === index);
    const button = item.querySelector(".batch-result__preview");
    if (button) button.setAttribute("aria-pressed", String(itemIndex === index));
  }
}

function renderBatchResults(results, errors) {
  state.results = results;
  state.selectedResult = 0;
  batchResults.replaceChildren();
  for (const [index, result] of results.entries()) {
    const item = document.createElement("li");
    item.className = "batch-result";
    const content = document.createElement("div");
    const name = document.createElement("span");
    name.className = "batch-result__name";
    name.textContent = result.name;
    const meta = document.createElement("span");
    meta.className = "batch-result__meta";
    meta.textContent = result.saved_path || result.filename;
    content.append(name, meta);
    const actions = document.createElement("div");
    actions.className = "batch-result__actions";
    const preview = document.createElement("button");
    preview.type = "button";
    preview.className = "btn btn--secondary batch-result__preview";
    preview.textContent = "Podgląd";
    preview.setAttribute("aria-pressed", "false");
    preview.addEventListener("click", () => selectBatchResult(index));
    actions.append(preview);
    if (result.download_url) {
      const download = document.createElement("a");
      download.className = "btn btn--secondary";
      download.href = result.download_url;
      download.download = result.filename;
      download.textContent = "Pobierz";
      actions.append(download);
    }
    item.append(content, actions);
    batchResults.append(item);
  }
  for (const error of errors) {
    const item = document.createElement("li");
    item.className = "batch-result batch-result--error";
    const name = document.createElement("span");
    name.className = "batch-result__name";
    name.textContent = error;
    item.append(name);
    batchResults.append(item);
  }
  batchResults.hidden = false;
  if (results.length) selectBatchResult(0);
  else {
    output.hidden = true;
    $("result-empty").hidden = false;
  }
}

function resetProgress(total) {
  $("result-loading").hidden = false;
  currentProgressBlock.dataset.state = "active";
  queueProgressBlock.dataset.state = "active";
  currentProgress.removeAttribute("max");
  currentProgress.removeAttribute("value");
  queueProgress.max = total;
  queueProgress.value = 0;
  currentProgressCount.textContent = "Oczekiwanie";
  currentFileLabel.textContent = "Przygotowuję dokumenty.";
  queueProgressCount.textContent = `0 z ${total}`;
  queueProgress.setAttribute("aria-valuetext", queueProgressCount.textContent);
}

function updateCurrentFile(event) {
  const position = `Plik ${event.index + 1} z ${queueProgress.max}`;
  currentProgressBlock.dataset.state = "active";
  currentProgress.removeAttribute("max");
  currentProgress.removeAttribute("value");
  currentProgressCount.textContent = position;
  if (event.type === "file-start") {
    currentFileLabel.textContent = `${event.name}, przygotowuję plik.`;
  } else if (event.type === "file-pages") {
    currentFileLabel.textContent = `${event.name}, ${event.pages} str., trwa OCR.`;
  } else if (event.type === "file-stage") {
    currentFileLabel.textContent = `${event.name}, ${event.stage.toLowerCase()}.`;
  }
  currentProgress.setAttribute("aria-valuetext", currentFileLabel.textContent);
}

function finishCurrentFile(event, failed = false) {
  currentProgress.max = 1;
  currentProgress.value = 1;
  currentProgressBlock.dataset.state = failed ? "error" : "done";
  currentProgressCount.textContent = failed ? "Błąd" : "Zakończono";
  currentFileLabel.textContent = failed ? `${event.name}: ${event.error}` : event.name;
  currentProgress.setAttribute("aria-valuetext", currentFileLabel.textContent);
  queueProgress.value = Math.max(Number(queueProgress.value) || 0, event.index + 1);
  queueProgressCount.textContent = `${queueProgress.value} z ${queueProgress.max}`;
  queueProgress.setAttribute("aria-valuetext", queueProgressCount.textContent);
}

async function checkHealth() {
  const status = $("server-state");
  try {
    const response = await fetch("/api/health");
    const data = await response.json();
    const ok = response.ok && data.ok;
    status.dataset.state = ok ? "ok" : "error";
    $("server-label").textContent = ok ? "Serwer OCR gotowy" : "Serwer OCR niedostępny";
    startModelButton.hidden = !canStartModel || ok;
    return ok;
  } catch {
    status.dataset.state = "error";
    $("server-label").textContent = "Serwer OCR niedostępny";
    startModelButton.hidden = !canStartModel;
    return false;
  }
}

async function startModel() {
  if (!canStartModel || state.startingModel) return;
  state.startingModel = true;
  startModelButton.disabled = true;
  startModelButton.textContent = "Uruchamianie...";
  $("server-label").textContent = "Uruchamianie modelu";
  clearError();
  try {
    await tauri.core.invoke("start_model");
    if (!await checkHealth()) throw new Error("Model nie odpowiedział po uruchomieniu.");
  } catch (error) {
    showError(String(error.message || error));
    await checkHealth();
  } finally {
    state.startingModel = false;
    startModelButton.disabled = false;
    startModelButton.textContent = "Uruchom model";
  }
}

async function readOcrStream(response, onEvent) {
  if (!response.body) throw new Error("Przeglądarka nie obsługuje strumienia postępu.");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let result = null;
  const consume = (line) => {
    if (!line.trim()) return;
    const event = JSON.parse(line);
    if (event.type === "done") result = event.result;
    else if (event.type === "error") throw new Error(event.error || "OCR nie powiodło się.");
    else onEvent(event);
  };
  while (true) {
    const { done, value } = await reader.read();
    buffer += decoder.decode(value, { stream: !done });
    const lines = buffer.split("\n");
    buffer = done ? "" : lines.pop();
    for (const line of lines) consume(line);
    if (done) break;
  }
  if (!result) throw new Error("Serwer zakończył strumień bez wyniku.");
  return result;
}

async function runOcr() {
  if (state.busy || !state.files.length) return;
  state.busy = true;
  state.downloadUrl = "";
  clearError();
  renderFiles();
  $("result-empty").hidden = true;
  output.hidden = true;
  batchResults.hidden = true;
  $("result-status").textContent = state.batch ? "Przetwarzanie batch." : "Przetwarzanie dokumentów.";
  copyButton.disabled = true;
  downloadButton.disabled = true;
  downloadButton.textContent = state.batch ? "Pobierz ZIP" : `Pobierz .${formatExtensions[state.format]}`;
  resetProgress(state.files.length);

  const form = new FormData();
  for (const file of state.files) form.append("files", file, fileName(file));
  form.append("format", state.format);
  form.append("filename", outputName(filenameInput.value));
  form.append("batch", state.batch ? "1" : "0");
  if (state.outputDir) form.append("output_dir", state.outputDir);

  try {
    const healthy = await checkHealth();
    if (!healthy) throw new Error(canStartModel ? "Kliknij „Uruchom model”, aby wystartować serwer OCR." : "Uruchom serwer OCR poleceniem skanllm serve.");
    const response = await fetch("/api/ocr/stream", { method: "POST", body: form });
    if (!response.ok || response.headers.get("Content-Type")?.includes("application/json")) {
      const error = await response.json();
      throw new Error(error.error || "OCR nie powiodło się.");
    }
    const data = await readOcrStream(response, (event) => {
      if (event.type === "start") resetProgress(event.total);
      else if (["file-start", "file-pages", "file-stage"].includes(event.type)) updateCurrentFile(event);
      else if (event.type === "file-done") finishCurrentFile(event);
      else if (event.type === "file-error") finishCurrentFile(event, true);
      else if (event.type === "output-stage") {
        currentProgress.removeAttribute("max");
        currentProgress.removeAttribute("value");
        currentProgressCount.textContent = "Kończenie";
        currentFileLabel.textContent = event.stage;
        currentProgress.setAttribute("aria-valuetext", event.stage);
      }
    });

    if (state.batch) {
      if (!data.results.length && data.errors?.length) throw new Error(`Nie przetworzono plików: ${data.errors.join("; ")}`);
      renderBatchResults(data.results, data.errors || []);
      const saved = data.results.length > 0 && data.results.every((result) => result.saved_path);
      const downloadable = data.results.some((result) => result.download_id);
      $("result-status").textContent = saved
        ? `Zapisano ${data.results.length} plików w wybranym folderze.`
        : `Gotowe: ${data.results.length} osobnych plików.`;
      downloadButton.disabled = !downloadable;
      downloadButton.textContent = saved ? "Zapisano" : "Pobierz ZIP";
    } else {
      if (!data.markdown && data.errors?.length) throw new Error(`Nie przetworzono plików: ${data.errors.join("; ")}`);
      if (!data.markdown) throw new Error("Model nie zwrócił tekstu. Sprawdź wybrane dokumenty.");
      showResult(data.markdown);
      if (data.saved_path) {
        $("result-status").textContent = `Zapisano: ${data.saved_path}`;
        downloadButton.disabled = true;
        downloadButton.textContent = "Zapisano";
      } else if (data.download_url) {
        state.downloadUrl = data.download_url;
        downloadButton.disabled = false;
        $("result-status").textContent = `Gotowe: ${data.files.length} plików w jednym dokumencie.`;
      } else {
        downloadButton.disabled = false;
        $("result-status").textContent = `Gotowe: ${data.files.length} plików w jednym dokumencie.`;
      }
    }
    if (data.errors?.length) showError(`Część plików nie została przetworzona: ${data.errors.join("; ")}`);
  } catch (error) {
    $("result-status").textContent = "OCR nie został zakończony.";
    queueProgressBlock.dataset.state = "error";
    showError(error instanceof TypeError ? "Nie udało się połączyć z lokalnym interfejsem." : error.message);
    if (state.markdown) {
      output.textContent = state.markdown;
      output.hidden = false;
      copyButton.disabled = false;
      downloadButton.disabled = state.format !== "markdown";
    } else {
      $("result-empty").hidden = false;
    }
  } finally {
    state.busy = false;
    $("result-loading").hidden = true;
    renderFiles();
  }
}

function downloadBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function downloadBatch() {
  const files = state.results
    .filter((result) => result.download_id)
    .map((result) => ({ id: result.download_id, name: result.filename }));
  if (!files.length) {
    showError("Brak plików do pobrania.");
    return;
  }
  downloadButton.disabled = true;
  try {
    const response = await fetch("/api/download-batch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ files }),
    });
    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.error || "Nie udało się przygotować ZIP.");
    }
    downloadBlob(await response.blob(), "skanllm-batch.zip");
  } catch (error) {
    showError(error.message || "Nie udało się pobrać ZIP.");
  } finally {
    downloadButton.disabled = false;
  }
}

function downloadResult() {
  if (state.batch) {
    downloadBatch();
    return;
  }
  if (state.downloadUrl) {
    window.location.href = state.downloadUrl;
    return;
  }
  if (!state.markdown) return;
  if (state.format !== "markdown") {
    showError("Ten format jest dostępny po zapisie do wybranego folderu.");
    return;
  }
  const name = `${outputName(filenameInput.value).replace(/[\\/]/g, "-")}.md`;
  downloadBlob(new Blob([state.markdown], { type: "text/markdown;charset=utf-8" }), name);
}

async function copyMarkdown() {
  if (!state.markdown) return;
  try {
    await navigator.clipboard.writeText(state.markdown);
    copyButton.textContent = "Skopiowano";
    setTimeout(() => { copyButton.textContent = "Kopiuj"; }, 1600);
  } catch {
    showError("Nie udało się skopiować tekstu. Zaznacz go w oknie wyniku.");
  }
}

$("choose-files").addEventListener("click", () => {
  if (nativePicker) runNativePicker(pickNativeFiles);
  else fileInput.click();
});
$("choose-folder").addEventListener("click", () => {
  if (nativePicker) runNativePicker(pickNativeFolder);
  else folderInput.click();
});
fileInput.addEventListener("change", () => { addFiles(fileInput.files); fileInput.value = ""; });
folderInput.addEventListener("change", () => { addFiles(folderInput.files); folderInput.value = ""; });
runButton.addEventListener("click", runOcr);
startModelButton.addEventListener("click", startModel);
formatSelect.addEventListener("change", updateFormat);
for (const input of modeInputs) {
  input.addEventListener("change", () => setOutputMode(input.value === "batch"));
}
filenameInput.addEventListener("input", () => {
  if (!state.batch) state.singleFilename = filenameInput.value;
});
outputFolderButton.addEventListener("click", pickOutputFolder);
copyButton.addEventListener("click", copyMarkdown);
downloadButton.addEventListener("click", downloadResult);

const dropzone = $("dropzone");
window.addEventListener("dragover", (event) => event.preventDefault());
window.addEventListener("drop", (event) => event.preventDefault());
for (const event of ["dragenter", "dragover"]) {
  dropzone.addEventListener(event, (e) => {
    e.preventDefault();
    dropzone.classList.add("is-dragging");
  });
}
for (const event of ["dragleave", "drop"]) {
  dropzone.addEventListener(event, (e) => {
    e.preventDefault();
    dropzone.classList.remove("is-dragging");
  });
}
dropzone.addEventListener("drop", (e) => addFiles(e.dataTransfer.files));

renderFiles();
setOutputMode(false);
initOutputFolder();
checkHealth();

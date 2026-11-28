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
const state = { files: [], busy: false, markdown: "", startingModel: false, format: "markdown", outputDir: "", downloadUrl: "" };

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

if (!nativePicker && !("webkitdirectory" in folderInput)) $("choose-folder").hidden = true;

function fileName(file) {
  return file.webkitRelativePath || file.name;
}

function mimeType(name) {
  return mimeTypes[name.split(".").pop().toLowerCase()] || "application/octet-stream";
}

function updateFormat() {
  state.format = formatSelect.value;
  let name = filenameInput.value.trim() || "scany";
  name = name.replace(/\.(md|html|docx|odt|epub)$/i, "");
  filenameInput.value = `${name}.${formatExtensions[state.format]}`;
  downloadButton.textContent = `Pobierz .${formatExtensions[state.format]}`;
  downloadButton.disabled = true;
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
  runButton.disabled = state.busy || !state.files.length;
}

function addFiles(files) {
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
  output.textContent = markdown;
  output.hidden = false;
  $("result-empty").hidden = true;
  copyButton.disabled = false;
  downloadButton.disabled = false;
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

async function runOcr() {
  if (state.busy || !state.files.length) return;
  state.busy = true;
  state.downloadUrl = "";
  clearError();
  renderFiles();
  $("result-empty").hidden = true;
  output.hidden = true;
  $("result-loading").hidden = false;
  $("result-status").textContent = "Przetwarzanie dokumentów.";
  $("loading-label").textContent = `OCR: ${state.files.length} plików.`;
  copyButton.disabled = true;
  downloadButton.disabled = true;
  downloadButton.textContent = `Pobierz .${formatExtensions[state.format]}`;

  const form = new FormData();
  for (const file of state.files) form.append("files", file, fileName(file));
  form.append("format", state.format);
  form.append("filename", filenameInput.value.trim() || "scany");
  if (state.outputDir) form.append("output_dir", state.outputDir);

  try {
    const healthy = await checkHealth();
    if (!healthy) throw new Error(canStartModel ? "Kliknij „Uruchom model”, aby wystartować serwer OCR." : "Uruchom serwer OCR poleceniem skanllm serve.");
    const response = await fetch("/api/ocr", { method: "POST", body: form });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "OCR nie powiodło się.");
    if (!data.markdown && data.errors?.length) throw new Error(`Nie przetworzono plików: ${data.errors.join("; ")}`);
    if (!data.markdown) throw new Error("Model nie zwrócił tekstu. Sprawdź wybrane dokumenty.");
    showResult(data.markdown);
    if (data.saved_path) {
      $("result-status").textContent = `Zapisano: ${data.saved_path}`;
      downloadButton.disabled = true;
      downloadButton.textContent = "Zapisano";
    } else if (data.download_url) {
      state.downloadUrl = data.download_url;
      $("result-status").textContent = `Gotowe: ${data.files.length} plików w jednym dokumencie.`;
    } else {
      $("result-status").textContent = `Gotowe: ${data.files.length} plików w jednym dokumencie.`;
    }
    if (data.errors?.length) showError(`Część plików nie została przetworzona: ${data.errors.join("; ")}`);
  } catch (error) {
    $("result-status").textContent = "OCR nie został zakończony.";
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

function downloadResult() {
  if (state.downloadUrl) {
    window.location.href = state.downloadUrl;
    return;
  }
  if (!state.markdown) return;
  if (state.format !== "markdown") {
    showError("Ten format jest dostępny po zapisie do wybranego folderu.");
    return;
  }
  let name = filenameInput.value.trim() || "scany";
  name = name.replace(/[\\/]/g, "-");
  if (!name.toLowerCase().endsWith(".md")) name += ".md";
  const url = URL.createObjectURL(new Blob([state.markdown], { type: "text/markdown;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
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
updateFormat();
initOutputFolder();
checkHealth();

const $ = (id) => document.getElementById(id);
const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });
const supported = /\.(pdf|png|jpe?g|gif|webp|tiff?|bmp)$/i;
const maxBytes = 200 * 1024 * 1024;
const state = { files: [], busy: false, markdown: "" };

const fileInput = $("file-input");
const folderInput = $("folder-input");
const fileList = $("file-list");
const runButton = $("run-ocr");
const output = $("markdown-output");
const copyButton = $("copy-markdown");
const downloadButton = $("download-markdown");

if (!("webkitdirectory" in folderInput)) $("choose-folder").hidden = true;

function fileName(file) {
  return file.webkitRelativePath || file.name;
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
    return ok;
  } catch {
    status.dataset.state = "error";
    $("server-label").textContent = "Serwer OCR niedostępny";
    return false;
  }
}

async function runOcr() {
  if (state.busy || !state.files.length) return;
  state.busy = true;
  clearError();
  renderFiles();
  $("result-empty").hidden = true;
  output.hidden = true;
  $("result-loading").hidden = false;
  $("result-status").textContent = "Przetwarzanie dokumentów.";
  $("loading-label").textContent = `OCR: ${state.files.length} plików.`;
  copyButton.disabled = true;
  downloadButton.disabled = true;

  const form = new FormData();
  for (const file of state.files) form.append("files", file, fileName(file));

  try {
    const healthy = await checkHealth();
    if (!healthy) throw new Error("Uruchom serwer OCR poleceniem skanllm serve.");
    const response = await fetch("/api/ocr", { method: "POST", body: form });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "OCR nie powiodło się.");
    if (!data.markdown && data.errors?.length) throw new Error(`Nie przetworzono plików: ${data.errors.join("; ")}`);
    if (!data.markdown) throw new Error("Model nie zwrócił tekstu. Sprawdź wybrane dokumenty.");
    showResult(data.markdown);
    $("result-status").textContent = `Gotowe: ${data.files.length} plików w jednym dokumencie.`;
    if (data.errors?.length) showError(`Część plików nie została przetworzona: ${data.errors.join("; ")}`);
  } catch (error) {
    $("result-status").textContent = "OCR nie został zakończony.";
    showError(error instanceof TypeError ? "Nie udało się połączyć z lokalnym interfejsem." : error.message);
    if (state.markdown) {
      output.textContent = state.markdown;
      output.hidden = false;
      copyButton.disabled = false;
      downloadButton.disabled = false;
    } else {
      $("result-empty").hidden = false;
    }
  } finally {
    state.busy = false;
    $("result-loading").hidden = true;
    renderFiles();
  }
}

function downloadMarkdown() {
  if (!state.markdown) return;
  let name = $("filename").value.trim() || "scany.md";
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

$("choose-files").addEventListener("click", () => fileInput.click());
$("choose-folder").addEventListener("click", () => folderInput.click());
fileInput.addEventListener("change", () => { addFiles(fileInput.files); fileInput.value = ""; });
folderInput.addEventListener("change", () => { addFiles(folderInput.files); folderInput.value = ""; });
runButton.addEventListener("click", runOcr);
copyButton.addEventListener("click", copyMarkdown);
downloadButton.addEventListener("click", downloadMarkdown);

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
checkHealth();

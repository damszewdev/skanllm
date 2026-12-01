const $ = (id) => document.getElementById(id);
const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });
const supported = /\.(pdf|png|jpe?g|gif|webp|tiff?|bmp)$/i;
const maxBytes = 200 * 1024 * 1024;
const formatExtensions = { markdown: "md", html: "html", docx: "docx", odt: "odt", epub: "epub", doclang: "dclg" };
const suryaModel = "hf://datalab-to/surya-ocr-2.5-gguf:Q8_0";
const lightonModel = "hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M";
const defaultSettings = { engine: "surya", model: suryaModel, url: "http://127.0.0.1:8080/v1", parallel: 4, dpi: 192, pandocChunkPages: 50, webpImages: true, grounding: true, flowFix: true, flowQwen: true, flowModel: "lfm3-1.7b", language: "system" };
function loadSettings() {
  try {
    const saved = JSON.parse(localStorage.getItem("skanllm-settings") || "null");
    if (!saved || !["surya", "lighton", "chrome-lens"].includes(saved.engine)) return { ...defaultSettings };
    const engine = saved.engine;
    const model = engine === "lighton" ? lightonModel : engine === "surya" ? suryaModel : saved.model || "";
    return {
      engine,
      model,
      url: saved.url || defaultSettings.url,
      parallel: Math.min(32, Math.max(1, Number(saved.parallel) || 4)),
      dpi: Math.min(600, Math.max(72, Number(saved.dpi) || 192)),
      pandocChunkPages: Math.min(1000, Math.max(1, Number(saved.pandocChunkPages) || 50)),
      webpImages: true,
      grounding: saved.grounding !== false,
      flowFix: saved.flowFix !== false,
      flowQwen: saved.flowQwen !== false,
      flowModel: saved.flowModel === "qwen3.5-9b" ? "qwen3.5-9b" : "lfm3-1.7b",
      language: saved.language || "system",
    };
  } catch {
    return { ...defaultSettings };
  }
}

const state = {
  settings: loadSettings(),
  files: [],
  busy: false,
  markdown: "",
  format: "markdown",
  downloadUrl: "",
  batch: false,
  singleFilename: "scany",
  autoFilename: "scany",
  firstFileName: "",
  results: [],
  selectedResult: 0,
};

const translations = {
  code: "pl",
  catalog: {},
  languages: [],
};

function t(key, values = {}) {
  let text = translations.catalog[key] || key;
  for (const [name, value] of Object.entries(values)) text = text.replaceAll(`{${name}}`, String(value));
  return text;
}

function browserLanguage(systemCode) {
  const preferences = Array.isArray(navigator.languages) ? navigator.languages : [navigator.language || systemCode];
  const available = new Set(translations.languages.map((language) => language.code));
  for (const preference of preferences) {
    const code = String(preference || "").split(/[-_]/)[0].toLowerCase();
    if (available.has(code)) return code;
  }
  return systemCode || "en";
}

async function loadI18n() {
  const metadata = await (await fetch("/api/languages")).json();
  translations.languages = Array.isArray(metadata.languages) ? metadata.languages : [];
  const forced = new URLSearchParams(location.search).get("lang");
  const preference = forced || state.settings.language || "system";
  const code = preference === "system" ? browserLanguage(metadata.system) : preference;
  const response = await fetch(`/api/locales/${encodeURIComponent(code)}`);
  if (!response.ok) throw new Error(`Missing locale: ${code}`);
  const payload = await response.json();
  translations.code = payload.code;
  translations.catalog = payload.catalog || {};
  document.documentElement.lang = translations.code;

  const current = preference;
  languageSelect.replaceChildren();
  const system = new Option(t("settings.language_system"), "system");
  languageSelect.append(system);
  for (const language of translations.languages) languageSelect.append(new Option(language.name, language.code));
  languageSelect.value = current;
  applyTranslations();
}

function applyTranslations() {
  for (const element of document.querySelectorAll("[data-i18n]")) {
    element.textContent = t(element.dataset.i18n);
  }
  for (const element of document.querySelectorAll("[data-i18n-aria]")) {
    element.setAttribute("aria-label", t(element.dataset.i18nAria));
  }
  for (const element of document.querySelectorAll("[data-i18n-values]")) {
    const values = Object.fromEntries(
      element.dataset.i18nValues.split(",").map((pair) => pair.split(":").map((part) => part.trim())),
    );
    element.textContent = t(element.dataset.i18n, values);
  }
  document.title = t("browser.page_title");
}

const fileInput = $("file-input");
const folderInput = $("folder-input");
const htmlInput = $("html-input");
const importHtmlButton = $("import-html");
const fileList = $("file-list");
const runButton = $("run-ocr");
const output = $("markdown-output");
const copyButton = $("copy-markdown");
const downloadButton = $("download-markdown");
const openSettingsButton = $("open-settings");
const settingsDialog = $("settings-dialog");
const settingsForm = $("settings-form");
const engineSelect = $("ocr-engine");
const languageSelect = $("ui-language");
const urlInput = $("ocr-url");
const parallelInput = $("ocr-parallel");
const dpiInput = $("ocr-dpi");
const pandocChunkInput = $("pandoc-chunk-pages");
const groundingInput = $("grounding");
const flowFixInput = $("fix-flow");
const editorActiveInput = $("editor-active");
const editorModelSelect = $("editor-model");
const settingsStatus = $("settings-status");
const formatSelect = $("export-format");
const filenameInput = $("filename");
const modeInputs = [...document.querySelectorAll('input[name="output-mode"]')];
const batchResults = $("batch-results");
const currentProgress = $("current-file-progress");
const currentProgressBlock = $("current-progress-block");
const currentProgressCount = $("current-progress-count");
const currentFileLabel = $("current-file-label");
const currentFileMetrics = $("current-file-metrics");
const queueProgress = $("queue-progress");
const queueProgressBlock = $("queue-progress-block");
const queueProgressCount = $("queue-progress-count");

if (!("webkitdirectory" in folderInput)) $("choose-folder").hidden = true;

function fileName(file) {
  return file.webkitRelativePath || file.name;
}

function outputName(value) {
  return value.trim().replace(/\.(md|html|docx|odt|epub|dclg)$/i, "") || "scany";
}

function updateAutoFilename() {
  if (state.batch) return;
  const current = state.singleFilename;
  if (!state.files.length) {
    if (current === state.autoFilename || current === "scany") {
      state.singleFilename = "scany";
      state.autoFilename = "scany";
      filenameInput.value = "scany";
    }
    return;
  }
  if (current !== "scany" && current !== state.autoFilename) return;
  const source = state.firstFileName || fileName(state.files[0]);
  const stem = source.replace(/\.[^.]+$/, "");
  state.singleFilename = stem;
  state.autoFilename = stem;
  filenameInput.value = stem;
}

function updateFormat() {
  state.format = formatSelect.value;
  downloadButton.textContent = state.batch ? t("browser.download_zip") : t("browser.download", { extension: formatExtensions[state.format] });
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
  filenameInput.placeholder = batch ? t("browser.placeholder_batch") : t("browser.placeholder_single");
  $("filename-help").textContent = batch
    ? t("browser.batch_name_help")
    : t("browser.filename_help");
  $("result-status").textContent = batch ? t("browser.batch_result") : t("browser.single_result");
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
  openSettingsButton.disabled = state.busy;
  filenameInput.disabled = state.busy || state.batch;
  for (const input of modeInputs) input.disabled = state.busy;
  for (const button of fileList.querySelectorAll("button")) button.disabled = state.busy;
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
    empty.textContent = t("browser.selected_note");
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
    remove.setAttribute("aria-label", `${t("main.remove")} ${fileName(file)}`);
    remove.disabled = state.busy;
    remove.addEventListener("click", () => {
      state.files = state.files.filter((entry) => entry !== file);
      if (state.firstFileName === fileName(file)) {
        state.firstFileName = state.files.length ? fileName(state.files[0]) : "";
      }
      renderFiles();
      updateAutoFilename();
    });
    item.append(name, size, remove);
    fileList.append(item);
  }
  const total = state.files.reduce((sum, file) => sum + file.size, 0);
  $("file-summary").textContent = state.files.length
    ? t("browser.files_count", { count: state.files.length, size: formatBytes(total) })
    : t("browser.no_files");
  updateControls();
}

function addFiles(files) {
  if (state.busy) return;
  const incoming = [...files].filter((file) => supported.test(file.name) && file.size > 0);
  if (files.length && !incoming.length) showError(t("browser.invalid_type"));
  if (!state.files.length && incoming.length) state.firstFileName = fileName(incoming[0]);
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
    state.firstFileName = "";
    showError(t("browser.size_limit"));
  }
  renderFiles();
  updateAutoFilename();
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
    preview.textContent = t("browser.preview");
    preview.setAttribute("aria-pressed", "false");
    preview.addEventListener("click", () => selectBatchResult(index));
    actions.append(preview);
    if (result.download_url) {
      const download = document.createElement("a");
      download.className = "btn btn--secondary";
      download.href = result.download_url;
      download.download = result.filename;
      download.textContent = t("browser.download_short");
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

function formatSpeed(speed) {
  const value = new Intl.NumberFormat(translations.code, { maximumFractionDigits: 1 }).format(speed);
  return `${value} ${t("browser.speed_unit")}`;
}

function formatEta(seconds) {
  const total = Math.max(0, Math.floor(seconds || 0));
  if (total < 60) return `${total} s`;
  const minutes = Math.floor(total / 60);
  const secs = total % 60;
  if (minutes < 60) return `${minutes} min${secs ? ` ${secs} s` : ""}`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return `${hours}h${rest ? ` ${rest} min` : ""}`;
}

function resetProgress(total) {
  $("result-loading").hidden = false;
  currentProgressBlock.dataset.state = "active";
  queueProgressBlock.dataset.state = "active";
  currentProgress.removeAttribute("max");
  currentProgress.removeAttribute("value");
  currentFileMetrics.hidden = true;
  queueProgress.max = total;
  queueProgress.value = 0;
  currentProgressCount.textContent = t("browser.waiting");
  currentFileLabel.textContent = t("browser.preparing");
  queueProgressCount.textContent = t("browser.queue_count", { current: 0, total });
  queueProgress.setAttribute("aria-valuetext", queueProgressCount.textContent);
}

function updateCurrentFile(event) {
  currentProgressBlock.dataset.state = "active";
  if (event.type === "file-start") {
    currentProgress.removeAttribute("max");
    currentProgress.removeAttribute("value");
    currentProgressCount.textContent = t("browser.loading");
    currentFileLabel.textContent = t("browser.file_preparing", { name: event.name });
    currentFileMetrics.hidden = true;
  } else if (event.type === "file-pages") {
    currentProgress.max = event.pages;
    currentProgress.value = 0;
    currentProgressCount.textContent = t("browser.queue_count", { current: 0, total: event.pages });
    currentFileLabel.textContent = t("browser.ocr_running", { name: event.name });
    currentFileMetrics.hidden = true;
  } else if (event.type === "page-progress") {
    currentProgress.max = event.total_pages;
    currentProgress.value = event.processed_pages;
    currentProgressCount.textContent = t("browser.queue_count", { current: event.processed_pages, total: event.total_pages });
    currentFileLabel.textContent = t("browser.ocr_running", { name: event.name });
    currentFileMetrics.textContent = t("browser.page_metrics", { speed: formatSpeed(event.pages_per_second), eta: formatEta(event.eta_seconds) });
    currentFileMetrics.hidden = false;
  } else if (event.type === "file-stage") {
    currentProgress.removeAttribute("max");
    currentProgress.removeAttribute("value");
    currentProgressCount.textContent = t("browser.saving");
    currentFileLabel.textContent = t("browser.file_stage", { name: event.name, stage: event.stage.toLowerCase() });
    currentFileMetrics.hidden = true;
  }
  currentProgress.setAttribute("aria-valuetext", `${currentFileLabel.textContent} ${currentProgressCount.textContent}`);
}

function finishCurrentFile(event, failed = false) {
  currentProgress.max = 1;
  currentProgress.value = 1;
  currentProgressBlock.dataset.state = failed ? "error" : "done";
  currentProgressCount.textContent = failed ? t("messages.error") : t("common.ready");
  currentFileLabel.textContent = failed ? `${event.name}: ${event.error}` : event.name;
  currentProgress.setAttribute("aria-valuetext", currentFileLabel.textContent);
  queueProgress.value = Math.max(Number(queueProgress.value) || 0, event.index + 1);
  queueProgressCount.textContent = t("browser.queue_count", { current: queueProgress.value, total: queueProgress.max });
  queueProgress.setAttribute("aria-valuetext", queueProgressCount.textContent);
}

const modelNames = {
  "hf://datalab-to/surya-ocr-2.5-gguf:Q8_0": "Surya 2.5 Q8_0",
  "hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M": "LightOnOCR 3 Q4_K_M",
  "hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q8_0": "LightOnOCR 3 Q8_0",
};

function modelLabel(settings) {
  if (settings.engine === "chrome-lens") return "Chrome Lens";
  if (modelNames[settings.model]) return modelNames[settings.model];
  const reference = String(settings.model || "").replace(/^hf:\/\//, "");
  return reference.split(":")[0].split("/").pop() || reference;
}

const editorModelNames = {
  "lfm3-1.7b": "LFM3 1.7B Q4_K_M",
  "qwen3.5-9b": "Qwen3.5 9B Q4_K_M",
};

function settingsSummary(settings) {
  const flags = [];
  if (settings.engine === "chrome-lens") flags.push("chmura");
  else if (settings.grounding) flags.push("grounding");
  if (settings.engine === "lighton") flags.push("MTP");
  if (settings.flowFix) flags.push("fix-flow");
  if (settings.flowFix && settings.flowQwen) flags.push(editorModelNames[settings.flowModel] || settings.flowModel);
  if (settings.webpImages) flags.push("WebP");
  return [modelLabel(settings), ...flags].join(" · ");
}

function settingsDetails(settings) {
  return [
    settings.engine === "chrome-lens" ? "Chrome Lens" : settings.model,
    `grounding: ${settings.grounding ? t("browser.enabled") : t("browser.disabled")}`,
    `fix flow: ${settings.flowFix ? t("browser.enabled") : t("browser.disabled")}`,
    `${t("browser.editor_model")}: ${settings.flowFix && settings.flowQwen ? (editorModelNames[settings.flowModel] || settings.flowModel) : t("browser.disabled")}`,
    `WebP: ${settings.webpImages ? t("browser.enabled") : t("browser.disabled")}`,
    `DPI: ${settings.dpi}`,
    `${t("browser.parallel")}: ${settings.parallel}`,
  ].join("\n");
}

function updateServerLabel() {
  const label = $("server-label");
  const status = $("server-state");
  label.textContent = settingsSummary(state.settings);
  status.title = settingsDetails(state.settings);
}

function updatePrivacyNote() {
  $("privacy-note").textContent = state.settings.engine === "chrome-lens"
    ? t("browser.privacy_cloud")
    : t("browser.privacy_local");
}

function updateEngineFields() {
  const lens = engineSelect.value === "chrome-lens";
  $("url-field").hidden = lens;
  parallelInput.disabled = lens;
  dpiInput.disabled = lens;
  groundingInput.disabled = lens;
  editorActiveInput.disabled = !flowFixInput.checked;
  editorModelSelect.disabled = !flowFixInput.checked || !editorActiveInput.checked;
  $("cloud-warning").hidden = !lens;
}

function fillSettingsForm() {
  engineSelect.value = state.settings.engine;
  if (languageSelect.options.length) languageSelect.value = state.settings.language;
  urlInput.value = state.settings.url;
  parallelInput.value = state.settings.parallel;
  dpiInput.value = state.settings.dpi;
  pandocChunkInput.value = state.settings.pandocChunkPages;
  groundingInput.checked = state.settings.grounding;
  flowFixInput.checked = state.settings.flowFix;
  editorActiveInput.checked = state.settings.flowQwen;
  editorModelSelect.value = state.settings.flowModel || "lfm3-1.7b";
  updateEngineFields();
}

function readSettingsForm() {
  const engine = engineSelect.value;
  const parallel = Number(parallelInput.value);
  const dpi = Number(dpiInput.value);
  const pandocChunkPages = Number(pandocChunkInput.value);
  if (parallel < 1 || parallel > 32) throw new Error(t("browser.invalid_parallel"));
  if (dpi < 72 || dpi > 600) throw new Error(t("browser.invalid_dpi"));
  if (pandocChunkPages < 1 || pandocChunkPages > 1000) throw new Error(t("browser.invalid_pandoc"));
  const url = engine === "chrome-lens" ? state.settings.url : urlInput.value.trim();
  if (engine !== "chrome-lens") {
    const parsed = new URL(url);
    if (parsed.protocol !== "http:") throw new Error(t("browser.invalid_url"));
  }
  return {
    engine,
    model: engine === "lighton" ? lightonModel : engine === "surya" ? suryaModel : state.settings.model || "",
    url,
    parallel,
    dpi,
    pandocChunkPages,
    webpImages: true,
    grounding: groundingInput.checked,
    flowFix: flowFixInput.checked,
    flowQwen: flowFixInput.checked && editorActiveInput.checked,
    flowModel: editorModelSelect.value,
    language: languageSelect.value,
  };
}

async function saveSettings(event) {
  event.preventDefault();
  try {
    state.settings = readSettingsForm();
    try { localStorage.setItem("skanllm-settings", JSON.stringify(state.settings)); } catch {}
    await loadI18n();
    updatePrivacyNote();
    updateServerLabel();
    settingsStatus.textContent = t("browser.settings_saved");
    settingsDialog.close();
    clearError();
  } catch (error) {
    settingsStatus.textContent = error.message;
  }
}

function openSettings() {
  fillSettingsForm();
  settingsStatus.textContent = "";
  settingsDialog.showModal();
}

async function readOcrStream(response, onEvent) {
  if (!response.body) throw new Error(t("browser.stream_error"));
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let result = null;
  const consume = (line) => {
    if (!line.trim()) return;
    const event = JSON.parse(line);
    if (event.type === "done") result = event.result;
    else if (event.type === "error") throw new Error(event.error || t("browser.ocr_error"));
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
  if (!result) throw new Error(t("browser.stream_incomplete"));
  return result;
}

async function runOcr() {
  if (state.busy || !state.files.length) return;
  if ((state.markdown || state.results.length) && !confirm(t("browser.replace_result"))) return;
  state.busy = true;
  state.downloadUrl = "";
  clearError();
  renderFiles();
  $("result-empty").hidden = true;
  output.hidden = true;
  batchResults.hidden = true;
  $("result-status").textContent = state.batch ? t("browser.progress_batch") : t("browser.progress_docs");
  copyButton.disabled = true;
  downloadButton.disabled = true;
  downloadButton.textContent = state.batch ? t("browser.download_zip") : t("browser.download", { extension: formatExtensions[state.format] });
  resetProgress(state.files.length);

  const form = new FormData();
  for (const file of state.files) form.append("files", file, fileName(file));
  form.append("format", state.format);
  form.append("filename", outputName(filenameInput.value));
  form.append("batch", state.batch ? "1" : "0");
  form.append("engine", state.settings.engine);
  form.append("model", state.settings.model);
  form.append("ocr_url", state.settings.url);
  form.append("parallel", String(state.settings.parallel));
  form.append("dpi", String(state.settings.dpi));
  form.append("pandoc_chunk_pages", String(state.settings.pandocChunkPages));
  form.append("grounding", state.settings.grounding ? "1" : "0");
  form.append("fix_flow", state.settings.flowFix ? "1" : "0");
  form.append("flow_qwen", state.settings.flowQwen ? "1" : "0");
  form.append("flow_model", state.settings.flowModel || "lfm3-1.7b");
  form.append("webp_images", state.settings.webpImages ? "1" : "0");

  try {
    const response = await fetch("/api/ocr/stream", { method: "POST", body: form });
    if (!response.ok || response.headers.get("Content-Type")?.includes("application/json")) {
      const error = await response.json();
      throw new Error(error.error || t("browser.ocr_error"));
    }
    const data = await readOcrStream(response, (event) => {
      if (event.type === "start") resetProgress(event.total);
      else if (["file-start", "file-pages", "page-progress", "file-stage"].includes(event.type)) updateCurrentFile(event);
      else if (event.type === "file-done") finishCurrentFile(event);
      else if (event.type === "file-error") finishCurrentFile(event, true);
      else if (event.type === "flow-progress") {
        currentProgress.max = Math.max(1, event.total);
        currentProgress.value = event.current;
        currentProgressCount.textContent = `${event.current}/${event.total}`;
        const stageKeys = { "Porządkuję kolejność bloków": "progress.ordering", "Łączę fragmenty zdań": "progress.merging" };
        const stage = stageKeys[event.stage] ? t(stageKeys[event.stage]) : event.stage;
        currentFileLabel.textContent = stage;
        currentFileMetrics.hidden = true;
        currentProgress.setAttribute("aria-valuetext", `${stage}: ${event.current}/${event.total}`);
      } else if (event.type === "flow-warning" || event.type === "model-warning") {
        currentFileLabel.textContent = event.message;
      } else if (event.type === "flow-done") {
        currentFileLabel.textContent = t("browser.fix_flow_result", { repeated: event.repeated_removed, merged: event.blocks_merged, headings: event.headings });
      } else if (event.type === "output-stage" || event.type === "flow-stage" || event.type === "model-stage") {
        currentProgress.removeAttribute("max");
        currentProgress.removeAttribute("value");
        currentProgressCount.textContent = t("browser.finishing");
        const stage = event.stage_key ? t(event.stage_key, { model: event.model || "" }) : event.stage;
        currentFileLabel.textContent = stage;
        currentFileMetrics.hidden = true;
        currentProgress.setAttribute("aria-valuetext", stage);
      }
    });

    if (state.batch) {
      if (!data.results.length && data.errors?.length) throw new Error(t("browser.unprocessed", { errors: data.errors.join("; ") }));
      renderBatchResults(data.results, data.errors || []);
      const saved = data.results.length > 0 && data.results.every((result) => result.saved_path);
      const downloadable = data.results.some((result) => result.download_id);
      $("result-status").textContent = saved
        ? t("browser.output_saved", { count: data.results.length })
        : t("browser.results_ready", { count: data.results.length });
      downloadButton.disabled = !downloadable;
      downloadButton.textContent = saved ? t("browser.saved") : t("browser.download_zip");
    } else {
      if (!data.markdown && data.errors?.length) throw new Error(t("browser.unprocessed", { errors: data.errors.join("; ") }));
      if (!data.markdown) throw new Error(t("browser.no_result"));
      showResult(data.markdown);
      if (data.saved_path) {
        $("result-status").textContent = t("browser.output_saved_path", { path: data.saved_path });
        downloadButton.disabled = true;
        downloadButton.textContent = t("browser.saved");
      } else if (data.download_url) {
        state.downloadUrl = data.download_url;
        downloadButton.disabled = false;
        $("result-status").textContent = t("browser.ocr_ready", { count: data.files.length });
      } else {
        downloadButton.disabled = false;
        $("result-status").textContent = t("browser.ocr_ready", { count: data.files.length });
      }
    }
    if (data.errors?.length) showError(t("browser.unprocessed", { errors: data.errors.join("; ") }));
  } catch (error) {
    $("result-status").textContent = t("browser.ocr_incomplete");
    queueProgressBlock.dataset.state = "error";
    showError(error instanceof TypeError ? t("browser.connection_error") : error.message);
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

async function importHtml(file) {
  if (state.busy) return;
  if ((state.markdown || state.results.length) && !confirm(t("browser.replace_result"))) return;
  state.busy = true;
  state.downloadUrl = "";
  state.batch = false;
  state.results = [];
  importHtmlButton.disabled = true;
  for (const input of modeInputs) input.checked = input.value === "single";
  clearError();
  $("result-empty").hidden = true;
  output.hidden = true;
  batchResults.hidden = true;
  $("result-status").textContent = t("browser.importing_html");
  copyButton.disabled = true;
  downloadButton.disabled = true;
  downloadButton.textContent = t("browser.download", { extension: formatExtensions[state.format] });
  resetProgress(1);
  currentFileLabel.textContent = t("browser.importing_html");

  const form = new FormData();
  form.append("html", file, file.name);
  form.append("format", state.format);
  form.append("filename", outputName(filenameInput.value));
  form.append("grounding", state.settings.grounding ? "1" : "0");
  form.append("fix_flow", state.settings.flowFix ? "1" : "0");
  form.append("flow_qwen", state.settings.flowQwen ? "1" : "0");
  form.append("flow_model", state.settings.flowModel || "lfm3-1.7b");
  form.append("pandoc_chunk_pages", String(state.settings.pandocChunkPages));
  form.append("webp_images", state.settings.webpImages ? "1" : "0");
  form.append("ocr_url", state.settings.url);

  try {
    const response = await fetch("/api/import-html", { method: "POST", body: form });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || t("browser.ocr_error"));
    if (!data.markdown) throw new Error(t("browser.no_result"));
    showResult(data.markdown);
    if (data.saved_path) {
      $("result-status").textContent = t("browser.output_saved_path", { path: data.saved_path });
      downloadButton.disabled = true;
      downloadButton.textContent = t("browser.saved");
    } else if (data.download_url) {
      state.downloadUrl = data.download_url;
      downloadButton.disabled = false;
      $("result-status").textContent = t("browser.ocr_ready", { count: 1 });
    } else {
      downloadButton.disabled = false;
      $("result-status").textContent = t("browser.ocr_ready", { count: 1 });
    }
  } catch (error) {
    $("result-status").textContent = t("browser.ocr_incomplete");
    queueProgressBlock.dataset.state = "error";
    showError(error instanceof TypeError ? t("browser.connection_error") : error.message);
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
    importHtmlButton.disabled = false;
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
    showError(t("browser.no_files_download"));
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
      throw new Error(error.error || t("browser.zip_error"));
    }
    downloadBlob(await response.blob(), "skanllm-batch.zip");
  } catch (error) {
    showError(error.message || t("browser.zip_download_error"));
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
    showError(t("browser.saved_folder_only"));
    return;
  }
  const name = `${outputName(filenameInput.value).replace(/[\\/]/g, "-")}.md`;
  downloadBlob(new Blob([state.markdown], { type: "text/markdown;charset=utf-8" }), name);
}

async function copyMarkdown() {
  if (!state.markdown) return;
  try {
    await navigator.clipboard.writeText(state.markdown);
    copyButton.textContent = t("common.copied");
    setTimeout(() => { copyButton.textContent = t("common.copy"); }, 1600);
  } catch {
    showError(t("browser.copy_error"));
  }
}

$("choose-files").addEventListener("click", () => fileInput.click());
$("choose-folder").addEventListener("click", () => folderInput.click());
importHtmlButton.addEventListener("click", () => htmlInput.click());
htmlInput.addEventListener("change", () => {
  const file = htmlInput.files[0];
  htmlInput.value = "";
  if (file) importHtml(file);
});
fileInput.addEventListener("change", () => { addFiles(fileInput.files); fileInput.value = ""; });
folderInput.addEventListener("change", () => { addFiles(folderInput.files); folderInput.value = ""; });
runButton.addEventListener("click", runOcr);
openSettingsButton.addEventListener("click", openSettings);
$("close-settings").addEventListener("click", () => settingsDialog.close());
settingsForm.addEventListener("submit", saveSettings);
$("restore-defaults").addEventListener("click", () => {
  parallelInput.value = 4;
  dpiInput.value = 192;
  pandocChunkInput.value = 50;
});
engineSelect.addEventListener("change", updateEngineFields);
flowFixInput.addEventListener("change", updateEngineFields);
editorActiveInput.addEventListener("change", updateEngineFields);
formatSelect.addEventListener("change", updateFormat);
for (const input of modeInputs) {
  input.addEventListener("change", () => setOutputMode(input.value === "batch"));
}
filenameInput.addEventListener("input", () => {
  if (!state.batch) {
    state.singleFilename = filenameInput.value;
    state.autoFilename = filenameInput.value;
  }
});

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

window.addEventListener("beforeunload", (event) => {
  if (!state.busy && !state.markdown && !state.results.length) return;
  event.preventDefault();
  event.returnValue = "";
});

async function initialize() {
  await loadI18n();
  renderFiles();
  setOutputMode(false);
  updatePrivacyNote();
  updateServerLabel();
}

initialize().catch((error) => showError(error.message || String(error)));

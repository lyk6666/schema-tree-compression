const state = {
  report: null,
  profile: "covering",
  database: null,
  searchTimer: null,
};

const elements = {
  database: document.querySelector("#database-select"),
  budget: document.querySelector("#token-budget"),
  run: document.querySelector("#run-button"),
  status: document.querySelector("#run-status"),
  progress: document.querySelector("#progress-track"),
  tree: document.querySelector("#schema-tree"),
  depth: document.querySelector("#depth-select"),
  search: document.querySelector("#schema-search"),
  searchResults: document.querySelector("#search-results"),
  decisions: document.querySelector("#decision-list"),
  decisionCount: document.querySelector("#decision-count"),
  comparison: document.querySelector("#profile-comparison"),
  openJson: document.querySelector("#open-json"),
  toast: document.querySelector("#toast"),
};

function formatNumber(value) {
  return Number.isFinite(Number(value)) ? Number(value).toLocaleString() : "-";
}

function formatRatio(output, source) {
  if (!source) return "-";
  return `${((output / source) * 100).toFixed(2)}%`;
}

function setStatus(text, kind = "neutral") {
  elements.status.textContent = text;
  elements.status.className = `status-badge ${kind}`;
}

function showToast(message) {
  elements.toast.textContent = message;
  elements.toast.hidden = false;
  window.clearTimeout(showToast.timer);
  showToast.timer = window.setTimeout(() => { elements.toast.hidden = true; }, 4500);
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || `Request failed: ${response.status}`);
  return payload;
}

function currentFile() {
  return state.report?.files?.find(
    item => item.status === "completed" && item.database_name === state.database
  );
}

function validationText(file, profile) {
  if (!file) return "-";
  if (profile === "aggressive") return file.aggressive.budget_met ? "Budget met" : "Over budget";
  return file[profile].validation_passed ? "Passed" : "Failed";
}

function renderMetrics() {
  const file = currentFile();
  const profile = file?.[state.profile];
  const source = file?.source;
  document.querySelector("#metric-source").textContent = source ? formatNumber(source.bytes) : "-";
  document.querySelector("#metric-output").textContent = profile ? formatNumber(profile.bytes) : "-";
  document.querySelector("#metric-ratio").textContent = profile && source ? formatRatio(profile.bytes, source.bytes) : "-";
  document.querySelector("#metric-tokens").textContent = profile ? formatNumber(profile.estimated_tokens) : "-";
  document.querySelector("#metric-validation").textContent = validationText(file, state.profile);
  document.querySelector("#metric-prompt").textContent = profile ? formatNumber(profile.prompt_estimated_tokens) : "-";

  elements.comparison.replaceChildren();
  for (const name of ["exact", "covering", "aggressive"]) {
    const row = document.createElement("tr");
    if (name === state.profile) row.className = "active-row";
    const values = file ? [name, formatNumber(file[name].bytes), formatRatio(file[name].bytes, file.source.bytes), formatNumber(file[name].estimated_tokens)] : [name, "-", "-", "-"];
    values.forEach(value => {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.appendChild(cell);
    });
    elements.comparison.appendChild(row);
  }

  if (state.database) {
    elements.openJson.href = `/api/download?database=${encodeURIComponent(state.database)}&profile=${state.profile}`;
  }
}

function scalarNode(value) {
  const span = document.createElement("span");
  if (value === null) {
    span.className = "tree-null";
    span.textContent = "null";
  } else if (typeof value === "string") {
    span.className = "tree-string";
    span.textContent = JSON.stringify(value);
  } else if (typeof value === "number") {
    span.className = "tree-number";
    span.textContent = String(value);
  } else if (typeof value === "boolean") {
    span.className = "tree-boolean";
    span.textContent = String(value);
  } else {
    span.textContent = String(value);
  }
  return span;
}

function treeNode(key, value, depth = 0) {
  const container = document.createElement("div");
  if (value === null || typeof value !== "object") {
    const keySpan = document.createElement("span");
    keySpan.className = "tree-key";
    keySpan.textContent = `${key}: `;
    container.append(keySpan, scalarNode(value));
    return container;
  }
  const details = document.createElement("details");
  details.open = depth < 2;
  const summary = document.createElement("summary");
  const count = Array.isArray(value) ? value.length : Object.keys(value).length;
  summary.textContent = `${key} ${Array.isArray(value) ? `[${count}]` : `{${count}}`}`;
  details.appendChild(summary);
  const entries = Array.isArray(value) ? value.map((item, index) => [index, item]) : Object.entries(value);
  entries.forEach(([childKey, child]) => details.appendChild(treeNode(childKey, child, depth + 1)));
  container.appendChild(details);
  return container;
}

async function loadTree() {
  if (!state.database) return;
  elements.tree.textContent = "Loading schema...";
  try {
    const payload = await api(`/api/schema?database=${encodeURIComponent(state.database)}&profile=${state.profile}&depth=${elements.depth.value}&children=100`);
    elements.tree.replaceChildren(treeNode(payload.profile, payload.data));
  } catch (error) {
    elements.tree.textContent = error.message;
  }
}

async function loadDecisions() {
  if (!state.database) return;
  try {
    const payload = await api(`/api/decisions?database=${encodeURIComponent(state.database)}&profile=${state.profile}&limit=200`);
    elements.decisions.replaceChildren();
    elements.decisionCount.textContent = formatNumber(payload.decisions.length);
    payload.decisions.forEach(item => {
      const row = document.createElement("div");
      row.className = "decision-item";
      const title = document.createElement("strong");
      title.textContent = item.path || item.candidate_id || item.operator || "Decision";
      const meta = document.createElement("div");
      meta.className = "decision-meta";
      const operator = document.createElement("span");
      operator.textContent = item.operator || "operator";
      const status = document.createElement("span");
      status.className = `decision-status ${item.status || ""}`;
      status.textContent = item.status || "recorded";
      meta.append(operator, status);
      row.append(title, meta);
      elements.decisions.appendChild(row);
    });
    if (!payload.decisions.length) elements.decisions.textContent = "No decisions for this profile.";
  } catch (error) {
    elements.decisions.textContent = error.message;
  }
}

async function runSearch() {
  const query = elements.search.value.trim();
  if (!query || !state.database) {
    elements.searchResults.hidden = true;
    elements.searchResults.replaceChildren();
    return;
  }
  try {
    const payload = await api(`/api/search?database=${encodeURIComponent(state.database)}&profile=${state.profile}&q=${encodeURIComponent(query)}`);
    elements.searchResults.replaceChildren();
    payload.results.slice(0, 100).forEach(item => {
      const row = document.createElement("div");
      row.className = "search-result";
      const path = document.createElement("code");
      path.textContent = item.path;
      const type = document.createElement("span");
      type.textContent = item.type == null ? "" : String(item.type);
      row.append(path, type);
      elements.searchResults.appendChild(row);
    });
    if (!payload.results.length) elements.searchResults.textContent = "No matching paths.";
    elements.searchResults.hidden = false;
  } catch (error) {
    showToast(error.message);
  }
}

async function refreshReport(keepSelection = true) {
  const previous = keepSelection ? state.database : null;
  state.report = await api("/api/report");
  const completed = (state.report.files || []).filter(item => item.status === "completed");
  elements.database.replaceChildren();
  completed.forEach(item => {
    const option = document.createElement("option");
    option.value = item.database_name;
    option.textContent = item.database_name;
    elements.database.appendChild(option);
  });
  state.database = completed.some(item => item.database_name === previous) ? previous : completed[0]?.database_name || null;
  if (state.database) elements.database.value = state.database;
  const budget = state.report.config?.aggressive_token_budget;
  if (budget) elements.budget.value = budget;
  renderMetrics();
  await Promise.all([loadTree(), loadDecisions()]);
}

async function startRun() {
  const payload = {
    database: state.database || "all",
    token_budget: Number(elements.budget.value),
    min_dynamic_keys: Number(document.querySelector("#min-keys").value),
    min_pattern_coverage: Number(document.querySelector("#pattern-coverage").value),
    min_structural_similarity: Number(document.querySelector("#structural-similarity").value),
    min_structural_coverage: Number(document.querySelector("#structural-coverage").value),
    workload_paths: document.querySelector("#workload-paths").value.split(/\r?\n/).map(value => value.trim()).filter(Boolean),
  };
  try {
    await api("/api/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    setStatus("Running", "running");
    elements.run.disabled = true;
    elements.progress.hidden = false;
  } catch (error) {
    showToast(error.message);
  }
}

async function pollStatus() {
  try {
    const status = await api("/api/status");
    if (status.status === "running") {
      setStatus(status.database ? `${status.stage}: ${status.database}` : status.stage || "Running", "running");
      elements.run.disabled = true;
      elements.progress.hidden = false;
    } else if (status.status === "completed") {
      setStatus("Completed", "success");
      elements.run.disabled = false;
      elements.progress.hidden = true;
      if (pollStatus.last !== "completed") await refreshReport(true);
    } else if (status.status === "failed") {
      setStatus("Failed", "error");
      elements.run.disabled = false;
      elements.progress.hidden = true;
      if (pollStatus.last !== "failed") showToast(status.error || "Compression failed");
    } else {
      setStatus("Ready", "neutral");
      elements.run.disabled = false;
      elements.progress.hidden = true;
    }
    pollStatus.last = status.status;
  } catch (error) {
    setStatus("Disconnected", "error");
  }
}

document.querySelectorAll(".profile-tabs button").forEach(button => {
  button.addEventListener("click", async () => {
    document.querySelectorAll(".profile-tabs button").forEach(item => item.classList.remove("active"));
    button.classList.add("active");
    state.profile = button.dataset.profile;
    renderMetrics();
    await Promise.all([loadTree(), loadDecisions(), runSearch()]);
  });
});

elements.database.addEventListener("change", async () => {
  state.database = elements.database.value;
  renderMetrics();
  await Promise.all([loadTree(), loadDecisions(), runSearch()]);
});
elements.depth.addEventListener("change", loadTree);
document.querySelector("#refresh-tree").addEventListener("click", loadTree);
elements.run.addEventListener("click", startRun);
elements.search.addEventListener("input", () => {
  window.clearTimeout(state.searchTimer);
  state.searchTimer = window.setTimeout(runSearch, 250);
});

refreshReport(false).catch(error => showToast(error.message));
pollStatus();
window.setInterval(pollStatus, 1200);


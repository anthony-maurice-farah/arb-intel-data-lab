const $ = (id) => document.getElementById(id);
const SVG_NS = "http://www.w3.org/2000/svg";
const PLAYBACK_DELAY_MS = 4000;
const numberFormat = new Intl.NumberFormat("en-US", { maximumFractionDigits: 1 });
const shortDateFormat = new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "short", year: "numeric", timeZone: "UTC" });
const clockFormat = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false, timeZone: "UTC" });

// Every path is a static, local interface asset. Runtime data is always written
// using textContent or DOM attributes; no replay string is parsed as HTML.
const ICON_PATHS = {
  external: ["M8 4H4v12h12v-4", "M10 3h7v7", "M17 3l-9 9"],
  "arrow-up-right": ["M5 15 15 5", "M5 5h10v10"],
  "arrow-right": ["M4 10h12", "m11 5 5 5-5 5"],
  "chevron-right": ["m7 4 6 6-6 6"],
  "chevron-left": ["m13 4-6 6 6 6"],
  download: ["M10 3v10", "m6 9 4 4 4-4", "M4 13v4h12v-4"],
  refresh: ["M16 8A6 6 0 0 0 5.2 5.6L3 8", "M3 3v5h5", "M4 12a6 6 0 0 0 10.8 2.4L17 12", "M12 12h5v5"],
  clock: ["M10 4v6l3 2", "M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0Z"],
  history: ["M3 9a7 7 0 1 1 1.6 5.5", "M3 3v6h6", "M10 6v4l3 2"],
  shield: ["M10 2 3.5 5v4.5c0 3.5 2.4 6.5 6.5 8.5 4.1-2 6.5-5 6.5-8.5V5L10 2Z"],
  "check-shield": ["M10 2 3.5 5v4.5c0 3.5 2.4 6.5 6.5 8.5 4.1-2 6.5-5 6.5-8.5V5L10 2Z", "m6.8 9.7 2.1 2.1 4.3-4.3"],
  layers: ["m10 2 8 4-8 4-8-4 8-4Z", "m2 10 8 4 8-4", "m2 14 8 4 8-4"],
  database: ["M17 5c0 1.7-3.1 3-7 3S3 6.7 3 5s3.1-3 7-3 7 1.3 7 3Z", "M3 5v5c0 1.7 3.1 3 7 3s7-1.3 7-3V5", "M3 10v5c0 1.7 3.1 3 7 3s7-1.3 7-3v-5"],
  drive: ["m4 3-2 8v5h16v-5l-2-8H4Z", "M2 11h16", "M13 14h2"],
  alert: ["M9 3a1.2 1.2 0 0 1 2 0l7 12a1.3 1.3 0 0 1-1 2H3a1.3 1.3 0 0 1-1-2L9 3Z", "M10 7v4", "M10 14h.01"],
  info: ["M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0Z", "M10 9v5", "M10 6h.01"],
  check: ["m4 10 4 4 8-8"],
  close: ["m5 5 10 10", "M15 5 5 15"],
  duplicate: ["M7 7h10v10H7V7Z", "M13 7V3H3v10h4"],
  rollback: ["M3 8h8a5 5 0 0 1 0 10", "m7 4-4 4 4 4"],
  rewind: ["m10 5-6 5 6 5V5Z", "M16 5v10", "M3 5v10"],
  code: ["m6 5-4 5 4 5", "m14 5 4 5-4 5", "m12 3-4 14"],
  file: ["M11 2H4v16h12V7l-5-5Z", "M11 2v5h5", "M7 11h6", "M7 14h4"],
  play: ["m7 4 9 6-9 6V4Z"],
  pause: ["M7 4v12", "M13 4v12"],
  run: ["M3 3v14", "m8 4 7 6-7 6V4Z"],
};

const scenarioNotes = {
  "healthy-duplicates": "Change-only persistence",
  "stale-arrival": "Source-time freshness",
  "validation-ordering": "Identity & update ordering",
  "atomic-retry": "Rollback & safe retry",
  "backup-recovery": "Verified backup promotion",
  "disk-guard": "Backpressure & recovery",
};

const decisionKinds = {
  accepted: { label: "Accepted", icon: "check" },
  duplicate: { label: "Duplicate skipped", icon: "duplicate" },
  rejected: { label: "Rejected", icon: "close" },
  out_of_order: { label: "Out of order", icon: "rewind" },
  rollback: { label: "Transaction rolled back", icon: "rollback" },
  blocked: { label: "Intake blocked", icon: "shield" },
  backup_ok: { label: "Backup verified", icon: "check-shield" },
  backup_failed: { label: "Backup rejected", icon: "alert" },
  expired: { label: "Freshness expired", icon: "clock" },
  info: { label: "Observation", icon: "info" },
};

const metricBindings = {
  fresh_count: "metric-fresh",
  stale_count: "metric-stale",
  latest_count: "metric-latest",
  history_count: "metric-history",
  received: "metric-received",
  inserted: "metric-inserted",
  duplicates: "metric-duplicates",
  rejected: "metric-rejected",
  out_of_order: "metric-out-of-order",
};

const state = {
  mode: document.querySelector('meta[name="execution-mode"]')?.content || "recorded",
  catalog: null,
  selectedId: null,
  scenario: null,
  stepIndex: 0,
  playing: false,
  timer: null,
  runController: null,
  catalogController: null,
  requestSerial: 0,
  catalogSerial: 0,
  expandedKeys: new Set(),
};

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function icon(name) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 20 20");
  svg.setAttribute("width", "16");
  svg.setAttribute("height", "16");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", name === "pause" ? "2.5" : "1.5");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  for (const d of ICON_PATHS[name] || ICON_PATHS.info) {
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", d);
    svg.append(path);
  }
  return svg;
}

function initializeIcons() {
  for (const slot of document.querySelectorAll("[data-icon]")) {
    slot.replaceChildren(icon(slot.dataset.icon));
  }
  $("play-icon").replaceChildren(icon("play"));
}

function setText(id, value) {
  $(id).textContent = String(value);
}

function announce(message) {
  setText("announcement", message);
}

function padNumber(value) {
  return String(value).padStart(2, "0");
}

function humanizeToken(value) {
  const clean = value.replaceAll("_", " ");
  return clean ? clean[0].toUpperCase() + clean.slice(1) : clean;
}

function fullTimestamp(value) {
  return value.replace("T", " ").replace(/Z$/, " UTC");
}

function ageLabel(seconds) {
  const sign = seconds < 0 ? "−" : "";
  const absolute = Math.abs(seconds);
  if (absolute < 60) return `${sign}${numberFormat.format(absolute)} s`;
  const minutes = Math.floor(absolute / 60);
  const remainder = absolute % 60;
  return `${sign}${minutes}m ${numberFormat.format(remainder)}s`;
}

function isObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function requireCondition(condition, field) {
  if (!condition) throw new Error(`The response does not match replay schema v1 (${field}).`);
}

function requireText(object, fields, context) {
  for (const field of fields) requireCondition(typeof object[field] === "string", `${context}.${field}`);
}

function requireCount(value, field) {
  requireCondition(typeof value === "number" && Number.isFinite(value) && value >= 0, field);
}

function validateDescriptor(scenario, context) {
  requireCondition(isObject(scenario), context);
  requireText(scenario, ["id", "label", "summary", "lesson", "principle"], context);
  requireCondition(scenario.id.length > 0 && scenario.label.length > 0, `${context}.identity`);
}

function validateScenario(scenario, context = "scenario") {
  validateDescriptor(scenario, context);
  requireCondition(Array.isArray(scenario.steps) && scenario.steps.length > 0, `${context}.steps`);
  for (const [index, step] of scenario.steps.entries()) {
    const stepPath = `${context}.steps[${index}]`;
    requireCondition(isObject(step), stepPath);
    requireText(step, ["title", "at", "message", "operation"], stepPath);
    requireCondition(Number.isFinite(Date.parse(step.at)), `${stepPath}.at`);
    requireCondition(isObject(step.metrics), `${stepPath}.metrics`);
    for (const field of Object.keys(metricBindings)) requireCount(step.metrics[field], `${stepPath}.metrics.${field}`);
    requireCondition(Array.isArray(step.quotes), `${stepPath}.quotes`);
    for (const [quoteIndex, quote] of step.quotes.entries()) {
      const quotePath = `${stepPath}.quotes[${quoteIndex}]`;
      requireCondition(isObject(quote), quotePath);
      requireText(quote, ["key", "source", "event", "market", "outcome", "value", "source_updated_at", "received_at", "status", "detail"], quotePath);
      requireCondition(["fresh", "stale", "clock_skew"].includes(quote.status), `${quotePath}.status`);
      requireCondition(typeof quote.age_s === "number" && Number.isFinite(quote.age_s), `${quotePath}.age_s`);
    }
    requireCondition(Array.isArray(step.decisions), `${stepPath}.decisions`);
    for (const [decisionIndex, decision] of step.decisions.entries()) {
      const decisionPath = `${stepPath}.decisions[${decisionIndex}]`;
      requireCondition(isObject(decision), decisionPath);
      requireText(decision, ["kind", "reason", "record"], decisionPath);
      requireCondition(Object.hasOwn(decisionKinds, decision.kind), `${decisionPath}.kind`);
    }
    requireCondition(isObject(step.storage), `${stepPath}.storage`);
    requireText(step.storage, ["backup_status"], `${stepPath}.storage`);
    for (const field of ["snapshots", "history", "latest"]) requireCount(step.storage[field], `${stepPath}.storage.${field}`);
    for (const field of ["backup_rows", "free_mb"]) {
      if (step.storage[field] !== null) requireCount(step.storage[field], `${stepPath}.storage.${field}`);
    }
    for (const field of ["backup_before_sha256", "backup_after_sha256"]) {
      const value = step.storage[field];
      requireCondition(value === null || (typeof value === "string" && /^[a-f\d]{64}$/i.test(value)), `${stepPath}.storage.${field}`);
    }
    requireCondition(step.input === null || isObject(step.input), `${stepPath}.input`);
  }
  return scenario;
}

function validateCatalog(catalog) {
  requireCondition(isObject(catalog) && catalog.schema_version === 1, "catalog.schema_version");
  requireCondition(catalog.mode === state.mode, "catalog.mode");
  requireCondition(Array.isArray(catalog.scenarios) && catalog.scenarios.length > 0, "catalog.scenarios");
  const ids = new Set();
  for (const [index, scenario] of catalog.scenarios.entries()) {
    const path = `catalog.scenarios[${index}]`;
    validateDescriptor(scenario, path);
    requireCondition(!ids.has(scenario.id), `${path}.unique_id`);
    ids.add(scenario.id);
    if (state.mode === "recorded") validateScenario(scenario, path);
  }
  return catalog;
}

async function fetchJSON(url, options = {}) {
  const response = await fetch(url, { ...options, headers: { Accept: "application/json", ...options.headers } });
  if (!response.ok) throw new Error(`The server returned HTTP ${response.status} for ${url}.`);
  try {
    return await response.json();
  } catch {
    throw new Error(`The response from ${url} was not valid JSON.`);
  }
}

function renderMode() {
  const live = state.mode === "live";
  $("execution-notice").classList.toggle("is-live", live);
  setText("execution-title", live ? "Live Python API" : "Recorded Python replays");
  setText("execution-description", live
    ? "Selecting a scenario executes a fresh Python + SQLite run through the local API."
    : "Results from isolated Python + SQLite runs. This hosted explorer plays them back locally.");
  setText("execution-footnote", live ? "Fresh temporary storage for every run." : "Fictional sources. Inspectable evidence.");
  setText("replay-mode-label", live ? "Live run result" : "Recorded replay");
  setText("controls-explanation", live
    ? "Steps inspect the completed Python run. Run again executes a new isolated scenario through the API."
    : "Playback advances the recorded evidence. Python does not run in this browser.");
  setText("loading-message", live ? "Connecting to the local Python API…" : "Loading recorded Python results…");
  $("run-again").hidden = !live;
}

async function loadCatalog() {
  stopPlayback();
  state.catalogController?.abort();
  state.runController?.abort();
  state.requestSerial += 1;
  const serial = ++state.catalogSerial;
  const controller = new AbortController();
  state.catalogController = controller;
  state.catalog = null;
  state.scenario = null;
  $("loading-panel").hidden = false;
  $("error-panel").hidden = true;
  $("lab-layout").hidden = true;
  $("download-trace").disabled = true;
  const url = state.mode === "live" ? "/api/catalog" : "./replays.json";
  try {
    requireCondition(["recorded", "live"].includes(state.mode), "page.execution_mode");
    const catalog = validateCatalog(await fetchJSON(url, { signal: controller.signal, cache: "no-store" }));
    if (serial !== state.catalogSerial) return;
    state.catalog = catalog;
    renderScenarioNavigation();
    $("loading-panel").hidden = true;
    $("lab-layout").hidden = false;
    await selectScenario(catalog.scenarios[0].id);
  } catch (error) {
    if (error.name === "AbortError" || serial !== state.catalogSerial) return;
    $("loading-panel").hidden = true;
    $("lab-layout").hidden = true;
    $("error-panel").hidden = false;
    setText("error-message", state.mode === "live"
      ? "The local API did not return a usable scenario catalog. Check that the FastAPI server is running, then try again."
      : "The explorer could not read its recorded Python evidence. Please try loading the generated replay file again.");
    setText("error-detail", error.message || "The request could not be completed.");
    announce("Replay evidence could not be loaded. Try again is available.");
  }
}

function renderScenarioNavigation() {
  const fragment = document.createDocumentFragment();
  setText("scenario-count", padNumber(state.catalog.scenarios.length));
  for (const [index, scenario] of state.catalog.scenarios.entries()) {
    const item = element("li");
    const button = element("button", "scenario-button");
    button.type = "button";
    button.dataset.scenarioId = scenario.id;
    button.setAttribute("aria-label", scenario.label);
    button.setAttribute("aria-pressed", "false");
    button.setAttribute("aria-controls", "workspace");
    const top = element("span", "scenario-button-top");
    const number = element("span", "scenario-index mono", padNumber(index + 1));
    number.setAttribute("aria-hidden", "true");
    const arrow = element("span", "scenario-nav-arrow");
    arrow.append(icon("arrow-right"));
    top.append(number, element("span", "scenario-nav-label", scenario.label), arrow);
    button.append(top);
    if (scenarioNotes[scenario.id]) {
      const detail = element("span", "scenario-nav-detail", scenarioNotes[scenario.id]);
      detail.setAttribute("aria-hidden", "true");
      button.append(detail);
    }
    button.addEventListener("click", () => selectScenario(scenario.id));
    item.append(button);
    fragment.append(item);
  }
  $("scenario-list").replaceChildren(fragment);
}

async function selectScenario(id) {
  const descriptor = state.catalog?.scenarios.find((scenario) => scenario.id === id);
  if (!descriptor) return;
  stopPlayback();
  state.runController?.abort();
  const serial = ++state.requestSerial;
  state.selectedId = id;
  state.scenario = null;
  state.stepIndex = 0;
  state.expandedKeys.clear();
  const index = state.catalog.scenarios.indexOf(descriptor);
  for (const button of $("scenario-list").querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.scenarioId === id));
  }
  setText("scenario-position", `Scenario ${padNumber(index + 1)} / ${padNumber(state.catalog.scenarios.length)}`);
  setText("scenario-title", descriptor.label);
  setText("scenario-summary", descriptor.summary);
  setText("scenario-principle", descriptor.principle);
  setText("scenario-lesson", descriptor.lesson);
  $("download-trace").disabled = true;
  $("workspace-content").hidden = true;
  $("run-error").hidden = true;
  $("run-loading").hidden = state.mode !== "live";
  $("workspace").setAttribute("aria-busy", String(state.mode === "live"));
  if (state.mode === "recorded") {
    applyScenario(descriptor);
    return;
  }
  const controller = new AbortController();
  state.runController = controller;
  announce(`Running ${descriptor.label} through the live Python API.`);
  try {
    const scenario = validateScenario(await fetchJSON(`/api/replays/${encodeURIComponent(id)}`, {
      method: "POST",
      signal: controller.signal,
      cache: "no-store",
    }));
    requireCondition(scenario.id === id, "scenario.requested_id");
    if (serial !== state.requestSerial) return;
    applyScenario(scenario);
  } catch (error) {
    if (error.name === "AbortError" || serial !== state.requestSerial) return;
    $("run-loading").hidden = true;
    $("run-error").hidden = false;
    $("workspace").setAttribute("aria-busy", "false");
    setText("run-error-message", `The live API request failed. ${error.message || "Please try the run again."} Recorded results have not been substituted.`);
    announce(`The live run for ${descriptor.label} failed. Run again is available.`);
  }
}

function applyScenario(scenario) {
  state.scenario = scenario;
  state.stepIndex = 0;
  state.expandedKeys.clear();
  $("run-loading").hidden = true;
  $("run-error").hidden = true;
  $("workspace-content").hidden = false;
  $("workspace").setAttribute("aria-busy", "false");
  $("download-trace").disabled = false;
  // The returned live scenario owns the evidence and explanatory copy.
  setText("scenario-title", scenario.label);
  setText("scenario-summary", scenario.summary);
  setText("scenario-principle", scenario.principle);
  setText("scenario-lesson", scenario.lesson);
  renderStepTrack();
  renderStep();
}

function renderStepTrack() {
  const fragment = document.createDocumentFragment();
  for (const [index, step] of state.scenario.steps.entries()) {
    const item = element("li");
    const button = element("button", "step-tab");
    button.type = "button";
    button.dataset.stepIndex = String(index);
    button.setAttribute("aria-label", `Go to step ${index + 1}: ${step.title}`);
    button.title = step.title;
    const title = element("span", "step-tab-title");
    title.append(element("span", "step-tab-index mono", padNumber(index + 1)), document.createTextNode(step.title));
    button.append(title);
    button.addEventListener("click", () => goToStep(index));
    item.append(button);
    fragment.append(item);
  }
  $("step-track").replaceChildren(fragment);
}

function renderStep() {
  if (!state.scenario) return;
  const step = state.scenario.steps[state.stepIndex];
  const at = new Date(step.at);
  setText("step-position", `Step ${state.stepIndex + 1} of ${state.scenario.steps.length}`);
  setText("step-number", padNumber(state.stepIndex + 1));
  setText("step-operation", humanizeToken(step.operation));
  setText("step-title", step.title);
  setText("step-message", step.message);
  setText("step-time", `${clockFormat.format(at)} UTC`);
  $("step-time").dateTime = step.at;
  $("step-time").title = fullTimestamp(step.at);
  $("step-time").setAttribute("aria-label", `Fixture time: ${fullTimestamp(step.at)}`);
  setText("step-date", shortDateFormat.format(at));
  for (const [field, id] of Object.entries(metricBindings)) setText(id, numberFormat.format(step.metrics[field]));
  renderBoard(step.quotes);
  renderDecisions(step.decisions);
  renderStorage(step.storage, step.decisions);
  setText("input-json", JSON.stringify(step.input, null, 2));
  setText("step-json", JSON.stringify(step, null, 2));
  setText("input-type-label", step.input === null ? "No payload" : Array.isArray(step.input.records)
    ? `${step.input.records.length} input ${step.input.records.length === 1 ? "record" : "records"}`
    : "Operation controls");
  for (const button of $("step-track").querySelectorAll("button")) {
    const index = Number(button.dataset.stepIndex);
    button.classList.toggle("is-complete", index < state.stepIndex);
    if (index === state.stepIndex) button.setAttribute("aria-current", "step");
    else button.removeAttribute("aria-current");
  }
  updateControls();
  document.title = `${state.scenario.label} · Arb Intel Data Lab`;
  announce(`${state.scenario.label}. Step ${state.stepIndex + 1} of ${state.scenario.steps.length}: ${step.title}. ${step.metrics.fresh_count} fresh records; ${step.metrics.stale_count} not fresh.`);
}

function appendDetail(grid, label, value, className, asCode = false) {
  const field = element("div", className);
  const description = element("dd");
  description.append(element(asCode ? "code" : "span", "", value));
  field.append(element("dt", "", label), description);
  grid.append(field);
}

function renderBoard(quotes) {
  setText("board-count", quotes.length);
  $("board-empty").hidden = quotes.length > 0;
  $("board-table-wrap").hidden = quotes.length === 0;
  const fragment = document.createDocumentFragment();
  for (const [index, quote] of quotes.entries()) {
    const row = element("tr", "record-row");
    const recordCell = element("td", "record-identity");
    const source = element("span", "record-source");
    const marker = element("span", "source-marker");
    marker.setAttribute("aria-hidden", "true");
    source.append(marker, document.createTextNode(quote.source));
    recordCell.append(source, element("span", "record-event", quote.event), element("span", "record-market", `${humanizeToken(quote.market)} · ${quote.outcome}`));
    const valueCell = element("td", "numeric-column");
    valueCell.append(element("span", "record-value mono", quote.value));
    const ageCell = element("td", "numeric-column");
    const age = element("span", `record-age mono${quote.status === "stale" ? " is-stale" : quote.status === "clock_skew" ? " is-skew" : ""}`, ageLabel(quote.age_s));
    age.title = `Source age: ${numberFormat.format(quote.age_s)} seconds`;
    ageCell.append(age);
    const trustCell = element("td");
    const trustLabel = quote.status === "clock_skew" ? "Clock skew" : quote.status === "fresh" ? "Fresh" : "Stale";
    const badge = element("span", `trust-badge is-${quote.status}`);
    badge.append(icon(quote.status === "fresh" ? "check" : quote.status === "stale" ? "clock" : "alert"), document.createTextNode(trustLabel));
    trustCell.append(badge);
    const inspectCell = element("td");
    const inspectButton = element("button", "inspect-record");
    const detailsId = `record-details-${index}`;
    inspectButton.type = "button";
    inspectButton.setAttribute("aria-label", `Inspect ${quote.source}: ${quote.event}, ${quote.market}, ${quote.outcome}`);
    inspectButton.setAttribute("aria-controls", detailsId);
    inspectButton.setAttribute("aria-expanded", String(state.expandedKeys.has(quote.key)));
    inspectButton.append(icon("chevron-right"));
    inspectCell.append(inspectButton);
    row.append(recordCell, valueCell, ageCell, trustCell, inspectCell);

    const detailsRow = element("tr", "record-details-row");
    detailsRow.id = detailsId;
    detailsRow.hidden = !state.expandedKeys.has(quote.key);
    const detailsCell = element("td");
    detailsCell.colSpan = 5;
    const grid = element("dl", "record-details-grid");
    appendDetail(grid, "Source updated", fullTimestamp(quote.source_updated_at), "time-field");
    appendDetail(grid, "Received", fullTimestamp(quote.received_at), "time-field");
    appendDetail(grid, "Canonical identity", quote.key, "identity-field", true);
    appendDetail(grid, "State detail", quote.detail, "detail-field");
    detailsCell.append(grid);
    detailsRow.append(detailsCell);
    inspectButton.addEventListener("click", () => {
      const expanded = inspectButton.getAttribute("aria-expanded") !== "true";
      inspectButton.setAttribute("aria-expanded", String(expanded));
      detailsRow.hidden = !expanded;
      if (expanded) state.expandedKeys.add(quote.key);
      else state.expandedKeys.delete(quote.key);
    });
    fragment.append(row, detailsRow);
  }
  $("record-rows").replaceChildren(fragment);
}

function renderDecisions(decisions) {
  setText("decision-count", decisions.length);
  $("decisions-empty").hidden = decisions.length > 0;
  const fragment = document.createDocumentFragment();
  for (const [index, decision] of decisions.entries()) {
    const descriptor = decisionKinds[decision.kind];
    const item = element("li", "decision-item");
    item.dataset.kind = decision.kind;
    const symbol = element("span", "decision-symbol");
    symbol.append(icon(descriptor.icon));
    const content = element("div", "decision-content");
    const topline = element("div", "decision-topline");
    const number = element("span", "decision-number mono", padNumber(index + 1));
    number.setAttribute("aria-hidden", "true");
    topline.append(element("span", "decision-kind", descriptor.label), number);
    content.append(topline, element("p", "decision-reason", decision.reason));
    if (decision.record) content.append(element("code", "decision-record", decision.record));
    item.append(symbol, content);
    fragment.append(item);
  }
  $("decision-list").replaceChildren(fragment);
}

function renderStorage(storage, decisions) {
  for (const field of ["snapshots", "history", "latest"]) setText(`storage-${field}`, numberFormat.format(storage[field]));
  setText("backup-status", humanizeToken(storage.backup_status));
  const before = storage.backup_before_sha256;
  const after = storage.backup_after_sha256;
  const showBackup = before !== null || after !== null || storage.backup_rows !== null;
  $("backup-evidence").hidden = !showBackup;
  setText("backup-before", before === null ? "No previous verified backup" : before);
  setText("backup-after", after === null ? "No verified backup" : after);
  const canCompare = before !== null && after !== null;
  $("backup-comparison").hidden = !canCompare;
  $("backup-comparison").classList.toggle("is-changed", canCompare && before !== after);
  if (canCompare) setText("backup-comparison", before === after
    ? "Matching digests · previous verified backup preserved"
    : "Digest changed · verified replacement promoted");
  $("backup-restored").hidden = storage.backup_rows === null;
  if (storage.backup_rows !== null) setText("backup-restored", `${numberFormat.format(storage.backup_rows)} ${storage.backup_rows === 1 ? "row" : "rows"} verified by restore query`);
  $("disk-evidence").hidden = storage.free_mb === null;
  $("disk-evidence").classList.toggle("is-blocked", decisions.some((decision) => decision.kind === "blocked"));
  if (storage.free_mb !== null) setText("disk-free", `${numberFormat.format(storage.free_mb)} MB`);
}

function updateControls() {
  const ready = state.scenario !== null;
  const count = ready ? state.scenario.steps.length : 0;
  $("previous-step").disabled = !ready || state.stepIndex === 0;
  $("next-step").disabled = !ready || state.stepIndex >= count - 1;
  $("play-replay").disabled = !ready || count < 2;
  $("reset-replay").disabled = !ready;
  $("run-again").disabled = !ready;
  const label = state.playing ? "Pause replay" : "Play replay";
  setText("play-label", label);
  $("play-replay").setAttribute("aria-label", label);
  $("play-replay").setAttribute("aria-pressed", String(state.playing));
  $("play-icon").replaceChildren(icon(state.playing ? "pause" : "play"));
}

function stopPlayback() {
  if (state.timer !== null) window.clearTimeout(state.timer);
  state.timer = null;
  state.playing = false;
  updateControls();
}

function goToStep(index) {
  stopPlayback();
  if (!state.scenario) return;
  state.stepIndex = Math.max(0, Math.min(index, state.scenario.steps.length - 1));
  renderStep();
}

function scheduleNextStep() {
  const scenarioId = state.selectedId;
  const requestSerial = state.requestSerial;
  state.timer = window.setTimeout(() => {
    state.timer = null;
    if (!state.playing || !state.scenario || scenarioId !== state.selectedId || requestSerial !== state.requestSerial) return;
    if (state.stepIndex < state.scenario.steps.length - 1) {
      state.stepIndex += 1;
      renderStep();
    }
    if (state.stepIndex >= state.scenario.steps.length - 1) stopPlayback();
    else scheduleNextStep();
  }, PLAYBACK_DELAY_MS);
}

function togglePlayback() {
  if (!state.scenario || state.scenario.steps.length < 2) return;
  if (state.playing) {
    stopPlayback();
    announce("Replay paused.");
    return;
  }
  if (state.stepIndex === state.scenario.steps.length - 1) {
    state.stepIndex = 0;
    renderStep();
  }
  state.playing = true;
  updateControls();
  announce("Replay playing. Steps advance every four seconds. Pause replay is available.");
  scheduleNextStep();
}

function downloadTrace() {
  if (!state.scenario) return;
  const blob = new Blob([`${JSON.stringify(state.scenario, null, 2)}\n`], { type: "application/json;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = element("a");
  link.href = url;
  link.download = `arb-intel-${state.scenario.id.replace(/[^a-zA-Z0-9_-]/g, "-")}-${state.mode}.json`;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  announce(`Download started for the complete ${state.scenario.label} scenario trace.`);
}

function bindControls() {
  $("previous-step").addEventListener("click", () => goToStep(state.stepIndex - 1));
  $("next-step").addEventListener("click", () => goToStep(state.stepIndex + 1));
  $("reset-replay").addEventListener("click", () => goToStep(0));
  $("play-replay").addEventListener("click", togglePlayback);
  $("download-trace").addEventListener("click", downloadTrace);
  $("run-again").addEventListener("click", () => selectScenario(state.selectedId));
  $("retry-run").addEventListener("click", () => selectScenario(state.selectedId));
  $("retry-load").addEventListener("click", loadCatalog);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && state.playing) {
      stopPlayback();
      announce("Replay paused while the tab is hidden.");
    }
  });
}

initializeIcons();
renderMode();
bindControls();
loadCatalog();

import fs from "node:fs";
import path from "node:path";

const CDP_PORT = Number(process.env.CDP_PORT || 9225);
const APP_URL = process.env.APP_URL || "http://127.0.0.1:8766/";
const ROOT = path.resolve(process.cwd(), "..");
const DOCS = path.join(ROOT, "docs");
const SHOTS = path.join(DOCS, "screenshots");
fs.mkdirSync(SHOTS, { recursive: true });

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function pickTarget() {
  for (let i = 0; i < 30; i++) {
    try {
      const targets = await (await fetch(`http://127.0.0.1:${CDP_PORT}/json/list`)).json();
      const target = targets.find((t) => t.type === "page" && t.url.startsWith(APP_URL));
      if (target) return target;
    } catch (e) {}
    await sleep(250);
  }
  throw new Error("No page target found on CDP port " + CDP_PORT);
}

const target = await pickTarget();
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((resolve, reject) => {
  ws.addEventListener("open", resolve, { once: true });
  ws.addEventListener("error", reject, { once: true });
});

let nextId = 0;
const pending = new Map();
const errors = [];
const responses = [];
ws.addEventListener("message", (event) => {
  const msg = JSON.parse(event.data);
  if (msg.id && pending.has(msg.id)) {
    const { resolve, reject } = pending.get(msg.id);
    pending.delete(msg.id);
    if (msg.error) reject(new Error(msg.error.message || JSON.stringify(msg.error)));
    else resolve(msg.result);
    return;
  }
  if (msg.method === "Runtime.exceptionThrown") {
    errors.push({ type: "exception", text: msg.params?.exceptionDetails?.text || "exception", detail: msg.params?.exceptionDetails?.exception?.description || "" });
  }
  if (msg.method === "Log.entryAdded" && ["error", "warning"].includes(msg.params?.entry?.level)) {
    errors.push({ type: "log", level: msg.params.entry.level, text: msg.params.entry.text || "" });
  }
  if (msg.method === "Runtime.consoleAPICalled" && msg.params?.type === "error") {
    errors.push({ type: "console", text: (msg.params.args || []).map((a) => a.value || a.description || "").join(" ") });
  }
  if (msg.method === "Network.responseReceived" && msg.params?.response?.url?.startsWith(APP_URL)) {
    responses.push({ url: msg.params.response.url, status: msg.params.response.status });
  }
});

function send(method, params = {}) {
  return new Promise((resolve, reject) => {
    const id = ++nextId;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
}

async function evaluate(expression) {
  const result = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (result.exceptionDetails) {
    throw new Error("Evaluate failed: " + (result.exceptionDetails.exception?.description || result.exceptionDetails.text));
  }
  return result.result?.value;
}

async function waitFor(expression, timeoutMs = 8000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    if (await evaluate(`Boolean(${expression})`)) return true;
    await sleep(150);
  }
  return false;
}

async function screenshot(name) {
  const result = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
  fs.writeFileSync(path.join(SHOTS, name), Buffer.from(result.data, "base64"));
}

await send("Runtime.enable");
await send("Page.enable");
await send("Log.enable");
await send("Network.enable");
await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
await send("Page.navigate", { url: APP_URL });
await waitFor(`document.querySelector("#runtimeStatusList") && !document.querySelector("#runtimeStatusList").innerText.includes("connecting")`);
await sleep(700);

const report = {
  app_url: APP_URL,
  ok: true,
  checked_at: new Date().toISOString(),
  pages: [],
  interactions: {},
  responses,
  errors,
  problems: [],
};

let overview = await evaluate(`(() => {
  const text = document.body.innerText;
  const forbidden = ["undefined", "[object Object]"].filter((w) => text.toLowerCase().includes(w.toLowerCase()));
  return {
    title: document.title,
    nav_items: Array.from(document.querySelectorAll(".nav-item")).map((n) => n.innerText.trim()),
    metric_values: Array.from(document.querySelectorAll(".metric .value")).map((n) => n.innerText.trim()),
    status_lines: Array.from(document.querySelectorAll("#runtimeStatusList .status-line")).map((n) => n.innerText.trim()),
    forbidden_visible: forbidden,
    body_chars: text.length
  };
})()`);
await screenshot("01_overview.png");
if (overview.forbidden_visible.length) report.problems.push("Forbidden words visible on overview: " + overview.forbidden_visible.join(", "));
if (overview.nav_items.length !== 3) report.problems.push("Expected 3 nav items, got " + overview.nav_items.length);
report.pages.push({ page: "overview", ...overview });

await evaluate(`document.querySelector('[data-run-case="EXP-0001"]').click()`);
const gotExp1 = await waitFor(`document.querySelector("#loopTitle") && document.querySelector("#loopTitle").innerText.includes("EXP-0001")`);
await sleep(500);
let consoleState = await evaluate(`(() => ({
  page_active: document.querySelector(".page.active")?.dataset.page,
  loop_title: document.querySelector("#loopTitle")?.innerText,
  loop_meta: document.querySelector("#loopMeta")?.innerText,
  loop_steps: Array.from(document.querySelectorAll("#loopSteps .loop-step")).map((n) => n.innerText.replace(/\\s+/g, " ").trim()),
  summary_text: document.querySelector("#packetSummary")?.innerText.replace(/\\s+/g, " ").trim(),
  final_answer: document.querySelector("#finalAnswer")?.innerText,
  error_visible: !document.querySelector("#runError")?.classList.contains("hidden"),
  hash: location.hash
}))()`);
await screenshot("02_review.png");
report.pages.push({ page: "console", ...consoleState });
if (!gotExp1) report.problems.push("EXP-0001 preview did not appear");
if (consoleState.page_active !== "console") report.problems.push("Did not navigate to console page");
if (consoleState.summary_text?.includes("undefined")) report.problems.push("undefined leaked into packet summary");
report.interactions.exp_0001 = { got_packet: gotExp1, summary: consoleState.summary_text };

await evaluate(`document.querySelector('[data-page-target="packet"]').click()`);
await waitFor(`document.querySelector(".page.active")?.dataset.page === "packet"`);
await sleep(400);
let packetState = await evaluate(`(() => ({
  page_active: document.querySelector(".page.active")?.dataset.page,
  packet_title: document.querySelector("#packetPageTitle")?.innerText,
  kv_count: document.querySelectorAll("#packetView .kv-item").length,
  citation_rows: document.querySelectorAll("#packetView .cite-table tbody tr").length,
  packet_text: document.querySelector("#packetView")?.innerText.replace(/\\s+/g, " ").trim().slice(0, 2200),
  forbidden: ["undefined", "[object Object]"].filter((w) => (document.querySelector("#packetView")?.innerText || "").toLowerCase().includes(w.toLowerCase()))
}))()`);
await screenshot("03_packet.png");
report.pages.push({ page: "packet", ...packetState });
if (packetState.page_active !== "packet") report.problems.push("Did not navigate to packet page");
if (packetState.kv_count < 8) report.problems.push("Expected at least 8 packet kv items, got " + packetState.kv_count);
if (packetState.forbidden.length) report.problems.push("Bad strings in packet view: " + packetState.forbidden.join(", "));

// EXP-0006: missing IFRS 15, zero citations
await evaluate(`document.querySelector('[data-page-target="console"]').click()`);
await waitFor(`document.querySelector(".page.active")?.dataset.page === "console"`);
await evaluate(`(() => {
  const sel = document.querySelector("#caseSelect");
  const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set;
  setter.call(sel, "EXP-0006");
  sel.dispatchEvent(new Event("change", { bubbles: true }));
  document.querySelector("#runPreviewBtn").click();
})()`);
const gotExp6 = await waitFor(`document.querySelector("#loopTitle") && document.querySelector("#loopTitle").innerText.includes("EXP-0006")`);
await sleep(400);
let exp6 = await evaluate(`(() => ({
  loop_title: document.querySelector("#loopTitle")?.innerText,
  summary_text: document.querySelector("#packetSummary")?.innerText.replace(/\\s+/g, " ").trim(),
  raw_packet: JSON.parse(document.querySelector("#rawJson")?.textContent || "{}")
}))()`);
report.interactions.exp_0006 = {
  got_packet: gotExp6,
  suggested_status: exp6.raw_packet.suggested_status,
  missing_standards: exp6.raw_packet.missing_standards,
  citations_count: (exp6.raw_packet.citations || []).length,
  summary: exp6.summary_text,
};
if (!gotExp6) report.problems.push("EXP-0006 preview did not appear");
if (exp6.raw_packet.suggested_status !== "insufficient_basis") report.problems.push("EXP-0006 status mismatch: " + exp6.raw_packet.suggested_status);
if ((exp6.raw_packet.citations || []).length !== 0) report.problems.push("EXP-0006 should have zero citations");

await evaluate(`document.querySelector('[data-page-target="packet"]').click()`);
await waitFor(`document.querySelector(".page.active")?.dataset.page === "packet"`);
await sleep(300);
let exp6Packet = await evaluate(`(() => ({
  packet_title: document.querySelector("#packetPageTitle")?.innerText,
  citation_rows: document.querySelectorAll("#packetView .cite-table tbody tr").length,
  has_missing_note: (document.querySelector("#packetView")?.innerText || "").includes("No citations produced"),
  packet_text: (document.querySelector("#packetView")?.innerText || "").replace(/\\s+/g, " ").trim().slice(0, 1200)
}))()`);
report.interactions.exp_0006_packet = exp6Packet;

// REQ-0001: out_of_scope, zero citations
await evaluate(`document.querySelector('[data-page-target="console"]').click()`);
await waitFor(`document.querySelector(".page.active")?.dataset.page === "console"`);
await evaluate(`(() => {
  const sel = document.querySelector("#caseSelect");
  const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set;
  setter.call(sel, "REQ-0001");
  sel.dispatchEvent(new Event("change", { bubbles: true }));
  document.querySelector("#runPreviewBtn").click();
})()`);
const gotReq1 = await waitFor(`document.querySelector("#loopTitle") && document.querySelector("#loopTitle").innerText.includes("REQ-0001")`);
await sleep(300);
let req1 = await evaluate(`(() => ({
  loop_title: document.querySelector("#loopTitle")?.innerText,
  raw_packet: JSON.parse(document.querySelector("#rawJson")?.textContent || "{}")
}))()`);
report.interactions.req_0001 = {
  got_packet: gotReq1,
  suggested_status: req1.raw_packet.suggested_status,
  citations_count: (req1.raw_packet.citations || []).length,
  redline: req1.raw_packet.redline,
};
if (!gotReq1) report.problems.push("REQ-0001 preview did not appear");
if (req1.raw_packet.suggested_status !== "out_of_scope") report.problems.push("REQ-0001 status mismatch: " + req1.raw_packet.suggested_status);

// Theme toggle check
await evaluate(`document.querySelector("#themeToggle").click()`);
await sleep(200);
let theme = await evaluate(`({ theme: document.documentElement.dataset.theme, label: document.querySelector("#themeLabel")?.innerText })`);
report.interactions.theme_toggle = theme;
if (theme.theme !== "light") report.problems.push("Theme toggle did not switch to light");
await evaluate(`document.querySelector("#themeToggle").click()`);

report.errors = errors;
if (errors.length) report.problems.push("Console/page errors: " + errors.map((e) => e.text).join(" | "));
const badResponses = responses.filter((r) => r.status >= 400);
if (badResponses.length) report.problems.push("HTTP errors: " + JSON.stringify(badResponses));
report.ok = report.problems.length === 0;
fs.writeFileSync(path.join(DOCS, "verification.json"), JSON.stringify(report, null, 2));
console.log(JSON.stringify({
  ok: report.ok,
  problems: report.problems,
  overview: { title: overview.title, nav: overview.nav_items, metrics: overview.metric_values, forbidden: overview.forbidden_visible },
  exp_0001: report.interactions.exp_0001,
  exp_0006: { status: report.interactions.exp_0006.suggested_status, missing: report.interactions.exp_0006.missing_standards, citations: report.interactions.exp_0006.citations_count },
  exp_0006_packet: exp6Packet,
  req_0001: report.interactions.req_0001,
  theme: theme,
  errors,
}, null, 2));
ws.close();
process.exit(report.ok ? 0 : 1);

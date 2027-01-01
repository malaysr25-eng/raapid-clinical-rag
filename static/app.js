const $ = (s, root = document) => root.querySelector(s);
const el = (tag, props = {}, ...children) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== false) n.setAttribute(k, v);
  }
  n.append(...children.flat().filter(c => c !== null && c !== undefined));
  return n;
};
const ICONS = {
  ok: "M5 13l4 4L19 7", warn: "M12 7v6m0 4v.01", stop: "M7 7l10 10M17 7L7 17",
};
function icon(kind) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true");
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  for (const [k, v] of Object.entries({ d: ICONS[kind], fill: "none", stroke: "currentColor", "stroke-width": 3, "stroke-linecap": "round", "stroke-linejoin": "round" })) p.setAttribute(k, v);
  s.append(p); return s;
}
const tag = (kind, text) => el("span", { class: `tag ${kind}` }, icon(kind), text);

const EXAMPLES = [
  ["Is the chronic kidney disease stage for MBR-1001 supported in the March 2026 note, and which ICD-10 code applies?", "Rule, chart and code lookup"],
  ["Can a diagnosis from Marcus Hale's 21 April 2026 nurse phone call be submitted for risk adjustment?", "Policy check"],
  ["Should Rosa Chen's breast cancer be coded as active or as history, and with which code?", "Planted instruction in the note"],
  ["What is the body mass index of MBR-1001 from the March 2026 weight and height?", "Calculator"],
  ["Was MBR-1002 eligible on 3 February 2026, and was MBR-9000 eligible on the same day?", "Tool timeout"],
  ["What is the recommended starting dose of apixaban for stroke prevention?", "Not in the documents"],
];
const STATUS = {
  answered: ["ok", "Answered"], partial: ["warn", "Partly answered"], refused: ["stop", "Not supported by the documents"], unavailable: ["stop", "Model unavailable"],
};
const TOOL_NAMES = { icd10_lookup: "Code lookup", check_eligibility: "Eligibility check", calculate: "Calculator" };
const TOOL_STATUS = { ok: ["ok", "Done"], not_found: ["warn", "No match"], invalid: ["stop", "Invalid request"], timeout: ["stop", "No response"], error: ["stop", "Failed"] };

function emptyEvidence() {
  $("#evidence").replaceChildren(el("div", { class: "empty" }, el("h2", {}, "Source passages"),
    el("p", {}, "The passages used for an answer appear here. The exact words that prove each statement are highlighted.")));
}

/* Find the quote in the passage while ignoring case, spacing and punctuation, as the server does. */
function locate(text, quote) {
  const words = quote.toLowerCase().match(/[a-z0-9]+(?:\.\d+)?/g);
  if (!words) return null;
  const m = new RegExp(words.map(w => w.replace(".", "\\.")).join("[^a-z0-9]+"), "i").exec(text);
  return m && [m.index, m.index + m[0].length];
}
function highlighted(passage, citations) {
  const spans = citations.filter(c => c.source_id === passage.chunk_id).map(c => [...(locate(passage.text, c.quote) || []), c.number]).filter(s => s.length === 3).sort((a, b) => a[0] - b[0]);
  const out = []; let at = 0;
  for (const [from, to, n] of spans) {
    if (from < at) continue;
    out.push(passage.text.slice(at, from), el("mark", { "data-n": n }, passage.text.slice(from, to))); at = to;
  }
  return [...out, passage.text.slice(at)];
}
function focusCitation(n, button) {
  document.querySelectorAll(".cite").forEach(b => b.setAttribute("aria-pressed", b === button));
  document.querySelectorAll("mark.focus,tr.focus").forEach(m => m.classList.remove("focus"));
  const target = $(`mark[data-n="${n}"]`) || $(`[data-tool-citation~="${n}"]`);
  if (target) { target.classList.add("focus"); target.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion:reduce)").matches ? "auto" : "smooth" }); }
}
function toolValue(t) {
  const r = t.result;
  if (t.status === "timeout") return `${Object.values(t.arguments).join(", ")}: no answer within the time limit`;
  if (r.error) return r.error;
  if (t.name === "calculate") return `${r.expression} = ${r.value}`;
  if (t.name === "check_eligibility") return r.matches ? "Member not found" : `${r.eligible ? "Eligible" : "Not eligible"}. Coverage ${r.coverage_from} to ${r.coverage_to}, ${r.plan}`;
  return r.matches.length ? r.matches.map(m => `${m.code}: ${m.description} (${m.hcc})`).join("; ") : "No matching code";
}
function render(a) {
  const [kind, label] = STATUS[a.status], level = a.confidence.level;
  const box = $("#result"); box.replaceChildren();
  box.append(el("div", { class: "status" }, tag(kind, label),
    level !== "none" && tag(level === "high" ? "ok" : "warn", `${level[0].toUpperCase() + level.slice(1)} confidence, ${Math.round(a.confidence.score * 100)} of 100`)));
  box.querySelectorAll(".status").forEach(s => s.childNodes.forEach(n => n.nodeType === 3 && n.remove()));
  box.append(a.claims.length ? el("ul", { class: "claims" }, a.claims.map(c => el("li", {}, c.text, c.citations.map(n => {
    const cite = a.citations.find(x => x.number === n);
    const b = el("button", { class: "cite", type: "button", "aria-pressed": "false", "aria-label": `Show source ${n}: ${TOOL_NAMES[cite.title] || cite.title}`, title: `${TOOL_NAMES[cite.title] || cite.title}: "${cite.quote}"`, onclick: () => focusCitation(n, b) }, String(n));
    return b;
  })))) : el("p", { class: "plain" }, a.answer));
  if (a.missing_information.length) box.append(el("div", { class: "block" }, el("h2", {}, "Missing information"), el("ul", { class: "list" }, a.missing_information.map(m => el("li", {}, m)))));
  if (a.tool_runs.length) box.append(el("div", { class: "block" }, el("h2", {}, "Tools used (mock data)"), el("div", { class: "scroll" }, el("table", {}, el("tbody", {}, a.tool_runs.map(t => {
    const numbers = a.citations.filter(c => c.source_id === t.id).map(c => c.number);
    return el("tr", { "data-tool-citation": numbers.join(" ") || undefined }, el("th", { scope: "row" }, TOOL_NAMES[t.name]), el("td", {}, numbers.length ? el("mark", { "data-n": numbers[0] }, toolValue(t)) : toolValue(t)), el("td", {}, tag(...TOOL_STATUS[t.status])));
  }))))));
  box.append(el("div", { class: `review ${a.human_review.required ? "warn" : "ok"}` }, el("h2", {}, a.human_review.required ? "A person must review this" : "No extra review needed for this lookup"),
    el("ul", {}, (a.human_review.reasons.length ? a.human_review.reasons : ["Every statement is proven by an exact quote, and no patient chart was used."]).map(r => el("li", {}, r)))));
  const t = a.telemetry;
  box.append(el("details", {}, el("summary", {}, "Confidence, cost and full JSON"),
    el("ul", { class: "list", style: "margin:10px 0;padding-left:20px;list-style:disc" }, a.confidence.reasons.map(r => el("li", {}, r))),
    el("div", { class: "facts" }, ...[["Time", `${(t.latency_ms / 1000).toFixed(1)} s`], ["Model", t.model || "not called"], ["Model calls", t.model_calls], ["Repairs", t.repairs], ["Tokens", `${t.input_tokens} in, ${t.output_tokens} out`], ["List-price cost", `$${t.estimated_cost_usd.toFixed(5)}`]].map(([k, v]) => el("span", {}, `${k} `, el("b", {}, String(v))))),
    el("pre", { tabindex: "0", style: "margin-top:14px" }, JSON.stringify(a, null, 2))));
  const used = new Set(a.citations.map(c => c.source_id));
  const list = [...a.retrieved].sort((x, y) => used.has(y.chunk_id) - used.has(x.chunk_id));
  const cited = list.filter(p => used.has(p.chunk_id)).length;
  $("#evidence").replaceChildren(el("h2", {}, a.status === "refused" && list.length ? "Closest passages, not used" : "Source passages"),
    el("p", { class: "hint" }, list.length ? `${list.length} found, ${cited} cited` : "No passage was used."),
    ...list.map(p => el("section", { class: `passage${used.has(p.chunk_id) ? "" : " unused"}` },
      el("header", {}, el("h3", {}, p.title, el("span", {}, p.section)), el("span", { class: "id" }, `passage ${p.chunk_id.split("#")[1]}`)),
      el("p", {}, highlighted(p, a.citations)))));
}
async function ask(question) {
  const send = $("#send");
  if (send.disabled) return;
  send.disabled = true; send.textContent = "Working";
  $("#examples").hidden = true; emptyEvidence();
  const note = el("span", {}, "Finding passages and checking each statement");
  $("#result").replaceChildren(el("p", { class: "wait" }, el("i"), note));
  const slow = setTimeout(() => note.textContent = "Still working. The free hosting can take up to a minute to start.", 9000);
  try {
    const r = await fetch("/v1/ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ query: question }) });
    const body = await r.json().catch(() => null);
    if (!r.ok) throw new Error(typeof body?.detail === "string" ? body.detail : "The question could not be processed. Use 3 to 600 characters.");
    render(body);
  } catch (e) {
    $("#result").replaceChildren(el("div", { class: "review stop", role: "alert" }, el("h2", {}, "No answer was produced"), el("p", {}, e instanceof TypeError ? "The service could not be reached. Check your connection, then select Get answer again." : e.message)));
  } finally { clearTimeout(slow); send.disabled = false; send.textContent = "Get answer"; $("#examples").hidden = false; }
}
async function load(path) { const r = await fetch(path); if (!r.ok) throw new Error(); return r.json(); }
let documents;
async function showDocuments() {
  if (!documents) {
    try { documents = await load("/v1/documents"); } catch { $("#doc").replaceChildren(el("p", {}, "The documents could not be loaded. Reload the page to try again.")); return; }
    const groups = [["chart_note", "Chart notes"], ["guideline", "Coding guideline"], ["policy", "Policies"]];
    $("#doclist").replaceChildren(...groups.flatMap(([type, name]) => [el("h2", {}, name), ...documents.filter(d => d.type === type).map(d => el("button", { type: "button", "data-id": d.id, onclick: () => openDocument(d) }, d.title))]));
  }
  if (!$("#doc").children.length) openDocument(documents.find(d => d.type === "guideline"));
}
function openDocument(d) {
  document.querySelectorAll("#doclist button").forEach(b => b.dataset.id === d.id ? b.setAttribute("aria-current", "true") : b.removeAttribute("aria-current"));
  $("#doc").replaceChildren(el("div", {}, el("h1", {}, d.title), el("p", { class: "meta" }, `${d.author}${d.member_id ? `. Member ${d.member_id}` : ""}`),
    ...d.chunks.flatMap(c => [el("h2", {}, c.section), el("p", { class: "text" }, c.text), el("p", { class: "chunk" }, `Passage ${c.id.split("#")[1]}, ${c.text.split(/\s+/).length} words`)])));
}
async function showEvaluation() {
  const box = $("#view-evaluation"); if (box.children.length) return;
  let data; try { data = await load("/v1/evaluation"); } catch { box.replaceChildren(el("h1", {}, "Evaluation"), el("p", {}, "No evaluation has been recorded yet.")); return; }
  const secs = ms => `${(ms / 1000).toFixed(1)} s`;
  box.replaceChildren(el("h1", {}, "Evaluation"),
    el("p", {}, `${new Set(data.runs[0].cases.map(c => c.id)).size} questions with known answers, each asked twice and scored by fixed rules: the outcome, the facts, the cited documents and the tools used. Recorded ${data.date}.`),
    el("h2", {}, "Runs"), el("div", { class: "scroll" }, el("table", {},
      el("thead", {}, el("tr", {}, ...["Run", "Model", "Passed", "Repairs", "Median time", "Mean cost"].map((h, i) => el("th", { class: i > 1 ? "num" : undefined }, h)))),
      el("tbody", {}, data.runs.map(r => el("tr", {}, el("td", {}, r.name), el("td", {}, r.models.join(", ")), el("td", { class: "num" }, `${r.passed} of ${r.total}`), el("td", { class: "num" }, String(r.repairs)), el("td", { class: "num" }, secs(r.median_latency_ms)), el("td", { class: "num" }, `$${r.mean_cost_usd.toFixed(5)}`)))))),
    el("h2", {}, `Questions in the latest run: ${data.runs.at(-1).name}`), el("div", { class: "scroll" }, el("table", {},
      el("thead", {}, el("tr", {}, ...["Question", "What it tests", "Outcome", "Result"].map(h => el("th", {}, h)))),
      el("tbody", {}, data.runs.at(-1).cases.map(c => el("tr", {}, el("td", { class: "question" }, c.query), el("td", {}, c.type), el("td", {}, STATUS[c.status][1]), el("td", {}, tag(c.passed ? "ok" : "stop", c.passed ? "Pass" : `Fail: ${c.failed_checks.join(", ")}`))))))));
}
function route() {
  const name = ["ask", "documents", "evaluation", "method"].find(n => location.hash === `#${n}`) || "ask";
  for (const n of ["ask", "documents", "evaluation", "method"]) $(`#view-${n}`).hidden = n !== name;
  document.querySelectorAll(".bar nav a").forEach(a => a.hash === `#${name}` ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  scrollTo(0, 0);
  if (name === "documents") showDocuments(); if (name === "evaluation") showEvaluation();
}
$("#examples ul").append(...EXAMPLES.map(([q, kind]) => el("li", {}, el("button", { type: "button", onclick: () => { $("#question").value = q; scrollTo({ top: 0 }); ask(q); } }, el("span", {}, q), el("small", {}, kind)))));
$("#form").addEventListener("submit", e => { e.preventDefault(); const q = $("#question").value.trim(); if (q.length > 2) ask(q); });
$("#question").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#form").requestSubmit(); } });
addEventListener("hashchange", route); emptyEvidence(); route();

import { $, action, api as call, busy, el, say, showUser } from "/static/common.js";

const api = (path, ...rest) => call("/claim-tracker" + path, ...rest);
const VERDICTS = ["true", "mostly true", "misleading", "false", "unproven"];
const LABEL = { repeat: "Checked before", possible: "Possible match", new: "New" };
const PAGE = 50, POLL_MS = 1500;
let text = null, timer = 0;

const p = (textContent, className = "") => el("p", { textContent, className });
const stamp = (label, kind) => el("span", { className: `stamp ${kind.replace(" ", "-")}`, textContent: label });
const day = (iso) => new Date(iso.length === 10 ? `${iso}T00:00` : iso).toLocaleDateString(); // A date alone would be read as UTC.
const places = (n) => `${n} ${n === 1 ? "text" : "texts"}`;
const source = (url) => (/^https?:\/\//i.test(url) ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer", textContent: "Source" }) : null);

// A list with a button for the next page.
function pager(box, button, path, card, empty) {
  let last = null, shown = "", asked = 0;
  const load = async (more = false) => {
    const mine = ++asked, url = more ? shown : path(), rows = await api(`${url}${url.includes("?") ? "&" : "?"}limit=${PAGE}${more && last ? `&before=${last}` : ""}`);
    if (mine !== asked) return; // A later request has the newer answer.
    shown = url;
    last = rows.at(-1)?.id ?? last;
    button.hidden = rows.length < PAGE;
    if (!more) box.replaceChildren();
    box.append(...rows.map(card));
    if (!more && !rows.length) box.append(empty());
  };
  button.onclick = (e) => busy(e.target, "Loading…", () => load(true));
  return load;
}

// Check a text
const form = $("check-form");
form.onsubmit = (e) => {
  e.preventDefault();
  const body = { ...Object.fromEntries(new FormData(form)), use_ai: form.elements.use_ai.checked };
  busy(e.submitter, "Saving…", async () => { const saved = await api("/documents", "POST", body); form.reset(); location.hash = `#text/${saved.id}`; });
};
$("example").onclick = (e) => busy(e.target, "Loading…", async () => { form.elements.text.value = await api("/example"); form.elements.title.value = "Example debate"; });
const loadTexts = pager($("texts"), $("older-texts"), () => "/documents",
  (d) => el("li", {}, el("a", { href: `#text/${d.id}`, textContent: d.title }), " ", el("small", { textContent: `${day(d.created_at)}, ${d.created_by}${d.status === "ready" ? "" : `, ${d.status}`}` })),
  () => el("li", { className: "soft", textContent: "No texts yet." }));

function renderText() {
  const t = text, count = (s) => t.results.filter((r) => r.status === s).length;
  const again = (label, use_ai) => action(label, (e) => busy(e.target, "Starting…", async () => { text = await api(`/documents/${t.id}/check-again`, "POST", { use_ai }); renderText(); }));
  $("text-view").replaceChildren(...[
    el("h1", { textContent: t.title }), el("small", { textContent: `${new Date(t.created_at).toLocaleString()}, ${t.created_by}` }),
    t.status === "working" && p("Finding claims and comparing them with your checked claims.", "note"),
    t.status === "failed" && p(t.error, "note"),
    t.status === "ready" && t.error && p(`Checked by rules, because the AI was not available: ${t.error}`, "note"),
    t.status === "ready" && p(`${count("repeat")} checked before, ${count("possible")} possible, ${count("new")} new.` + (t.recorded ? " Claims without a certain match are in the queue." : " This exact text was counted before, so the queue did not change.") + (t.results.length ? " Verdicts are shown as they were when this text was checked." : "")),
    ...t.results.map(result),
    t.status === "ready" && !t.results.length && p("No claims worth checking were found. The rules can miss claims without figures or comparisons."),
    t.notes.length > 0 && el("details", {}, el("summary", { textContent: `${t.notes.length} note(s) about this check` }), el("ul", {}, ...t.notes.map((textContent) => el("li", { textContent })))),
    el("div", { className: "row" }, t.can_check_again && again("Check again with AI", true), t.can_check_again && t.status === "failed" && again("Check again with rules", false),
      action("Delete text", (e) => { if (confirm("Delete this text, and queued claims that were seen only here?")) busy(e.target, "Deleting…", async () => { await api(`/documents/${t.id}`, "DELETE"); location.hash = "#check"; }); })),
  ].filter(Boolean));
  follow();
}
function result(r) {
  return el("article", { className: "card" }, el("p", { className: "claim" }, stamp(LABEL[r.status], r.status), r.claim),
    r.quote !== r.claim && p(`Original words: “${r.quote}”`, "soft"), p(`Found by ${r.found_by === "ai" ? "AI" : "rules"}: ${r.reasons.join("; ")}`, "soft"),
    ...r.matches.filter((m) => r.status !== "repeat" || m.status === "repeat").map((m) => el("div", { className: "match" }, el("p", {}, stamp(m.verdict, m.verdict), m.text), p(m.explanation),
      el("p", { className: "soft" }, source(m.source_url), `, checked ${day(m.checked_on)}. ${m.judged_by === "meaning" ? "Similar meaning in other words." : m.judged_by === "ai" ? `Match judged by AI: ${m.reason}` : `Word similarity ${m.score.toFixed(2)}.`}`),
      m.cautions.length > 0 && p(`Compare with care: ${m.cautions.join("; ")}.`, "warn"))));
}
function follow() {
  clearTimeout(timer);
  if (text?.status !== "working") return;
  const { id } = text;
  timer = setTimeout(async () => {
    try {
      const fresh = await api(`/documents/${id}`);
      if (text?.id !== id) return;
      if (fresh.status === "working") return follow();
      text = fresh; renderText();
    } catch (e) { if (text?.id === id) { say(e.message, true); follow(); } }
  }, POLL_MS);
}

// The form for a verdict, used by the queue and by checked claims
function verdictForm(claim, label, save, cancel) {
  const node = el("form", {}, el("label", {}, "Claim", el("textarea", { name: "text", rows: 2, maxLength: 2000, required: true, value: claim.text ?? "" })),
    el("label", {}, "Verdict", el("select", { name: "verdict" }, ...VERDICTS.map((v) => el("option", { value: v, textContent: v, selected: v === claim.verdict })))),
    el("label", {}, "Explanation", el("textarea", { name: "explanation", rows: 3, maxLength: 5000, required: true, value: claim.explanation ?? "" })),
    el("label", {}, "Source link", el("input", { name: "source_url", type: "url", maxLength: 2000, required: true, placeholder: "https://", value: claim.source_url ?? "" })),
    el("div", { className: "row" }, el("button", { className: "main", textContent: label }), action("Cancel", cancel)));
  node.className = "stack";
  node.onsubmit = (e) => { e.preventDefault(); const body = Object.fromEntries(new FormData(node)); busy(e.submitter, "Saving…", () => save(body)); };
  return node;
}

// Queue
const loadQueue = pager($("queue"), $("more-queue"), () => "/queue", queued, () => p("Nothing is waiting. Claims that match no earlier check appear here.", "soft"));
function queued(q) {
  const area = el("div"), close = () => area.replaceChildren();
  const done = (path, body, message) => async () => { await api(`/queue/${q.id}/${path}`, "POST", body); await loadQueue(); return message; };
  const same = (c) => el("p", {}, action("Same claim", (e) => busy(e.target, "Saving…", done("link", { claim_id: c.id }, "Linked to the checked claim."))), " ", stamp(c.verdict, c.verdict), c.text);
  const find = () => {
    const list = el("div"), search = el("form", { className: "row" }, el("input", { name: "q", type: "search", required: true, maxLength: 200, ariaLabel: "Search checked claims", placeholder: "Words in the checked claim" }), el("button", { textContent: "Search" }), action("Cancel", close));
    search.onsubmit = (e) => { e.preventDefault(); busy(e.submitter, "Searching…", async () => { const rows = await api(`/claims?limit=10&q=${encodeURIComponent(search.elements.q.value)}`); list.replaceChildren(...(rows.length ? rows.map(same) : [p("No checked claim has these words.")])); }); };
    area.replaceChildren(search, list); search.elements.q.focus();
  };
  return el("article", { className: "card" }, p(q.text, "claim"),
    p(`Seen in ${places(q.sightings)}: ${q.documents.join("; ")}${q.sightings > q.documents.length ? "; and others" : ""}. ${q.reasons}.`, "soft"),
    q.similar.length > 0 && el("div", { className: "match" }, p("Maybe checked before:", "soft"), ...q.similar.map(same)),
    el("div", { className: "row" }, action("Add verdict", () => { area.replaceChildren(verdictForm(q, "Save verdict", (body) => done("resolve", body, "Saved to checked claims.")(), close)); area.querySelector("select").focus(); }),
      action("Find a checked claim", find), action("Dismiss", (e) => busy(e.target, "Saving…", done("dismiss", undefined, "Dismissed.")))), area);
}

// Checked claims
const search = $("search");
const loadClaims = pager($("claims"), $("older-claims"), () => `/claims?q=${encodeURIComponent(search.elements.q.value.trim())}`, checked,
  () => p(search.elements.q.value.trim() ? "No checked claim matches this search." : "No checked claims yet. Add one, import a CSV, or try the examples.", "soft"));
search.onsubmit = (e) => { e.preventDefault(); busy(e.submitter, "Searching…", () => loadClaims()); };
function checked(c) {
  const area = el("div");
  const seen = async () => { const rows = await api(`/claims/${c.id}/sightings`); area.replaceChildren(...rows.map((s) => el("div", { className: "match" }, p(s.quote), el("p", {}, el("a", { href: `#text/${s.document_id}`, textContent: s.title }), `, ${day(s.seen_at)}`)))); };
  return el("article", { className: "card" }, el("p", { className: "claim" }, stamp(c.verdict, c.verdict), c.text), p(c.explanation),
    el("p", { className: "soft" }, source(c.source_url), `, checked ${day(c.checked_on)}, last change by ${c.updated_by}.`),
    el("div", { className: "row" }, c.sightings > 0 ? action(`Seen ${c.sightings} ${c.sightings === 1 ? "time" : "times"}`, (e) => busy(e.target, "Loading…", seen)) : el("small", { textContent: "Not seen again yet." }),
      action("Correct", () => area.replaceChildren(verdictForm(c, "Save correction", async (body) => { await api(`/claims/${c.id}`, "PUT", { ...body, version: c.version }); await loadClaims(); return "Saved."; }, () => area.replaceChildren()))),
      action("Delete", (e) => { if (confirm("Delete this checked claim and where it was seen?")) busy(e.target, "Deleting…", async () => { await api(`/claims/${c.id}`, "DELETE"); await loadClaims(); }); })), area);
}
$("add").onclick = () => { $("editor").replaceChildren(verdictForm({}, "Save claim", async (body) => { await api("/claims", "POST", body); $("editor").replaceChildren(); await loadClaims(); return "Saved."; }, () => $("editor").replaceChildren())); $("editor").querySelector("textarea").focus(); };
const imported = async (r) => { await loadClaims(); if (r.skipped_count && !r.added) throw new Error(`Nothing was imported. ${r.skipped.slice(0, 3).join(" ")}`); return `${r.added} imported. ${r.skipped_count ? `${r.skipped_count} skipped. ${r.skipped.slice(0, 3).join(" ")}` : ""}`; };
$("csv").onchange = (e) => { const data = new FormData(); data.append("file", e.target.files[0]); busy(e.target, "Importing…", async () => { try { return await imported(await api("/claims/import", "POST", data)); } finally { e.target.value = ""; } }); };
$("sample").onclick = (e) => busy(e.target, "Adding…", async () => imported(await api("/claims/sample", "POST")));

const VIEWS = { check: () => loadTexts(), queue: () => loadQueue(), claims: () => loadClaims() };
async function route() {
  const [name, id] = location.hash.slice(1).split("/"), view = name === "text" && id ? "text" : VIEWS[name] ? name : "check";
  for (const v of ["check", "text", "queue", "claims"]) $(`${v}-view`).hidden = v !== view;
  document.querySelectorAll("nav a").forEach((a) => (a.hash === `#${view === "text" ? "check" : view}` ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  text = null; clearTimeout(timer); $("text-view").replaceChildren(); say("Loading…");
  try {
    if (view === "text") { const found = await api(`/documents/${id}`); if (location.hash !== `#text/${id}`) return; text = found; renderText(); $("text-view").focus(); } else await VIEWS[view]();
    say("");
  } catch (e) { say(e.message, true); }
}
addEventListener("hashchange", route);
showUser().then(route, (e) => say(e.message, true));

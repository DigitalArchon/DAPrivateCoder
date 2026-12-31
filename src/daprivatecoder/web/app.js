"use strict";
// DA Private Coder's window, a dashboard: Start and what runs now, the private, TEE and standard profiles' settings
// side by side (provider, models, the hosts that run them, effort, context, web search), the editor's folders, what it
// cost, the enclaves' attestations and what is set up, all in sight at once in a window large enough (style.css). What
// a setting means is behind its ⓘ; what isn't private is always said in the open. Every change goes through the local
// server (server.py), which writes the same files the commands do.

// in the app window (app.py adds desktop=1), not a web browser; kept for a reload, as the token is
const DESKTOP = (() => {
  const fromUrl = new URLSearchParams(location.search).get("desktop") === "1";
  try {
    if (fromUrl) sessionStorage.setItem("dpc-desktop", "1");
    return fromUrl || sessionStorage.getItem("dpc-desktop") === "1";
  } catch { return fromUrl; }
})();

// The window's token: in the app window's address (#t=, given it in-process: no command line shows it) and
// in the one --no-open prints; in a browser, exchanged once for the one-time code its address carries (#c=:
// what a browser is opened with is on its command line, for every user of this computer to read; app.py
// browser_opener). Kept for this tab, and the address cleared of both, as DA Vibe Manager's window does.
const LAUNCH = /(?:^#|&)c=([\w-]+)/.exec(location.hash)?.[1] || null;
let TOKEN = (() => {
  const fromUrl = new URLSearchParams(location.hash.slice(1)).get("t") || new URLSearchParams(location.search).get("t");
  try {
    if (fromUrl) sessionStorage.setItem("dpc-token", fromUrl);
    const t = fromUrl || sessionStorage.getItem("dpc-token") || "";
    history.replaceState(null, "", "/");
    return t;
  } catch { return fromUrl || ""; }
})();

async function launchToken(code) {
  const res = await fetch("/api/launch", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code }) });
  let data = {};
  try { data = await res.json(); } catch { /* empty */ }
  if (!res.ok || !data.token) throw new Error(data.error || data.detail || `${res.status} ${res.statusText}`);
  try { sessionStorage.setItem("dpc-token", data.token); } catch { /* kept for this page only */ }
  return data.token;
}
const $ = (sel) => document.querySelector(sel);
// kept across renders, as the folder typed is: the kind whose settings a narrow window shows, each profile's models and
// the hosts listed for a model, the key whose Replace field is open, a route being chosen (and, per model,
// whether its hosts below FP8 are left out), what is typed and not yet saved (drafts: a key, an address),
// the actions under way (busy: not sent twice), what is being checked
const S = { state: null, folder: "", tab: "", models: {}, modelsError: {}, hosts: {}, routeHost: {}, routeFp8: {},
  customUrl: "", setupOwn: "", replacing: "", checking: "", stopping: false, drafts: {}, busy: {}, asked: 0, shown: 0,
  setupFirst: null, modelsAsked: 0, modelsLoading: {}, clearAsked: "",
  proxyDoing: "", proxyCancelled: false };
// what the editor's switch runs when it runs each folder as chosen (editor.PER_FOLDER)
const PER_FOLDER = ":folders";

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value") el.value = v;
    else if (v === true) el.setAttribute(k, "");
    else el.setAttribute(k, v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

// How long the window waits for its server's answer, by what it asks (ms; 0: as long as it takes). The server's own
// limits are shorter (a change waits 15 s at most for the one before it, a folder is given 10 s, the keyring 2 s):
// this is for a server that doesn't answer at all, whose Open buttons stayed disabled for good until Nov 2026. A check
// has a limit of its own there (3.5 minutes) and a Stop; the folder chooser waits on the user.
const ANSWER_MS = 60000;
function answerMs(path, method = "POST") {
  if (path.startsWith("/api/choose-folder")) return 0;
  if (path.startsWith("/api/check")) return 240000;
  // a download, or the user's part in their browser (tinfoil_helper.py), each with a Cancel; the look at it is quick
  if (path.startsWith("/api/tinfoil-proxy") && method === "POST") return 340000;
  if (path.startsWith("/api/models") || path.startsWith("/api/hosts")) return 90000;
  return ANSWER_MS;
}

async function api(method, path, body) {
  const ms = answerMs(path, method);
  const ctl = ms ? new AbortController() : null;
  const timer = ctl ? setTimeout(() => ctl.abort(), ms) : null;
  const late = () => new Error(`DA Private Coder didn't answer in ${ms / 1000} seconds. Try again.`);
  try {
    let res;
    try {
      res = await fetch(path, {
        method, headers: { "X-Token": TOKEN, "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body), ...(ctl ? { signal: ctl.signal } : {}),
      });
    } catch (e) {
      throw ctl && ctl.signal.aborted ? late() : e;
    }
    let data = {};
    try { data = await res.json(); } catch { if (ctl && ctl.signal.aborted) throw late(); }
    if (!res.ok) throw new Error(data.error || `${res.status} ${res.statusText}`);
    return data;
  } finally {
    if (timer) clearTimeout(timer);
  }
}

function toast(text, kind = "info", ms = 6000) {
  const el = h("div", { class: `toast ${kind}` }, text);
  $("#toasts").append(el);
  setTimeout(() => el.remove(), ms);
}

async function guarded(fn) {
  try { return await fn(); } catch (e) { toast(e.message, "error", 9000); }
}

// an action that returns the new state, and what to say when it's done (true when it was). If it
// fails, the page is drawn again from the state as it was, so a choice that wasn't saved (a model,
// a search) doesn't look as if it was.
async function act(method, path, body, said) {
  return guarded(async () => {
    let st;
    const n = ++S.asked;
    try { st = await api(method, path, body); } catch (e) { render(); throw e; }
    if (st && st.version) take(n, st);
    if (said) toast(typeof said === "function" ? said(st) : said, "ok", 3000);
    return true;
  });
}

// a state the server sent, unless one asked for after it is already shown: the 20 s look's answer,
// slow behind the keyring, mustn't undo a choice made meanwhile (Start's kind of session, say)
function take(n, st) {
  if (n < S.shown) return;
  S.shown = n;
  S.state = st;
  render();
}

// an action that can't be under way twice (a double click would open two terminals)
async function once(name, fn) {
  if (S.busy[name]) return;
  S.busy[name] = true;
  render();
  try { return await fn(); } finally { delete S.busy[name]; render(); }
}

function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme || "dark");
}

// ------------------------------------------------------------------ panels, and what stands behind an ⓘ

// a panel of the dashboard: its heading, and a body that scrolls on its own when the window has no room for all of it
// (kept where it was as the page is drawn again: scrollsAt)
function panel(name, heading, ...children) {
  const id = name.split(" ")[0];
  return h("section", { class: `section ${name}`, id }, h("h3", {}, heading),
    h("div", { class: "panel-body", "data-scroll": id }, ...children));
}

// what a setting or a panel means, in full, behind an ⓘ beside it: the dashboard shows what is set, and this says what it
// does. Never the only place that says something isn't private. Each of `said` is a paragraph (`code` in backticks)
function about(title, ...said) {
  return h("button", { class: "about", "aria-label": `About: ${title}`, "data-about": title,
    onclick: (e) => openAbout(e.currentTarget, title, said) }, "i");
}
const inWords = (text) => text.split("`").map((part, i) => (i % 2 ? h("code", {}, part) : part));
function openAbout(at, title, said) {
  const box = $("#about");
  if (!box.classList.contains("hidden") && box.dataset.about === title) return closeAbout();
  box.dataset.about = title;
  box.replaceChildren(h("b", {}, title), ...said.filter(Boolean).map((text) => h("p", {}, ...inWords(text))));
  box.classList.remove("hidden");
  // under its ⓘ, or above it where there is no room, and never off the window's edge
  const by = at.getBoundingClientRect(), edge = 8;
  const under = by.bottom + 6 + box.offsetHeight <= innerHeight - edge;
  box.style.left = `${Math.max(edge, Math.min(by.left, innerWidth - box.offsetWidth - edge))}px`;
  box.style.top = `${Math.max(edge, under ? by.bottom + 6 : by.top - box.offsetHeight - 6)}px`;
  box.scrollTop = 0;
  box.focus({ preventScroll: true });
}
function closeAbout() {
  $("#about").classList.add("hidden");
}

// a total in cents; one request's cost to a hundredth of a cent (most cost less than one)
const money = (n, exact = false) => (n === null || n === undefined) ? "" : `$${exact && n < 1 ? n.toFixed(4) : n.toFixed(2)}`;
// to the cent, a half cent up (1.575 is $1.58, as the README and the check command say)
const price = (n) => (Math.round(n * 100) / 100).toFixed(2);
// none: a request without usage (refused, failed), which is no tokens to show rather than 0
const tokens = (n) => (n === null || n === undefined) ? ""
  : n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${Math.round(n / 1e3)}k` : String(n);

// ------------------------------------------------------------------ the three kinds of session

// how each kind's requests travel, and what the window says of it (config.py's kinds; a profile of each name)
const SESSIONS = ["private", "tee", "standard"];
const KINDS = {
  private: { label: "Private", chip: ["private", "end-to-end encrypted"], models: "private models" },
  tee: { label: "TEE", chip: ["tee", "TEE: not end-to-end encrypted"], models: "TEE models (not end-to-end encrypted)" },
  standard: { label: "Standard", chip: ["warn", "not private"], models: "standard models (not private)" },
};
// where a profile's models are (providers.py's PROVIDERS, in its order: tests/test_providers.py holds the two to one
// list): its name in the Provider list (label) and in a sentence, the kinds of session it serves, whether it lists
// what its models cost, and for a provider of your own (own), what its address is
const PROVIDERS = {
  nanogpt: { label: "NanoGPT", name: "NanoGPT", kinds: ["private", "tee", "standard"], prices: true },
  chutes: { label: "Chutes", name: "Chutes", kinds: ["tee", "standard"], prices: true },
  tinfoil: { label: "Tinfoil", name: "Tinfoil", kinds: ["private"], prices: true },
  "tinfoil-plan": { label: "Tinfoil subscription (Pro or Ultra)", name: "Tinfoil (your plan)", kinds: ["private"], signsIn: true },
  openrouter: { label: "OpenRouter", name: "OpenRouter", kinds: ["standard"], prices: true },
  anthropic: { label: "Anthropic", name: "Anthropic", kinds: ["standard"] },
  custom: { label: "Another provider (OpenAI-compatible)", name: "your provider", kinds: ["standard"], own: true,
    placeholder: "https://api.example.com/v1", address: "The provider's OpenAI-compatible API address." },
  "custom-anthropic": { label: "Another provider (Anthropic-compatible)", name: "your provider", kinds: ["standard"],
    own: true, placeholder: "https://api.example.com/anthropic",
    address: "The provider's Anthropic-compatible API address, as you would give Claude Code as ANTHROPIC_BASE_URL: "
      + "Claude Code's requests go to it as they are." },
};
// whose a request was, in a sentence ("your provider" for one of your own)
const providerSaid = (id) => (PROVIDERS[id] ? PROVIDERS[id].name : id || "NanoGPT");
// whose key a key field asks for, after "Paste your" ("Paste your provider's API key" for one of your own)
const keyName = (id) => (PROVIDERS[id] && PROVIDERS[id].own ? "provider's" : providerSaid(id));

// the service a session of `kind` is sealed or attested by, by its address (manager.py's services: "tinfoil",
// "chutes", or "" for NanoGPT's own), whichever provider names it
const serviceOf = (st, kind) => ((st && st.services) || {})[kind] || "";
// what a kind of session is, on the service its address is: Tinfoil's private sessions are end-to-end encrypted
// straight to Tinfoil, post-quantum (its V3 attestation's ML-KEM-768 with X25519 key); Chutes' TEE sessions end-to-end
// encrypted to a Chutes instance, with partial privacy
const SEALED_KINDS = {
  "private:tinfoil": { chip: ["private", "end-to-end encrypted (Tinfoil)"],
    models: "Tinfoil's models (end-to-end encrypted)" },
  "tee:chutes": { chip: ["tee", "end-to-end encrypted (Chutes, partial)"],
    models: "Chutes' -TEE models (end-to-end encrypted, partial privacy)" },
};
const kindOn = (st, kind) => ({ ...KINDS[kind], ...(SEALED_KINDS[`${kind}:${serviceOf(st, kind)}`] || {}) });
const kindModels = (kind) => kindOn(S.state, kind).models;
const chipOf = (kind) => { const k = kindOn(S.state, kind); return h("span", { class: `chip ${k.chip[0]}` }, k.chip[1]); };

// whether private sessions run on a Tinfoil plan, signed in to, with no key (providers.py signs_in)
const onPlan = (st) => Boolean(((PROVIDERS[((((st || {}).config || {}).profiles || {}).private || {}).provider]) || {}).signsIn);

// what a session on a Tinfoil plan still needs of Tinfoil's proxy (manager.py proxy_state), the first of them: "" for
// nothing (a session waits for a proxy that is starting)
function proxyNeeds(st) {
  const p = st.proxy || {};
  if (p.run === "stopping") return "stopping";
  if (!p.installed) return p.problem ? "another computer" : "install";
  if (p.pays !== "plan") return p.pays === "credits" ? "another sign-in" : "sign-in";
  return ["starting", "running"].includes(p.run) ? "" : p.run === "failed" ? "trying" : "start";
}
// each, as the top bar and Start say it
const PROXY_NEEDS = {
  "another computer": ["Tinfoil's proxy isn't available here", "Tinfoil's proxy isn't available for this computer's processor."],
  install: ["Tinfoil's proxy isn't installed", "install Tinfoil's proxy."],
  "sign-in": ["Needs you to sign in to Tinfoil", "sign in to your Tinfoil plan."],
  "another sign-in": ["Tinfoil's proxy is on API credits", "sign in to Tinfoil again and choose your plan, not API credits."],
  start: ["Tinfoil's proxy is stopped", "start Tinfoil's proxy."],
  stopping: ["Tinfoil’s proxy is stopping", "wait for Tinfoil’s proxy to stop."],
  trying: ["Tinfoil's proxy isn't running", "Tinfoil's proxy isn't running."],
};

// a provider of your own by its address, without the user name and password one may have in it
function providerName(st, profile) {
  const p = st.config && st.config.profiles[profile];
  if (!p) return "NanoGPT";
  const spec = PROVIDERS[p.provider];
  return spec && spec.own ? (p.base_url_shown || "your provider") : providerSaid(p.provider);
}

// what a session of `kind` is, in a sentence; and for one that isn't private, what it gives away
function leadOf(st, kind) {
  if (kind === "private" && onPlan(st)) return "Requests are encrypted on this computer so that only Tinfoil's verified "
    + "router enclave can read them (preliminary). Tinfoil's own proxy, which this window runs on your computer, adds your "
    + "plan's sign-in and passes them on: it can't read them. The enclave is verified with Tinfoil's V3 attestation, "
    + "checked on this computer, and requests are sealed post-quantum (ML-KEM-768 with X25519) where it offers that, as "
    + "it does now. Tinfoil sees your account, the model, timing and sizes, never the text.";
  if (kind === "private" && serviceOf(st, kind) === "tinfoil") return "Requests are encrypted on this computer so that "
    + "only Tinfoil's verified router enclave can read them, and sent straight to Tinfoil, over a connection pinned to the "
    + "enclave's verified key (preliminary). The enclave is verified with Tinfoil's V3 attestation, checked on this "
    + "computer, and requests are sealed post-quantum (ML-KEM-768 with X25519) where it offers that, as it does now. "
    + "Tinfoil sees your account, the model, timing and sizes, never the text.";
  if (kind === "tee" && serviceOf(st, kind) === "chutes") return "Chutes' -TEE models (preliminary). Each request is "
    + "encrypted on this computer to the key of one Chutes instance whose Intel TDX attestation, for our nonce, binds that "
    + "key, whose GPUs NVIDIA vouches for, and whose VM image is one Chutes publishes. Replies stream, each piece held to "
    + "its number.";
  if (kind === "private") return "Requests are encrypted on this computer so that only a verified enclave can read them. "
    + "NanoGPT passes them on but can't read them. They are sealed with X25519, not post-quantum: NanoGPT's relay offers "
    + "Tinfoil's older attestation only, which has no post-quantum key.";
  if (kind === "tee") return "NanoGPT's TEE models, which run in secure enclaves (Intel TDX with NVIDIA GPUs). "
    + "DA Private Coder verifies each enclave before sending it anything, and again every 15 minutes. For most of "
    + "them, the enclave verified is RedPill's gateway, which passes requests on to the machine that runs the model: "
    + "that machine is the gateway's word.";
  return "";
}

// a model as a kind's own lists show it: without "private/" or "TEE/" there, where every model is one
const shortModel = (m, kind) => kind === "private" ? m.replace(/^private\//, "") : kind === "tee" ? m.replace(/^TEE\//i, "") : m;
const EFFORTS = { low: "Low", medium: "Medium", high: "High", max: "Max" };
const SEARCHES = { "zero-retention": "Linkup (keeps nothing)", tinfoil: "Tinfoil and Exa (encrypted)", best: "Perplexity and Kagi", off: "off" };

// what a session of `kind` runs, in one line: its provider, its models, its effort and web search
function kindSummary(st, kind) {
  const p = st.config && st.config.profiles[kind];
  if (!p) return "";
  const m = (x) => shortModel(x || "", kind);
  const e = (x) => (EFFORTS[x] || x || "").toLowerCase();
  const checks = (p.check_effort || "low") !== p.reasoning ? `, checks ${e(p.check_effort || "low")}` : "";
  return `${providerName(st, kind)} · ${m(p.model)} · Opus: ${m(p.opus_model)} · Quick: ${m(p.fast_model)} · `
    + `effort ${e(p.reasoning)}${checks} · web search ${SEARCHES[p.web_search] || p.web_search}`;
}

// What a kind of session gives away: its name and what it means, said in the open where the kind is chosen; `more`
// behind the ⓘ with the rest
function warningSaid(st, kind) {
  if (kind === "tee" && serviceOf(st, kind) === "chutes") return { name: "Partial privacy.",
    said: "That only the model can read your text rests on software Chutes signs. Chutes sees your account, the model, "
      + "timing and sizes.",
    more: "The program that makes and holds the key (Chutes' aegis library, a closed binary) is admitted by Chutes' "
      + "signature, not measured, and the list of measured images is Chutes' own. A session that began with the highest "
      + "privacy (Private) never moves here." };
  if (kind === "tee") return { name: "Not end-to-end encrypted.",
    said: "NanoGPT can read every prompt, file and reply. The enclave only hides them from the company running the model.",
    more: "To hide them from NanoGPT too, choose Private." };
  if (kind === "standard") return { name: "Not private.",
    said: `${providerName(st, "standard")} and the company running the model can read every prompt, file and reply, `
      + "and keep them under their own policies." };
  return null;
}
function warningOf(st, kind) {
  const w = warningSaid(st, kind);
  return w && h("div", { class: "warnbox" }, h("b", {}, `${w.name} `), w.said);
}

// who can read what a session of `kind` sends, in a few words: a row of its own over the settings (leadOf and
// warningSaid say it in full)
function readers(st, kind) {
  if (kind === "private") return "Only the verified enclave";
  if (kind === "tee") return serviceOf(st, kind) === "chutes" ? "Only the model's instance, on Chutes' word"
    : "NanoGPT; not the company running the model";
  return `${providerName(st, kind)} and the company running the model`;
}

// The models of a kind's profile its provider's list doesn't have, once that list is there: a provider changed in
// Settings keeps the models of the one before where it has none of its own to give (Anthropic, a provider of your
// own), and a session on them was refused by the provider at its first request, under a window that said Ready
// (until Nov 2026)
function unlisted(st, kind) {
  const p = st.config && st.config.profiles[kind];
  const list = S.models[kind];
  if (!p || !list || !list.length || S.modelsLoading[kind] || S.modelsError[kind]) return [];
  return [...new Set([p.model, p.opus_model, p.fast_model])].filter((m) => m && !list.some((x) => x.id === m));
}

// why a session of `kind` can't start yet, or "" when it can
function notReady(st, kind) {
  if (st.ready[kind]) return "";
  // the file's error is the reason, said at the top: an API key was asked for (until Nov 2026)
  if (st.config_error) return "Can't start yet: the settings file has an error, shown at the top of the window.";
  if (!st.claude.path) return "Can't start yet: Claude Code wasn't found. See Setup.";
  if (((st.provider_keys || {})[kind] || {}).signs_in) return `Can't start yet: ${(PROXY_NEEDS[proxyNeeds(st)] || [])[1] || "look again in a moment."}`;
  if ((st.provider_keys || {})[kind]) {
    return `Can't start yet: add your ${providerName(st, kind)} API key under Settings (${KINDS[kind].label}).`;
  }
  return "Can't start yet: add your NanoGPT API key in Setup.";
}

// three buttons, one pressed: the kinds of session
function seg(current, pick) {
  return h("div", { class: "seg" }, SESSIONS.map((k) => h("button", {
    class: `seg-btn kind-${k}${k === current ? " on" : ""}`, "aria-pressed": k === current ? "true" : "false",
    onclick: () => pick(k) }, KINDS[k].label)));
}

// tabs, one selected: which kind's settings a narrow window shows (a wide one shows all three side by side), drawn unlike
// seg's buttons, which choose what new sessions start as: the two were alike, and one of them changed nothing but the view
function tabs(current, pick) {
  return h("div", { class: "tabs", role: "tablist" }, SESSIONS.map((k) => h("button", {
    class: `tab kind-${k}${k === current ? " on" : ""}`, role: "tab", "aria-selected": k === current ? "true" : "false",
    onclick: () => pick(k) }, KINDS[k].label)));
}

// ------------------------------------------------------------------ the top bar

function renderTop(st) {
  const bar = $("#status");
  let text = "Ready", cls = "ok";
  if (st.config_error) { text = "The settings file has an error"; cls = "bad"; }
  else if (!st.claude.path) { text = "Needs Claude Code"; cls = "wait"; }
  else if (!st.ready[st.start] && st.start === "private" && onPlan(st)) { text = (PROXY_NEEDS[proxyNeeds(st)] || ["Starting…"])[0]; cls = "wait"; }
  else if (!SESSIONS.some((k) => st.ready[k])) { text = "Needs an API key"; cls = "wait"; }
  // another kind ready made it "Ready · new sessions are Private" beside a Start that couldn't start (until Nov 2026)
  else if (!st.ready[st.start]) {
    text = `${KINDS[st.start].label} sessions need an API key`; cls = "wait";
  }
  else if (unlisted(st, st.start).length) {
    text = `${KINDS[st.start].label} models not listed by ${providerName(st, st.start)}`; cls = "wait";
  }
  else text = `Ready · new sessions are ${KINDS[st.start].label}`;
  bar.className = `status ${cls}`;
  $("#status-text").textContent = text;
  const notes = [st.ui_notice, st.config_error].filter(Boolean);
  $("#banner").textContent = notes.join(" ");
  $("#banner").classList.toggle("hidden", !notes.length);
}

// the top bar's own controls: the colours, the version, and what Quit does
function renderBar(st) {
  $("#version").textContent = st.version;
  $("#theme").value = st.theme || "dark";
  $("#quit-btn").title = `Stops every session using DA Private Coder at its next request. ${closingSaid(st)}`;
}
// what closing the window does: in the tray, DA Private Coder is still open and its sessions go on
const closingSaid = (st) => (st.tray ? "Closing the window keeps it running, in the tray."
  : DESKTOP ? "Closing the window quits it too." : "");
$("#theme").addEventListener("change", (e) => {
  // kept in the state the page is drawn from, too: drawn again before it was saved, the page took the colours back
  // (until Nov 2026)
  if (!S.state) return;
  S.state.theme = e.target.value; applyTheme(e.target.value);
  act("POST", "/api/theme", { theme: e.target.value }, "Saved.");
});
// a second click while sessions run on it: it stands in the top bar now, where a slip would stop them all
$("#quit-btn").addEventListener("click", (e) => {
  const button = e.currentTarget;
  const n = ((S.state && S.state.sessions) || []).length;
  if (n && !button.dataset.sure) {
    button.dataset.sure = "1"; button.textContent = `Click again: stops ${n} session${n === 1 ? "" : "s"}`;
    setTimeout(() => { delete button.dataset.sure; button.textContent = "Quit"; }, 4000);
    return;
  }
  guarded(async () => {
    await api("POST", "/api/quit", {});
    clearInterval(looking);
    document.body.replaceChildren(h("p", { class: "lead gone" }, "DA Private Coder has quit. Sessions that were using it stop "
      + "at their next request; open DA Private Coder again to continue them. Normal Claude Code isn't affected."));
  });
});

// ------------------------------------------------------------------ start

function confirmChange(heading, detail, proceed) {
  const box = h("dialog", { class: "confirm", "aria-label": heading },
    h("b", {}, heading), h("p", {}, detail),
    h("div", { class: "row" },
      h("button", { autofocus: true, onclick: () => box.close() }, "Cancel"),
      h("button", { class: "primary", onclick: () => { box.close(); proceed(); } }, "Confirm")));
  box.addEventListener("close", () => box.remove());
  document.body.append(box);
  box.showModal();
}

function startSection(st) {
  const kind = st.start;
  const why = notReady(st, kind);
  // its list of models is what says which of its models its provider doesn't have (unlisted)
  wantModels(kind);
  const opening = Object.keys(S.busy).some((k) => k.startsWith("open"));
  const open = (f) => once("open", () => act("POST", "/api/open", { folder: f, profile: kind },
    `Starting Claude Code in a terminal, on ${kindModels(kind)}.`));
  // A listed parent can change the profile of its descendants too.
  const openIn = (e, f, confirmation) => once(`open:${e.name}`, () => guarded(async () => {
    const n = ++S.asked;
    const now = await api("POST", "/api/open-editor", { name: e.name, folder: f, profile: kind, confirmation });
    const scope = now.confirm_scope;
    if (scope) return confirmChange(`Change ${scope.folder} to ${kindName(kind)}?`,
      `This changes ${kindName(scope.previous)} to ${kindName(kind)} for this folder and folders inside it without their own rule. `
      + (warningSaid(st, kind)?.said || ""), () => openIn(e, f, scope));
    take(n, now);
    toast(`Opening in ${e.name}. This folder${now.opened_with_inside ? " and folders inside it" : ""} will use ${kindModels(kind)}. Start a new conversation.`, "ok");
  }));
  const editorsHere = (st.editors || []).filter((e) => e.opens && e.state !== "other");
  const folder = h("input", { type: "text", class: "mono folder", value: S.folder, "data-key": "start.folder", "aria-label": "Project folder",
    placeholder: st.can_choose_folder ? "Project folder: type its path, or Choose…" : "Project folder: type its path",
    oninput: (e) => { S.folder = e.target.value; },
    onkeydown: (e) => { if (e.key === "Enter" && !why) open(S.folder); } });
  const recent = (st.recent || []).map((f) => h("div", { class: "item" },
    // cut at the start when it's too long (direction: rtl), the path itself kept left to right:
    // otherwise its first "/" is drawn at its end; a click puts it in the folder field
    h("span", { class: "path link", title: `${f}\nClick to choose it, then open it with a button above.`,
      onclick: () => { S.folder = f; render(); } }, h("bdi", { dir: "ltr" }, f)),
    h("button", { class: "small", title: `Open in a terminal, on ${kindModels(kind)}`, disabled: Boolean(why) || opening,
      onclick: () => open(f) }, "Terminal"),
    h("button", { class: "small ghost", title: "Remove from this list", onclick: () => act("POST", "/api/forget", { folder: f }) }, "×")));
  const installed = st.commands["claude-private"].state === "current";
  const command = kind === "private" ? "claude-private" : `daprivatecoder claude --profile ${kind}`;
  return panel(`start ${kind}`, "Start Claude Code",
    h("div", { class: "row kind" }, seg(kind, (pick) => { if (pick !== kind) act("POST", "/api/start", { session: pick }); }),
      h("span", { class: "mark-of" }, chipOf(kind), aboutKind(st, kind))),
    // what it runs, where its settings aren't in sight beside it (a narrow window): changed there
    // with the settings file in error there are no settings to go to: Change… did nothing
    st.config ? h("div", { class: "summary row narrow-only" }, h("span", { class: "small" }, kindSummary(st, kind)),
      h("button", { class: "small ghost", onclick: () => {
        // at once while its list is still to come: the page drawn again as it arrives stopped a smooth scroll where
        // it was, and the first Change… didn't reach Settings (until Nov 2026)
        const smooth = Boolean(S.models[kind]);
        S.tab = kind; render();
        const at = document.getElementById("settings");
        if (at) at.scrollIntoView({ behavior: smooth ? "smooth" : "auto", block: "start" });
      } }, "Change…")) : null,
    unlisted(st, kind).length ? h("div", { class: "warnbox" }, `Not listed by ${providerName(st, kind)}: `
      + `${unlisted(st, kind).map((m) => shortModel(m, kind)).join(", ")}. Choose its models in Settings.`) : null,
    warningOf(st, kind),
    h("div", { class: "row spaced" }, folder,
      // one chooser at a time: a double click opened two, one over the other
      st.can_choose_folder ? h("button", { onclick: () => once("choose", () => guarded(async () => {
        const { folder: picked } = await api("POST", "/api/choose-folder", { start: S.folder });
        if (picked) { S.folder = picked; render(); }
      })) }, "Choose…") : null),
    h("div", { class: "row" }, h("span", { class: "small muted" }, "Open in"),
      h("button", { class: kind, disabled: Boolean(why) || opening, title: `Claude Code in a terminal, on ${kindModels(kind)}`,
        onclick: () => open(S.folder) }, "Terminal"),
      ...editorsHere.map((e) => h("button", { class: kind, disabled: Boolean(why) || opening,
        title: `Opens the folder in ${e.name}, with Claude Code there on ${kindModels(kind)}. `
          + `Turns on folder rules in ${e.name}. Existing rules for folders inside still apply.`,
        onclick: () => openIn(e, S.folder) }, e.name))),
    why ? h("div", { class: "small bad-text" }, why) : null,
    recent.length ? h("div", { class: "recent", "data-scroll": "recent" }, recent) : null,
    installed && st.commands_on_path ? h("div", { class: "small muted spaced" }, "In a terminal: ", h("code", {}, command)) : null);
}

// what a kind of session is, in full, behind the ⓘ beside its name: how its requests travel, what that gives away, and
// what its provider's list of models and prices is
function aboutKind(st, kind) {
  const w = warningSaid(st, kind);
  return about(`${KINDS[kind].label} sessions`, leadOf(st, kind), w && `${w.name} ${w.said} ${w.more || ""}`, st.config ? listSaid(st, kind) : "");
}

// ------------------------------------------------------------------ setup

// done: true (✓), false (• still to do), or "optional" (– up to the user: an editor's switch)
function check(done, what, detail, ...actions) {
  const [cls, mark] = done === "optional" ? ["opt", "–"] : done ? ["ok", "✓"] : ["todo", "•"];
  return h("div", { class: "check" },
    h("div", { class: `mark ${cls}` }, mark),
    h("div", { class: "body" }, h("div", { class: "what" }, what),
      // what the commands say for a terminal (`claude`), as plain words here
      detail ? h("div", { class: "detail" }, typeof detail === "string" ? detail.replace(/`/g, "") : detail) : null,
      actions.some(Boolean) ? h("div", { class: "row" }, ...actions) : null));
}

// a key in the keyring: stored (Replace, Remove: a second click), or a field to paste it in. `slot` keeps
// the Replace field open across renders (S.replacing)
// `profile`: the tab a provider's box is on, whose address the key is for (a provider of your own's: each kind of
// session may have its own server); the standard one's when not said
// What a provider's API key is used for, as the settings are now, in words ("" for nothing): the kinds of session that run
// there, and those whose web search is made with it. One key may be both: Tinfoil's, for its models and its search
function keyUse(st, provider) {
  const profiles = (st && st.config && st.config.profiles) || {};
  const kinds = SESSIONS.filter((k) => profiles[k]);
  const labels = (of) => kinds.filter((k) => of(profiles[k])).map((k) => KINDS[k].label);
  const sessions = labels((p) => p.provider === provider);
  const searches = labels((p) => p.web_search !== "off" && searchAccount(p.web_search) === provider);
  const run = sessions.length ? `${joined(sessions)} sessions` : "";
  if (!searches.length) return run;
  if (run && joined(sessions) === joined(searches)) return `${run} and their web search`;
  return `${run ? `${run}, and ` : ""}web search${searches.length === kinds.length ? "" : ` in ${joined(searches)} sessions`}`;
}
const joined = (names) => (names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}` : names[0] || "");

// Setup's row for a key: what it is for and its end, or `missing`, with its controls (keyControls)
function keyRow(ok, name, state, keys, missing, ...more) {
  const use = keyUse(S.state, state.provider);
  const row = check(ok, name, keys.stored ? `${use ? `For ${use}.` : "Nothing in Settings uses it now."} Ending ${state.ending}`
    : state.error || missing, ...keys.controls, ...more);
  row.querySelector(".body").append(...keys.extra);
  return row;
}

function keyControls(slot, state, provider, label, said, profile) {
  const draft = `key:${slot}`;
  const saveKey = () => act("POST", "/api/key", { key: keyInput.value, provider, profile }, said)
    .then((done) => { if (done) { delete S.drafts[draft]; if (S.replacing === slot) S.replacing = ""; listsAgain(); render(); } });
  const keyInput = h("input", { type: "password", placeholder: `Paste your ${label} API key`, autocomplete: "off", "data-key": draft,
    value: S.drafts[draft] || "", oninput: (e) => { S.drafts[draft] = e.target.value; },
    onkeydown: (e) => { if (e.key === "Enter") saveKey(); } });
  const saveButton = h("button", { class: "primary small", onclick: saveKey }, "Save");
  if (!state.stored) return { stored: false, controls: [keyInput, saveButton], extra: [] };
  const replacing = h("div", { class: `row${S.replacing === slot ? "" : " hidden"}` }, keyInput, saveButton);
  // removing takes a second click: a slip would stop every session until the key is pasted again. What it stops is said
  // before that one: Tinfoil's key may be its sessions' and their search's, and was removed from the row of either
  const use = keyUse(S.state, provider);
  const stops = h("div", { class: "small warn-text hidden" }, `This key is used for ${use}: without it, that stops working.`);
  const remove = h("button", { class: "small ghost", onclick: () => {
    if (remove.dataset.sure) {
      act("POST", "/api/key", { clear: true, provider, profile }, "The key was removed from your keyring.")
        .then((done) => { if (done) { listsAgain(); render(); } });
    }
    else {
      remove.dataset.sure = "1"; remove.textContent = "Click again to remove it";
      stops.classList.toggle("hidden", !use);
      setTimeout(() => { delete remove.dataset.sure; remove.textContent = "Remove"; stops.classList.toggle("hidden", true); }, use ? 8000 : 4000);
    }
  } }, "Remove");
  const replace = h("button", { class: "small", onclick: () => {
    S.replacing = S.replacing === slot ? "" : slot;
    replacing.classList.toggle("hidden", S.replacing !== slot);
    if (S.replacing === slot) keyInput.focus();
  } }, "Replace");
  return { stored: true, controls: [replace, remove], extra: [replacing, stops] };
}

// ------------------------------------------------------------------ Tinfoil's proxy

// one thing asked of it (server.py tinfoil_proxy: install, sign-in, sign-out, start, stop), and what to say once it is
// done. Afterwards the page looks again: a look made meanwhile is newer than the answer to what was asked before it
function askProxy(what, said) {
  return once("proxy", () => guarded(async () => {
    S.proxyDoing = what; S.proxyCancelled = false; render();
    try {
      await api("POST", "/api/tinfoil-proxy", { do: what });
      if (said) toast(said, "ok", 4000);
    } catch (e) {
      if (!S.proxyCancelled) throw e;                       // asked for: not a failure
    } finally { S.proxyDoing = ""; S.proxyCancelled = false; await refresh(); }
  }));
}

// Setting it up and running it, a row each: installed, signed in, running; what is still to do has its button, the next
// one filled. Tinfoil's own program (tinfoil_helper.py): downloaded only when asked, never part of this app. `named`:
// each row says whose it is, among Setup's others
function proxyRows(st, named = false) {
  const p = st.proxy || {}, needs = proxyNeeds(st);
  const doing = p.step || S.proxyDoing || (p.run === "stopping" ? "stop" : "");
  const button = (label, what, said, more = {}) => h("button", { class: "small", disabled: Boolean(doing), onclick: () => askProxy(what, said), ...more }, label);
  const next = (is) => ({ class: `small${needs === is ? " primary" : ""}`, disabled: Boolean(doing) || needs !== is });
  const row = (done, of, words, detail, ...actions) => check(done, [done === null ? h("span", { class: "spinner" }) : null, done === null ? " " : "",
    named ? `${of}: ${words[0].toLowerCase()}${words.slice(1)}` : words], detail, ...actions);
  const cancel = h("button", { class: "small", disabled: S.proxyCancelled, onclick: () => {
    S.proxyCancelled = true; render();
    guarded(() => api("POST", "/api/tinfoil-proxy", { do: "cancel" }));
  } }, "Cancel");
  // a second click, as Quit's: `why` it takes one
  const twice = (label, sure, what, said, more = {}) => {
    const el = button(label, what, said, { ...more, onclick: () => {
      if (el.dataset.sure) return askProxy(what, said);
      el.dataset.sure = "1"; el.textContent = sure;
      setTimeout(() => { delete el.dataset.sure; el.textContent = label; }, 4000);
    } });
    return el;
  };
  const mb = (n) => Math.round((n || 0) / 1e6);
  const installed = p.installed ? row(true, "Tinfoil proxy", "Installed", `Version ${p.version}`)
    : p.problem ? row(false, "Tinfoil proxy", "Not installed", p.problem)
      : doing === "install" ? row(null, "Tinfoil proxy", "Installing", `${mb(p.got)} of ${mb(p.size)} MB`, cancel)
        : row(false, "Tinfoil proxy", "Not installed", `Tinfoil's own program, downloaded from GitHub (${mb(p.size)} MB). It is kept only if it is exactly the `
          + "file DA Private Coder was checked with.", button("Install", "install", "Tinfoil's proxy is installed.", next("install")));

  const signOut = twice("Sign out", "Click again to sign out", "sign-out", "Signed out of Tinfoil.", {
    title: "A Tinfoil proxy you run yourself is signed out too: they share one sign-in" });
  const signedIn = p.pays === "plan" ? row(true, "Tinfoil", "Signed in", "On your Tinfoil plan", signOut)
    : p.pays === "credits" ? row(false, "Tinfoil", "Signed in with API credits", "Sessions here use your plan, not credits. Sign out, then sign in again and "
      + "choose your Pro or Ultra plan.", signOut)
      : doing === "sign-in" ? row(null, "Tinfoil", "Signing in", "Finish on Tinfoil's page in your browser: choose your Pro or Ultra plan.", cancel)
        : row(false, "Tinfoil", "Not signed in", p.auth_error || "Opens Tinfoil's page in your browser: choose your Pro or Ultra plan there.",
          button("Sign in", "sign-in", "", next("sign-in")));
  if (doing === "sign-in" && p.page) {
    signedIn.querySelector(".body").append(h("label", { class: "address small muted" }, "No page in your browser? Open this address there:",
      h("input", { type: "text", class: "mono", readonly: true, value: p.page, "data-key": "proxy.page", onfocus: (e) => e.target.select() })));
  }

  // the sessions that stop with it
  const n = p.sessions ?? (st.sessions || []).filter((s) => (PROVIDERS[s.provider] || {}).signsIn).length;
  const stop = n ? twice("Stop", `Click again: stops ${n} session${n === 1 ? "" : "s"}`, "stop", "Tinfoil's proxy is stopped.")
    : button("Stop", "stop", "Tinfoil's proxy is stopped.");
  const at = (p.url || "").replace("http://", "");
  // `why` while it runs: what the sessions read of it couldn't be written (tinfoil_helper.py _note)
  const running = p.run === "stopping" || (["stop", "sign-out"].includes(doing) && p.run !== "stopped")
    ? row(null, "Tinfoil proxy", "Stopping", p.why || "Waiting for the local port to close.")
    : p.run === "running" ? row(true, "Tinfoil proxy", "Running", p.why ? h("span", { class: "bad-text" }, p.why)
    : h("span", { class: "mono", title: p.usual ? null : "Another program on this computer has its usual port, 3301" }, at), stop)
    : p.run === "starting" ? row(null, "Tinfoil proxy", "Starting", "Checking Tinfoil's enclave", stop)
      : p.run === "failed" ? row(false, "Tinfoil proxy", "Not running", h("span", { class: "bad-text" }, `${p.why || "It ended"}. Trying again by itself.`),
        button("Try now", "start"), stop)
        : row(false, "Tinfoil proxy", "Stopped", "Private sessions need it running.", button("Start", "start", "", next("start")));
  const checked = p.attestation;
  const count = h("span", { class: "activity" }, `${p.active || 0} active · ${p.waiting || 0} waiting`);
  const info = h("div", { class: "proxy-info small" },
    h("div", { class: "row" }, h("span", { class: "muted" }, `Auto-start ${st.tinfoil_proxy === false ? "off" : "on"}`),
      p.run !== "stopped" ? count : null),
    checked && p.run === "running" ? h("div", { class: checked.error ? "bad-text" : "muted" },
      checked.error ? "Router check failed" : checked.enclave, " · ", (checked.t || "").slice(0, 16).replace("T", " ")) : null,
    h("div", { class: "warn-text" }, "While running, other programs on this computer can use your plan."));
  running.querySelector(".body").append(info);
  return [installed, signedIn, running];
}

// whether Setup shows them: the first start, with a Tinfoil plan chosen there
const setupHasProxy = (st) => needsSetup(st) && !S.setupOwn && Boolean((PROVIDERS[st.setup] || {}).signsIn);

// Its panel, beside Setup: where private sessions are on a Tinfoil plan, and wherever it runs or is being set up
function proxySection(st) {
  const p = st.proxy;
  if (!p || setupHasProxy(st) || !(onPlan(st) || p.sessions || p.run !== "stopped" || p.step)) return null;
  // installed: said in the heading, for a row less in a window that shows everything at once
  const [installed, ...rows] = proxyRows(st);
  return panel("proxy", ["Tinfoil proxy", p.installed ? h("span", { class: "said" }, p.version) : null, aboutProxy()], p.installed ? null : installed, ...rows);
}
const aboutProxy = () => about("Tinfoil proxy", "Tinfoil's own program. It signs you in to Tinfoil and pays for Private sessions with your Pro or Ultra "
  + "plan. It can't read your requests: they are encrypted before it gets them.",
  "It runs while DA Private Coder is open, and starts with it unless you stopped it. When it stops, the sessions on your plan stop at their next request.",
  "Once your plan's allowance is used up, sessions stop and say when it resets: nothing is charged to API credits.",
  "While it runs, other programs on this computer can use your plan too, through its address.");

// While something of it is under way (a download, a sign-in, a start), its row is looked at again every moment, and the
// whole page once that has changed: the page's own look comes every 20 s
let proxyLook = null;
function watchProxy() {
  const p = (S.state && S.state.proxy) || {};
  if (proxyLook || !(p.step || S.proxyDoing || ["starting", "failed", "running", "stopping"].includes(p.run))) return;
  proxyLook = setTimeout(async () => {
    let now = null;
    try { now = document.hidden ? null : await api("GET", "/api/tinfoil-proxy"); } catch { /* the next look says */ }
    proxyLook = null;
    if (!now || p !== S.state.proxy) return watchProxy();
    const was = S.state.proxy;
    const moved = now.since !== was.since || now.run !== was.run || now.step !== was.step || now.pays !== was.pays || now.installed !== was.installed;
    // Frequent activity polls skip the request log. Only a full refresh
    // supplies the check, and only the same proxy run can keep it.
    if (now.since && now.since === was.since) now.attestation = was.attestation;
    S.state.proxy = now;
    if (onPlan(S.state)) S.state.tinfoil_attestation = now.attestation;
    if (!moved && now.run === "running" && now.sessions === was.sessions && now.why === was.why) {
      const activity = $(".proxy-info .activity");
      if (activity) activity.textContent = `${now.active || 0} active · ${now.waiting || 0} waiting`;
      return watchProxy();
    }
    // how far a download is never closes a list being chosen from
    if (moved || (!editing() && JSON.stringify(now) !== JSON.stringify(was))) render(); else watchProxy();
    if (moved) await guarded(refresh);
  }, ["failed", "running"].includes(p.run) && !p.step && !S.proxyDoing ? 2500 : 700);
}

// The lists of models that couldn't be read are asked for again (by whatever shows them next: wantModels): a key was
// stored or removed, and a list that needs the key (Anthropic's, a provider of your own's) said so before there was one.
// It stayed "couldn't be loaded: … needs your API key" with the key stored, and with no list the window said Ready on
// the models of the provider before, which this one doesn't have (until Dec 2026)
function listsAgain() {
  for (const kind of Object.keys(S.modelsError)) {
    if (S.modelsError[kind]) { delete S.models[kind]; delete S.modelsError[kind]; }
  }
}

// what Setup still needs before any session can start: it's shown first until then. The key is Setup's provider's
// (manager.py setup_ready): NanoGPT's, or Anthropic's, Tinfoil's, Chutes' or another's alone
function needsSetup(st) {
  const keyed = st.setup_ready !== undefined ? st.setup_ready : st.key.stored;
  return Boolean(st.config_error) || !st.claude.path || !keyed;
}

// Setup's provider (manager.py SETUP_KIND): which kind of session it runs, and what its key is for
const SETUP_KINDS = { tinfoil: "private", "tinfoil-plan": "private", chutes: "tee" };
function setupWhat(provider, kind) {
  if (provider === "nanogpt") return "Needed for Private and TEE sessions, web search, and Standard sessions on NanoGPT. "
    + "Usage is paid from your NanoGPT balance. Get a key at nano-gpt.com/api.";
  if (provider === "tinfoil") return "Private sessions run on Tinfoil, every request end-to-end encrypted straight to "
    + "Tinfoil's verified router (preliminary). Usage is paid from your Tinfoil account.";
  if (provider === "tinfoil-plan") return "Private sessions run on Tinfoil, every request end-to-end encrypted to Tinfoil's "
    + "verified router (preliminary), and use your Pro or Ultra plan's allowance, not API credits. There is no key: Tinfoil's own "
    + "proxy signs you in.";
  // (Chutes serves Standard sessions too: Setup follows the standard profile there when Settings moved it)
  if (provider === "chutes" && kind !== "standard") return "TEE sessions run on Chutes' -TEE models, each request end-to-end encrypted to a verified "
    + "Chutes instance, with partial privacy (preliminary). Usage is paid from your Chutes account.";
  const own = PROVIDERS[provider] && PROVIDERS[provider].own;
  return `Standard sessions run on ${own ? "your provider" : providerSaid(provider)}, not private: it can read every prompt, `
    + `file and reply.${own ? " Only if your provider needs a key." : ""}`;
}

// A web search needs its own key, whatever the session's provider: Tinfoil's for Tinfoil's search, NanoGPT's for the others
// (providers.py search_account). Without it, sessions start with web search off
const searchAccount = (mode) => (mode === "tinfoil" ? "tinfoil" : "nanogpt");
const searchKey = (st, mode) => (searchAccount(mode) === "tinfoil" ? st.tinfoil_key : st.key) || { stored: false };
const searchesOnTinfoil = (st) => Object.values((st.config && st.config.profiles) || {}).some((p) => p.web_search === "tinfoil");
// Why Setup asks for NanoGPT's key, where there is none: what in the settings needs it now, which may be nothing (private
// sessions and their search on Tinfoil, say: until Dec 2026 it said that web search needed it all the same)
function nanogptFor(st) {
  const use = keyUse(st, "nanogpt");
  return use ? `Needed for ${use}.` : "Optional: nothing in Settings uses it now.";
}
// Setup's row for Tinfoil's key, once a kind of session searches there. The key is the one Tinfoil's own sessions use
function tinfoilSearchRow(st) {
  if (!searchesOnTinfoil(st)) return null;
  const k = searchKey(st, "tinfoil");
  const keys = keyControls("search:tinfoil", k, "tinfoil", "Tinfoil", "The key is stored in your keyring. New sessions can search with Tinfoil.");
  return keyRow(k.stored, "Tinfoil API key", { ...k, provider: "tinfoil" }, keys, `Needed for ${keyUse(st, "tinfoil")}: a plan's sign-in doesn't `
    + "cover searches. Make one at tinfoil.sh (Pro and Ultra include API credits each month).");
}

function setupSection(st) {
  const k = st.key;
  // set up: each kind's provider and its key are in its settings (Settings); here, NanoGPT's key, which web search
  // and NanoGPT's sessions use, and what isn't a provider's. Setup's Provider is for the first start only
  if (!needsSetup(st) && !S.setupOwn) {
    const nano = keyControls("nanogpt", k, "nanogpt", "NanoGPT", "The key is stored in your keyring.");
    const rows = [keyRow(nano.stored || "optional", "NanoGPT API key", { ...k, provider: "nanogpt" }, nano, nanogptFor(st)), tinfoilSearchRow(st)];
    // the one private sessions are on first, as in Enclave checks
    return panel("setup", "Setup", ...(serviceOf(st, "private") === "tinfoil" ? rows.reverse() : rows), ...setupRest(st));
  }
  const chosen = st.setup || "nanogpt";
  const pickRow = h("div", { class: "model-row" }, h("label", {}, "Provider"),
    h("select", { "data-key": "setup.provider", "aria-label": "Setup's provider", onchange: (e) => {
      const v = e.target.value;
      if (PROVIDERS[v].own) { S.setupOwn = v; render(); }
      else {
        S.setupOwn = "";
        act("POST", "/api/setup", { provider: v }).then((done) => { if (done) toast(setupDone(S.state, v), "ok", 6000); });
      }
    } }, Object.keys(PROVIDERS).map((v) => h("option", { value: v, selected: v === (S.setupOwn || chosen) }, PROVIDERS[v].label))));
  const rows = [pickRow];
  if (S.setupOwn) {
    const spec = PROVIDERS[S.setupOwn];
    // once saved, drawn again: the address and its Save stayed, and a second Save sent no provider ("There's no
    // provider called ''"); Enter in the field did nothing (until Nov 2026)
    const go = () => act("POST", "/api/setup", { provider: S.setupOwn, base_url: url.value.trim() })
      .then((done) => {
        if (!done) return;
        toast(setupDone(S.state, S.setupOwn), "ok", 3000);
        S.setupOwn = ""; delete S.drafts.setupUrl; render();
      });
    const url = h("input", { type: "text", class: "mono", placeholder: spec.placeholder, value: S.drafts.setupUrl || "",
      "data-key": "setup.url", "aria-label": "The provider's address",
      oninput: (e) => { S.drafts.setupUrl = e.target.value; }, onkeydown: (e) => { if (e.key === "Enter") go(); } });
    rows.push(h("div", { class: "model-row" }, h("label", {}, "Address"), h("div", { class: "row" }, url,
      h("button", { class: "small primary", onclick: go }, "Save"))));
  }
  if (chosen === "nanogpt" || S.setupOwn) {
    const nano = keyControls("nanogpt", k, "nanogpt", "NanoGPT", "The key is stored in your keyring.");
    rows.push(keyRow(nano.stored, "NanoGPT API key", { ...k, provider: "nanogpt" }, nano, setupWhat("nanogpt"),
      !nano.stored && k.vibe_manager ? h("button", { class: "small", onclick: () => act("POST", "/api/key", { from: "vibe-manager" },
        "DA Vibe Manager's key is now stored for DA Private Coder too.") }, "Use DA Vibe Manager's key") : null));
  } else {
    const sk = st.setup_key || { stored: false };
    const own = Boolean(PROVIDERS[chosen].own);
    if (PROVIDERS[chosen].signsIn) rows.push(h("p", { class: "lead" }, setupWhat(chosen, st.setup_kind), " ", aboutProxy()), ...proxyRows(st, true));
    else {
      const keys = keyControls(`setup:${chosen}`, sk, chosen, keyName(chosen), "The key is stored in your keyring.");
      rows.push(keyRow(sk.stored || (own ? "optional" : false), `${own ? "Your provider's" : providerSaid(chosen)} API key`,
        { ...sk, provider: chosen }, keys, setupWhat(chosen, st.setup_kind)));
    }
    // NanoGPT's key, for what isn't on the provider chosen here (web search, the other kinds): optional, and said so
    const nano = keyControls("nanogpt", k, "nanogpt", "NanoGPT", "The key is stored in your keyring. Web search can be used.");
    const nanogpt = keyRow(nano.stored || "optional", "NanoGPT API key", { ...k, provider: "nanogpt" }, nano, nanogptFor(st)
      + (serviceOf(st, "private") === "tinfoil" && !searchesOnTinfoil(st) ? " Settings has a search on Tinfoil too, with a Tinfoil API key." : ""));
    rows.push(...(chosen === "tinfoil" ? [nanogpt] : [tinfoilSearchRow(st), nanogpt]));
    return panel("setup", "Setup", ...rows, ...setupRest(st));
  }
  return panel("setup", "Setup", ...rows, tinfoilSearchRow(st), ...setupRest(st));
}

// What Setup's provider, once saved, did: the kind it set runs on it, and that kind's list of models is its provider's
// now (the list shown was the one before: Tinfoil's models "no longer listed" among NanoGPT's, until Nov 2026).
// NanoGPT chosen moves no kind back from the provider it was set to: those still on another are said, where "NanoGPT
// is set up" alone read as if every kind were back on it (Nov 2026)
function setupDone(st, provider) {
  if (provider !== "nanogpt") {
    const kind = SETUP_KINDS[provider] || "standard";
    S.hosts = {};
    delete S.models[kind];
    loadModels(kind, true);
    return `${PROVIDERS[provider].own ? "Your provider" : PROVIDERS[provider].name} is set up for ${KINDS[kind].label} sessions.`;
  }
  const profiles = (st.config && st.config.profiles) || {};
  const elsewhere = SESSIONS.filter((k) => profiles[k] && profiles[k].provider !== "nanogpt")
    .map((k, i) => `${KINDS[k].label} sessions ${i ? "" : "still run "}on ${providerName(st, k)}`);
  if (!elsewhere.length) return "NanoGPT is set up.";
  return `NanoGPT is set up. ${joined(elsewhere)}: change that in Settings.`;
}

// Setup's rows that aren't a key: Claude Code, the terminal commands, an editor not found, and where the app's files are
function setupRest(st) {
  const claude = check(Boolean(st.claude.path), "Claude Code",
    st.claude.path ? h("span", { class: "mono" }, st.claude.path) : st.claude.error);

  const cmds = Object.entries(st.commands);
  const allIn = cmds.every(([, c]) => c.state === "current");
  const taken = cmds.filter(([, c]) => c.state === "taken").map(([, c]) => c.path);
  // only for typing them in a terminal: this window runs the app itself, and the editor's switch puts
  // what it runs in place when it's turned on
  const commandsRow = check(allIn || "optional", "Terminal commands",
    allIn ? (st.commands_on_path ? "claude-private, daprivatecoder"
      : "In ~/.local/bin, but that folder isn't on your PATH: add it to type claude-private and daprivatecoder.")
      : taken.length ? `${taken.join(", ")} already exists and belongs to another program, so it was left alone.`
        : "Optional: puts claude-private and daprivatecoder in ~/.local/bin, to start sessions from any terminal.",
    allIn ? null : h("button", { class: "small", onclick: () => act("POST", "/api/commands", {}, "Installed.") }, "Install"));

  // with no editor, nothing else says so: the editor's own section isn't shown
  const noEditor = st.editors.length ? null
    : check("optional", "Claude Code in your editor", "VSCodium and VS Code weren't found. Use a terminal instead.");

  const file = (label, path) => h("div", {}, `${label}: `, h("span", { class: "mono" }, path));
  return [claude, commandsRow, noEditor, h("div", { class: "paths" },
    st.config ? file("Settings", st.config.path) : null, file("Request log", st.usage.log),
    closingSaid(st) ? h("div", {}, closingSaid(st)) : null)];
}

// ------------------------------------------------------------------ each profile's models, and the hosts that run them

const ROLES = [
  ["model", "Default", "What sessions start with, what /model sonnet picks, and what checks each action in auto mode"],
  ["opus_model", "Opus", "What /model opus picks"],
  ["fast_model", "Quick", "What /model haiku picks, and what runs Claude Code's background tasks"],
  ["vision_model", "Images", "Describes images for a model that can't see them (a model that can sees them itself)"],
];
const ROUTES = {
  nanogpt: ["auto", "speed", "latency", "throughput", "price", "host"],
  openrouter: ["auto", "latency", "throughput", "price", "host"],
};
const ROUTE_LABELS = { auto: "Any host", speed: "Fastest overall", latency: "Fastest to start answering", throughput: "Fastest writing",
  price: "Cheapest", host: "A host I choose…" };

// without "private/" or "TEE/" in their own lists: every model there is one, and the label then fits
function modelLabel(m, kind) {
  const p = m.price ? ` · $${price(m.price.input)} / $${price(m.price.cache_read)} / $${price(m.price.output)}` : "";
  const id = shortModel(m.id, kind);
  // a model sealed where the others of its list aren't (Chutes' -TEE ones in a standard session): marked so
  const sealed = kind === "standard" && m.privacy && m.privacy.kind === "sealed" ? "🔐 " : "";
  return `${sealed}${id}${p}${m.vision ? " · sees images" : ""}${m.tools === false ? " · no tool calls" : ""}${m.included ? " · subscription" : ""}`;
}

async function loadHosts(profile, model) {
  S.hosts[model] = { loading: true };
  render();
  try { S.hosts[model] = await api("POST", "/api/hosts", { profile, model }); }
  catch (e) { S.hosts[model] = { error: e.message }; }
  render();
}

// which of the provider's hosts runs `model`: its own choice, a priority, or a host the user picks. Two parts: the list
// beside the model, and what a choice other than its own needs under it (the host, FP8), or null
function routePicks(st, tab, p, model) {
  const list = S.models[tab] || [];
  const info = list.find((m) => m.id === model);
  if (!ROUTES[p.provider] || !info || !info.routable) return null;
  const route = (p.routes || {})[model] || null;
  const choosing = S.routeHost[model] || (route && route.priority === "host");
  const fp8 = route ? route.fp8 !== false : S.routeFp8[model] !== false;
  const save = (r) => act("POST", "/api/route", { profile: tab, model, route: r },
    r && p.provider === "nanogpt" ? "Saved: paid per use, even if a subscription includes the model." : "Saved.")
    .then((done) => { if (done) delete S.routeHost[model]; });
  const priority = h("select", { class: "route", title: `Which of ${providerSaid(p.provider)}'s hosts runs this model. Any host: `
    + (p.provider === "nanogpt" ? "NanoGPT's own choice, which is what a subscription covers" : "OpenRouter's own choice"), "aria-label": `Host for ${model}`,
    "data-key": `${tab}.route.${model}`, onchange: (e) => {
    const v = e.target.value;
    // another choice than a host: no longer choosing one, before the page is drawn with what was saved (taken back
    // only after it, the list went back to "A host I choose…" over a priority just saved: until Dec 2026)
    if (v !== "host") delete S.routeHost[model];
    if (v === "auto") save(null);
    else if (v === "host") { S.routeHost[model] = true; if (!S.hosts[model]) loadHosts(tab, model); else render(); }
    else save({ priority: v, fp8 });
  } }, ROUTES[p.provider].map((v) => h("option", { value: v, selected: v === (choosing ? "host" : route ? route.priority : "auto") },
    ROUTE_LABELS[v])));
  const parts = [];
  if (choosing) {
    const listed = S.hosts[model];
    if (!listed) { S.hosts[model] = { loading: true }; setTimeout(() => loadHosts(tab, model), 0); }   // not while drawing
    if (listed && listed.hosts) {
      const hosts = listed.hosts.filter((x) => x.available && (!fp8 || x.fp8));
      // the host saved, even when it isn't listed now (gone, or below FP8): what the requests still go to
      if (route && route.host && !hosts.some((x) => x.id === route.host)) {
        hosts.unshift({ id: route.host, name: `${route.host_name || route.host} (no longer listed)` });
      }
      const speed = (x) => x.tokens_per_second ? ` · ${Math.round(x.tokens_per_second)} tok/s` : "";
      const cost = (x) => x.input !== null && x.input !== undefined ? ` · $${price(x.input)} / $${price(x.output)}` : "";
      parts.push(h("select", { "aria-label": `The host that runs ${model}`, "data-key": `${tab}.host.${model}`, onchange: (e) => {
        const x = listed.hosts.find((y) => y.id === e.target.value);
        if (x) save({ priority: "host", host: x.id, host_name: x.name, fp8 });
      } }, [h("option", { value: "", selected: !(route && route.host) }, hosts.length ? "Choose the host…" : "No host listed")]
        .concat(hosts.map((x) => h("option", { value: x.id, selected: route && route.host === x.id },
          `${x.name}${x.precision ? ` · ${x.precision.toUpperCase()}` : ""}${cost(x)}${speed(x)}${x.keeps_nothing ? " · keeps nothing" : ""}`)))));
    } else parts.push(h("span", { class: "small muted" }, listed && listed.error ? listed.error : "Loading hosts…"));
  }
  if (route || choosing) parts.push(h("label", { class: "small muted tick", title: "Leave out hosts that run it below FP8 precision, or don't say" },
    h("input", { type: "checkbox", checked: fp8, "data-key": `${tab}.fp8.${model}`,
      onchange: (e) => { if (route) save({ ...route, fp8: e.target.checked }); else { S.routeFp8[model] = e.target.checked; render(); } } }),
    "FP8 or better"));
  return [priority, parts.length ? h("div", { class: "row host" }, ...parts) : null];
}

// where Claude Code compacts the conversation (config.CONTEXTS)
const CONTEXTS = [[200000, "200K"], [400000, "400K"], [1000000, "1M"]];

// the providers a session of `kind` can take (PROVIDERS' kinds), in the list's order
const providersFor = (kind) => Object.keys(PROVIDERS).filter((v) => PROVIDERS[v].kinds.includes(kind));

// a kind's provider (its list, and for one of your own its address), and its key or sign-in: two cells of its column
function providerCells(st, tab, p, save) {
  // one of your own being given its address (S.customUrl), before it is saved: shown as chosen
  const choosing = S.tab === tab && S.customUrl && PROVIDERS[S.customUrl] && PROVIDERS[S.customUrl].own ? S.customUrl : "";
  const shownNow = choosing || p.provider;
  const spec = PROVIDERS[shownNow] || {};
  const options = providersFor(p.kind);
  if (!options.includes(shownNow)) options.push(shownNow);
  const label = KINDS[p.kind].label;
  const pick = h("select", { "data-key": `${tab}.provider`, "aria-label": `Provider, ${label} sessions`, onchange: (e) => {
    const v = e.target.value;
    // one of your own needs its address first: asked, then saved with it
    if (PROVIDERS[v].own && v !== p.provider) { S.tab = tab; S.customUrl = v; render(); }
    else { S.customUrl = ""; save({ provider: v }, `Saved. ${label} sessions now use ${PROVIDERS[v].name}.`); }
  } }, options.map((v) => h("option", { value: v, selected: v === shownNow }, PROVIDERS[v]?.label || v)));
  const provider = [pick], key = [];
  if (spec.own) {
    const address = `url:${tab}:${shownNow}`;
    const url = h("input", { type: "text", class: "mono", value: S.drafts[address] ?? (choosing ? "" : p.base_url || ""),
      "data-key": `${tab}.url`, "aria-label": `The address of your provider, ${label} sessions`,
      title: `${spec.address} It must be https, except on this computer or your local network. `
        + "A user name and password in it are kept in your keyring, not in the settings file.",
      placeholder: spec.placeholder, oninput: (e) => { S.drafts[address] = e.target.value; },
      onkeydown: (e) => { if (e.key === "Enter") go(); } });
    const go = () => save({ provider: shownNow, base_url: url.value.trim() }, `Saved. ${label} sessions now use it.`)
      .then((done) => { if (done) { S.customUrl = ""; delete S.drafts[address]; render(); } });      // its API key, now
    provider.push(h("div", { class: "row" }, url, h("button", { class: "small primary", onclick: go }, "Save")));
  }
  const pk = (st.provider_keys || {})[tab];
  const said = (text) => h("span", { class: "small muted" }, text);
  if (pk && pk.signs_in) {
    // set up and run in its own panel (proxySection), or in Setup at the first start
    key.push(proxyNeeds(st) ? h("span", { class: "small warn-text" }, PROXY_NEEDS[proxyNeeds(st)][0])
      : said("Your plan, through Tinfoil's proxy"));
  } else if (pk && !choosing) {
    const own = Boolean(PROVIDERS[p.provider] && PROVIDERS[p.provider].own);
    const keys = keyControls(`provider:${tab}:${p.provider}`, pk, p.provider, keyName(p.provider), "The key is stored in your keyring.", tab);
    key.push(h("div", { class: "row" }, keys.stored ? said(`Ending ${pk.ending}`) : null, ...keys.controls),
      keys.extra, !keys.stored && own ? said("Only if the provider needs one.") : null, inTheClear(pk, p.provider, tab),
      // a saved key held to the address it was stored for, not this one (creds.KeyElsewhere): it says which, and the
      // field above takes a key for this one
      pk.error ? h("div", { class: "warnbox" }, pk.error) : null);
  } else if (p.provider === "nanogpt" && !choosing) {
    key.push(st.key.stored ? said(`Your NanoGPT key, ending ${st.key.ending}`) : h("span", { class: "small warn-text" }, "None yet: add your NanoGPT key in Setup"));
  }
  return { provider, key };
}

// A key that would go over plain http to another machine on your network (creds.py, the cross-app standard): asked
// once for that address, No the first button and the one focused, and a No kept, so it isn't asked at every save;
// "Ask me again" takes it back. Until you say Yes the key isn't sent there.
function inTheClear(pk, provider, profile) {
  const answer = (value, said) => act("POST", "/api/key", { provider, profile, in_the_clear: value }, said);
  const where = pk.clear_host || "that address";
  if (pk.in_the_clear === "ask") {
    const no = h("button", { class: "small primary", onclick: () => answer(false, "The key isn't sent there.") }, "No, don't send it");
    // focused as the question first appears, not each time the page is drawn: it took the focus from a field being
    // typed in at every draw (the next Space or Enter answered No), and the page went to it with each look, every
    // 20 s (until Dec 2026)
    const asked = `${profile}:${provider}:${where}`;
    if (S.clearAsked !== asked) { S.clearAsked = asked; setTimeout(() => no.focus({ preventScroll: true }), 0); }
    return h("div", { class: "warnbox" },
      h("div", {}, `Send the API key unencrypted to ${where}? It goes over plain http to another machine on your network, `
        + "where anyone on that network can read it (a café's or a hotel's Wi-Fi too). Until you say yes it isn't sent there; "
        + "the server's https:// address needs no question."),
      h("div", { class: "row" }, no, h("button", { class: "small standard", onclick: () => answer(true,
        "The key is sent there unencrypted from now on.") }, "Send it unencrypted")));
  }
  // answered: asked again (Ask me again), it takes the focus again. This kind's question alone: the three kinds are drawn
  // together, and one with nothing to ask took back that another's had been asked
  if (S.clearAsked.startsWith(`${profile}:`)) S.clearAsked = "";
  if (pk.in_the_clear === "declined") {
    return h("div", { class: "small muted" }, `The saved key isn't sent to ${where} over plain http (you said no). `,
      h("button", { class: "small ghost", onclick: () => answer(null) }, "Ask me again"));
  }
  if (pk.in_the_clear === "allowed") {
    return h("div", { class: "small muted" }, `The key goes unencrypted to ${where}, as you said. `,
      h("button", { class: "small ghost", onclick: () => answer(null) }, "Ask me again"));
  }
  return null;
}

// what a kind's list of models is, and what its prices mean
function listSaid(st, tab) {
  const p = st.config.profiles[tab];
  if (!p) return "";
  const prices = "Prices are per million tokens: input / cached input / output";
  const sealedBy = serviceOf(st, tab);
  if (sealedBy === "tinfoil") return `Tinfoil's models, every one end-to-end encrypted. ${prices}, as Tinfoil lists them`
    + (PROVIDERS[p.provider] && PROVIDERS[p.provider].signsIn ? " for API use: on your plan you aren't charged them." : ".");
  if (sealedBy === "chutes") return tab === "tee" ? `Chutes' -TEE models, every one end-to-end encrypted (partial privacy). ${prices}.`
    : "Chutes' models that support tool calls: its -TEE ones (marked 🔐) end-to-end encrypted with partial privacy, the "
      + `others in the clear. ${prices}.`;
  if (tab === "private") return `${prices}, including NanoGPT's 5% Private Mode markup.`;
  if (tab === "tee") return `${prices}.`;
  return `${providerName(st, tab)}'s models that support tool calls.${PROVIDERS[p.provider] && PROVIDERS[p.provider].prices ? ` ${prices}.` : ""}`
    + (p.provider === "nanogpt" ? " When NanoGPT chooses the host, your subscription covers the models it includes; "
      + "a host you choose is always paid per use." : "");
}

// whether a kind's list of models is asked for as the window shows it: the kind new sessions are, one whose key is there
// (its provider is one you use), and one picked in a narrow window. The others' only when asked (Show its models): all
// three kinds are in sight at once, and a provider you have nothing with isn't connected to for that
const asksList = (st, kind) => kind === st.start || kind === S.tab || Boolean((st.ready || {})[kind]);

// Settings' rows: what each is called, and what stands behind its ⓘ
const ROWS = [
  ["readers", "Who can read it"],
  ["provider", "Provider"],
  ["key", "Key"],
  ...ROLES.map(([key, label, hint]) => [key, label, `${hint}.`]),
  // where each session's effort starts: Claude Code's own (the editor's Effort, /effort) changes it in a session, and the
  // model runs at whatever Claude Code says (proxy.py)
  ["reasoning", "Effort", "How much the models think at the start of each session. During a session, Claude Code's own Effort "
    + "setting (or `/effort`) changes it.", "Medium is the default for Private sessions, Low for the others: in a test of GLM-5.3 on "
    + "four coding tasks, High gave the same results as Low and took about four times as long.", "A model without the chosen "
    + "level uses the nearest one it has. The private GLM, Kimi and DeepSeek models have no medium: it runs as high."],
  // auto mode's checks of each action: their own effort (proxy.is_auto_mode_check), Claude Code's doesn't reach them
  ["check_effort", "Checks", "How much the Default model thinks when it checks an action in auto mode, before the action runs. "
    + "Claude Code's own Effort doesn't change it.", "On an Anthropic-compatible provider, Claude Code's requests go as they are, "
    + "and this setting isn't used."],
  ["context", "Context", "When a conversation reaches this size, Claude Code summarises it and carries on. 200K is Claude Code's "
    + "default for these models.", "Every request resends the whole conversation, so a larger size costs more per request, even "
    + "with caching: at 1M, about $0.30 per GLM-5.3 request."],
  // how many requests go at once and in a minute (limits.py): the rest wait here, where the provider would refuse them
  ["limits", "Limits", "How many requests go to the provider at once, and in any minute. More wait here for their turn. Without "
    + "that, the provider refuses them, and Claude Code stops after about ten refusals in a row.",
    "Empty: the provider's own limit, where it is known. For a Tinfoil plan that is 5 at once and 30 a minute, what Tinfoil "
    + "allows on Pro; set your own if your plan allows more. For the others none is known, so none is kept to. 0: no limit.",
    "All sessions on this computer with the same provider count together. A change holds for running sessions too. Usage shows how "
    + "long a request waited."],
  ["web_search", "Web search", "Claude Code's built-in search goes through Anthropic, so DA Private Coder replaces it with one of "
    + "these. Claude Code asks you before each search, and a search that names this computer or contains a secret is "
    + "blocked. Whichever you choose, a search company reads each search.",
    "Linkup, through NanoGPT, doesn't store searches (zero data retention), and a search never falls back to another provider. "
    + "Fewer results. NanoGPT can read each search too.",
    "Tinfoil and Exa: each search is encrypted to Tinfoil's verified search server, so Tinfoil can't read it. The server asks Exa, a search "
    + "company, which reads the search but isn't told who asked, and keeps nothing (zero data retention). Needs a Tinfoil API key, "
    + "and costs about $0.05 a search.",
    "Perplexity (answers) and Kagi (finding sites), through NanoGPT, give the best results. Not zero data retention: NanoGPT and the search "
    + "provider can read each search, and the provider keeps it under its own policy.",
    "With web search off, Claude Code can still fetch a page if you give it the address."],
];
const SEARCH_CHOICES = [["zero-retention", "Linkup (keeps nothing)"], ["tinfoil", "Tinfoil and Exa (encrypted, ~$0.05 each)"], ["best", "Perplexity and Kagi (may keep searches)"], ["off", "Off"]];
const LEVELS = [["low", "Low (fastest)"], ["medium", "Medium"], ["high", "High (slow)"], ["max", "Max (slowest)"]];

// one kind's settings, by row (ROWS), and `notes`: what is wrong with them, or not private in them, said in the open
function kindSettings(st, tab) {
  const p = st.config.profiles[tab];
  const kindIs = KINDS[tab].label;
  const save = (fields, said = "Saved. New sessions use it.") => act("POST", "/api/profile", { profile: tab, fields }, said)
    .then((done) => {
      // the list before is another provider's: not shown meanwhile as this one's
      if (done && ("provider" in fields || "base_url" in fields)) { S.hosts = {}; delete S.models[tab]; loadModels(tab, true); render(); }
      return done;
    });
  if (asksList(st, tab)) wantModels(tab);
  const list = S.models[tab] || [];
  const choice = (key, label, choices, now, pick, more = {}) => h("select", { "data-key": `${tab}.${key}`,
    "aria-label": `${label}, ${kindIs} sessions`, ...more, onchange: (e) => pick(e.target.value) },
    choices.map(([v, l]) => h("option", { value: String(v), selected: v === now }, l)));
  const routed = new Set();
  const cells = { readers: readers(st, tab), ...providerCells(st, tab, p, save) };
  for (const [key, label] of ROLES) {
    const current = p[key] || "";
    const usable = list.filter((m) => key === "vision_model" ? m.vision : m.tools !== false);
    const options = [];
    if (key === "vision_model") options.push(["", "None (a model that can't see is told so)"]);
    // the model chosen, where the choices below don't have it: one its provider no longer lists, or lists without
    // what this choice asks of it (tool calls; for Images, that it sees, which a provider of your own doesn't say).
    // Left out, the list showed its first choice as if that were the one chosen (until Dec 2026)
    if (current && !usable.some((m) => m.id === current)) {
      const listed = list.some((m) => m.id === current);
      options.push([current, S.models[tab] && !S.modelsError[tab] && !listed ? `${current} (no longer listed)` : shortModel(current, tab)]);
    }
    for (const m of usable) options.push([m.id, modelLabel(m, tab)]);
    const shown = options.find(([v]) => v === current);
    const select = choice(key, label, options, current, (v) => save({ [key]: v }), { title: shown ? shown[1] : null });
    let route = null;
    if (p.kind === "standard" && current && !routed.has(current)) {
      routed.add(current);
      route = routePicks(st, tab, p, current);
    }
    cells[key] = route ? [h("div", { class: "row model" }, select, route[0]), route[1]] : select;
  }
  cells.reasoning = choice("reasoning", "Effort", LEVELS, p.reasoning, (v) => save({ reasoning: v }));
  // shown as it runs: a setting its provider's requests don't carry can't be changed here
  const asTheyAre = ["anthropic", "custom-anthropic"].includes(p.provider);
  cells.check_effort = asTheyAre ? h("span", { class: "small muted" }, "As Claude Code asks")
    : choice("check_effort", "Checks", LEVELS, p.check_effort || "low", (v) => save({ check_effort: v }));
  const contexts = CONTEXTS.some(([n]) => n === p.context) ? CONTEXTS
    : [...CONTEXTS, [p.context, p.context % 1000 ? String(p.context) : `${p.context / 1000}K`]];
  cells.context = choice("context", "Context", contexts, p.context, (v) => save({ context: Number(v) }));
  const limit = (key, said, label) => {
    const field = `${tab}.${key}`, draft = `${field}.${p.provider}`;
    const value = S.drafts[draft] ?? (p[key] == null ? "" : String(p[key]));
    const auto = h("span", { class: "auto", hidden: value !== "" }, "Auto");
    const remember = (e) => {
      if (e.target.validity?.badInput) return;
      S.drafts[draft] = e.target.value;
      auto.hidden = e.target.value !== "";
    };
    const commit = (e) => {
      if (e.target.validity?.badInput) { toast("A limit is a whole number, or empty for the provider's own.", "error"); return; }
      remember(e);
      const entered = e.target.value, typed = entered.trim();
      const pending = S.savingLimits ||= {};
      if (pending[draft] === entered) return;
      pending[draft] = entered;
      save({ [key]: typed === "" ? null : Number(typed) }, "Saved. Running sessions follow it too.").then((done) => {
        if (pending[draft] !== entered) return;
        delete pending[draft];
        if (done && S.drafts[draft] === entered) delete S.drafts[draft];
      });
    };
    return h("label", { class: "limit" }, h("input", { type: "number", min: "0", step: "1", inputmode: "numeric",
      "data-key": field, "aria-label": `${label}, ${kindIs} sessions`, value,
      placeholder: String((p.own_limits || {})[key] || "none"), oninput: remember, onchange: commit,
      // After a redraw the new field starts with the draft, so a blur alone fires no change.
      onblur: (e) => { if (e.target.isConnected && S.drafts[draft] !== undefined && !e.target.validity.badInput) commit(e); },
      onkeydown: (e) => { if (e.key === "Enter") e.target.blur(); } }), h("span", {}, said, auto));
  };
  cells.limits = h("div", { class: "row limits" }, limit("requests_at_once", "at once", "Requests at once"),
    limit("requests_per_minute", "a minute", "Requests a minute"));
  cells.web_search = [choice("web_search", "Web search", SEARCH_CHOICES, p.web_search,
    (v) => save({ web_search: v }, "Saved. New sessions search this way.")),
    searchKey(st, p.web_search).stored || p.web_search === "off" ? null
      : h("span", { class: "small warn-text" }, `Off until Setup has a ${p.web_search === "tinfoil" ? "Tinfoil" : "NanoGPT"} key`)];

  const smallest = list.filter((m) => [p.model, p.opus_model, p.fast_model].includes(m.id) && m.context)
    .reduce((least, m) => Math.min(least, m.context), Infinity);
  cells.notes = [
    S.modelsError[tab] ? h("div", { class: "warnbox" }, `The list of models couldn't be loaded: ${S.modelsError[tab]}`) : null,
    !S.models[tab] && !S.modelsLoading[tab] ? h("button", { class: "small", onclick: () => { wantModels(tab); render(); },
      title: `Asks ${providerName(st, tab)} for its list of models` }, `Show ${providerName(st, tab)}'s models`) : null,
    smallest < p.context ? h("div", { class: "warnbox" }, `One of these models holds only ${Math.round(smallest / 1000)}K, `
      + "so its requests would fail before Claude Code summarises: choose a smaller Context.") : null,
    p.web_search === "best" && tab === "private" ? h("div", { class: "warnbox" }, h("b", {}, "These searches aren't private. "),
      "Perplexity and Kagi may keep them. Linkup and Tinfoil's search keep nothing.") : null,
    // chosen in the settings file, or its provider lists it otherwise now (the proxy doesn't ask it: proxy._describe)
    list.some((m) => m.id === p.vision_model && m.vision === false) ? h("div", { class: "warnbox" }, h("b", {}, `${shortModel(p.vision_model, tab)} can't see images. `),
      "Choose another for Images, or a model that can't see them isn't told what they show.") : null].filter(Boolean);
  return cells;
}

// the three kinds' settings side by side, a column each; in a narrow window one of them, by its tab (style.css)
function modelsSection(st) {
  const kinds = SESSIONS.filter((k) => st.config && st.config.profiles[k]);
  if (!kinds.length) return null;
  const shown = S.tab || st.start;
  const settings = Object.fromEntries(kinds.map((k) => [k, kindSettings(st, k)]));
  const cell = (k, row, ...inside) => h("div", { class: `cell kind-${k} ${row}${k === st.start ? " now" : ""}${k === shown ? " shown" : ""}` }, ...inside);
  const loading = (k) => (S.modelsLoading[k] ? h("span", { class: "spinner", title: `Loading ${providerName(st, k)}'s models…` }) : null);
  const head = [h("div", { class: "name head" }), ...kinds.map((k) => cell(k, "head", h("b", {}, KINDS[k].label), chipOf(k), aboutKind(st, k),
    loading(k)))];
  const rows = ROWS.flatMap(([key, label, ...said]) => [h("div", { class: "name" }, label, said.length ? about(label, ...said) : null),
    ...kinds.map((k) => cell(k, key, settings[k][key]))]);
  const notes = kinds.some((k) => settings[k].notes.length)
    ? [h("div", { class: "name" }), ...kinds.map((k) => cell(k, "notes", settings[k].notes))] : [];
  return panel("settings", ["Settings for each kind of session", h("span", { class: "said" }, `New sessions are ${KINDS[st.start].label}`)],
    // tabs, not the kind of session new ones start as (Start's): which kind's settings a narrow window shows
    tabs(shown, (pick) => { S.tab = pick; S.customUrl = ""; render(); }),
    h("div", { class: "matrix", style: `--kinds: ${kinds.length}` }, head, rows, notes));
}

// ------------------------------------------------------------------ what runs on it now

// What every TEE mark leaves out, short of end-to-end encryption (SealedLore's TEE_MARK_TIPS, Nov 11 2026)
const TEE_CLEAR = " What was sent passed NanoGPT's servers in the clear: a private model is end-to-end encrypted instead.";
// a TEE reply's check (proxy.py), against the record its attested enclave signed: [chip, label, what it means]. For
// a model RedPill serves, the enclave attested is RedPill's gateway, and the machine that ran the model is the
// gateway's word (SealedLore's TEE_MARK_TIPS, Nov 11 2026)
const REPLY = {
  verified: ["tee", "TEE, reply verified", "Reply verified: the attested enclave's key signed this reply's record, and the record is for the exact text that came back (the price RedPill puts at a reply's end, which NanoGPT takes out, put back first). For a model RedPill serves, that enclave is RedPill's gateway, which passed the request on to the machine running the model: the gateway's signed receipt, read too, says that machine was verified, which is the gateway's word, not checked by this app, and that the reply was served after this request was sent. No measurement of the software is compared either." + TEE_CLEAR],
  signed: ["tee", "TEE, reply signed", "Reply signed: the attested enclave's key signed this reply's record, but NanoGPT rebuilds this model's replies, so the text couldn't be compared with it, and a change on the way here wouldn't show. As for a verified reply, the machine running the model is the gateway's word." + TEE_CLEAR],
  failed: ["bad", "TEE ⚠ reply check failed", "This reply doesn't match its record: not signed by the attested key, not the text that was signed, or its receipt doesn't hold (another key, another reply, one served before this request was sent, or a model that wasn't verified). Its enclave is attested again before anything more is sent to it."],
  unchecked: ["warn", "TEE ⚠ reply not verified", "Not verified: no signed record of this reply could be read (this model's provider keeps none, as Chutes doesn't, or the check couldn't be made), its record came with no receipt this app could read (which is what says when a reply was served), or the reply couldn't be compared with it (changed by NanoGPT in a way that couldn't be told from the price it takes out), so nothing shows it came from the enclave that was attested. NanoGPT routes each request, and a model may be served elsewhere when its provider is busy." + TEE_CLEAR],
  checking: ["tee", "TEE, checking reply", "The reply is being checked against the record its attested enclave signed." + TEE_CLEAR],
};
// a TEE request with no reply to check (refused, stopped or cut short, or logged before replies were checked): sent
// while its model's attestation held, but nothing shows the attested enclave received it (SealedLore's, Nov 11 2026)
const TEE_UNPROVEN = "Not shown to reach the attested enclave: sent to the TEE model while its attestation held, but no reply's signed record shows the enclave received it, since no whole reply came back to check (it was refused, stopped or cut short), or it was logged before replies were checked. NanoGPT routes each request, and a model may be served elsewhere when its provider is busy." + TEE_CLEAR;

// how a request left this computer, as a chip [class, label] and what it means: a TEE one, its reply's check, or
// that there is none to show it reached the attested enclave. Who ran its model, where the user asked for it
// (Enclave checks; proxy.upstream_view, RedPill's word), goes beside a mark whose receipt the name rests on, never
// beside a failed one, and what that means in its tooltip
function sentChip(r) {
  if (r.sent === "tee" && REPLY[r.reply]) {
    const [chip, label] = REPLY[r.reply];
    const up = ["verified", "signed"].includes(r.reply) ? r.reply_upstream : null;
    return [chip, label + (up && up.name ? ` · run by ${up.label || up.name}` : ""),
      replyTip(r) + (r.reply_detail ? ` (${r.reply_detail})` : "") + (up && up.words ? `\n\n${up.words}` : "")];
  }
  const [chip, how] = SENT[r.sent] || SENT[""];
  const suite = r.sent === "sealed" && r.sealing ? ` · ${suiteWords(r)}` : "";
  return [chip, how + suite + (r.sent === "sealed" && r.service === "tinfoil" ? " (Tinfoil)" : ""),
    r.sent === "tee" ? TEE_UNPROVEN : r.sent === "chutes" ? chutesTip() : r.sent === "tinfoil-search" ? SEARCH_SEALED : ""];
}

// A TEE reply's tooltip, by whether its receipt was read under the attested keys and held (r.reply_receipt:
// proxy.py's tee_reply line), as for every reply verified or signed since Dec 30 2026 (DA Vibe Manager's teeTip).
// A line logged before may be verified by its key's signature alone: its tooltip says so, and what that shows; one
// logged before Nov 13 2026 doesn't say whether
// one was read, and its tooltip says that.
function replyTip(r) {
  const tip = REPLY[r.reply][2];
  if (!["verified", "signed"].includes(r.reply) || r.reply_receipt === true) return tip;
  if (r.reply_receipt !== false) return `${tip} Whether a receipt was read for this reply wasn't kept with it (it was logged by an earlier version).`;
  const compared = r.reply === "verified" ? "and the record is for the exact text that came back (the price RedPill puts at a reply's end, which NanoGPT takes out, put back first)"
    : "but the reply's text can't be compared with it (NanoGPT rebuilds this model's replies), so a change on the way here wouldn't show";
  return `Checked against the attested signing key: that key signed this reply's record, ${compared}. No receipt was read `
    + "(none came with the record, or the attestation kept no receipt keys to read one by). So for a model RedPill serves, "
    + "nothing here says the machine running the model was verified, or when the reply was served: the signature shows it "
    + "passed through the attested gateway. A reply checked today would read \"not verified\"." + TEE_CLEAR;
}

// The suite a sealed request went with, or an attestation's key seals with (llm/tinfoil_v3.py): Tinfoil V3's hpke-pq
// key, ML-KEM-768 with X25519, post-quantum (Tinfoil's direct path), or an X25519 key alone (NanoGPT's relay's; and
// any attestation or request logged before Dec 2026, which names none: "" then, for a request, said as nothing)
const POST_QUANTUM = "mlkem768-x25519";
function suiteWords(it) {
  return it.sealing === POST_QUANTUM || it.post_quantum === true ? "post-quantum" : "X25519 only";
}

// where a request went, in words, after its chip. A TEE one reached the attested enclave only as far as its reply's
// check shows (SealedLore's, Nov 11 2026): NanoGPT routes each request, and only a record the attested key signed
// shows that enclave received it. For most TEE models the enclave attested is RedPill's gateway ("attested")
function whereItWent(last) {
  if (last.sent === "sealed") {
    const suite = last.sealing ? `, ${suiteWords(last)}` : "";
    // on a plan, Tinfoil's proxy on this computer carries it (llm/tinfoil_plan.py)
    return (last.provider === "tinfoil-plan" ? "end-to-end encrypted to Tinfoil's verified router, on your plan"
      : last.service === "tinfoil" ? "end-to-end encrypted, straight to Tinfoil's verified router"
      : "end-to-end encrypted, to the verified enclave") + suite;
  }
  if (last.sent === "chutes") return "end-to-end encrypted, to an attested Chutes instance (partial privacy)";
  if (last.sent === "tee") {
    if (["verified", "signed"].includes(last.reply)) {
      // signed by a key of RedPill's gateway: a model it serves, or one Chutes serves (whose instances sign no
      // replies) that the gateway answered this time
      const gateway = last.attested === "gateway" || last.attested === "instances";
      return `received by the attested TEE${gateway ? " gateway" : ""}, through NanoGPT (which can read it)`;
    }
    if (last.reply === "checking") return "sent through NanoGPT (which can read it) while its attestation held; its reply is being checked";
    return "⚠ not shown to reach the attested enclave; sent through NanoGPT (which can read it)";
  }
  if (last.sent === "clear") return `unencrypted, to ${providerSaid(last.provider)}`;
  return "not sent";
}

// each session on DA Private Coder now: what it runs, where, and where its last request went
// what a session runs, in a line: its provider and the models it started with (default, Opus, Quick)
function sessionRuns(s, kind) {
  const [model, opus, quick] = (s.models || []).map((m) => shortModel(m, kind));
  const provider = s.provider === "custom" && s.service ? s.service : s.provider;
  if (!model) return provider ? `Runs on ${providerSaid(provider)}` : "Provider unknown";
  const more = [opus && opus !== model ? `Opus: ${opus}` : "", quick && quick !== model ? `Quick: ${quick}` : ""].filter(Boolean);
  return `Runs on ${provider ? providerSaid(provider) : "unknown provider"}: ${model}${more.length ? ` (${more.join(", ")})` : ""}`;
}

// requests refused here since the session's last answer, which went nowhere: said apart from where its answers come
// from (a refusal shown as its "last request" read as calls to Claude, Nov 2026). For a conversation that began in
// Claude Code as usual, why its summaries ask for that model first
function refusedSaid(s) {
  const r = s.refused;
  if (!r) return "";
  const n = r.count > 1 ? ` (${r.count} requests)` : "";
  const why = s.began_on && r.models.includes(s.began_on)
    ? ` This conversation began in Claude Code as usual, on ${s.began_on}: when it summarises itself, Claude Code asks `
      + "for that model first, then makes the summary on this session's own."
    : "";
  return `Refused ${r.t.slice(11, 16)}: ${r.models.join(", ")}${n}, nothing sent.${why}`;
}

function sessionsSection(st) {
  const list = st.sessions || [];
  const rows = list.map((s) => {
    const kind = SESSIONS.includes(s.kind) ? s.kind : "standard";
    const last = s.last?.sent ? s.last : s.answered || (s.refused ? null : s.last);
    const known = last && typeof last.sent === "string";
    const [chip, how, means] = known ? sentChip(last) : ["", "Privacy unknown", ""];
    const runs = sessionRuns(s, kind);
    return h("div", { class: "session" },
      h("div", { class: "row" }, h("b", {}, KINDS[s.kind]?.label || s.profile || "Session"),
        h("span", { class: "path", title: s.folder }, h("bdi", { dir: "ltr" }, s.folder || "?")),
        h("span", { class: "small muted" }, s.editor ? `in ${s.editor}` : "in a terminal")),
      h("div", { class: "small" }, runs),
      last ? h("div", { class: "small" }, `${last === s.answered ? "Last answer" : "Last request"} ${last.t.slice(11, 16)} · `,
        last.provider && last.provider !== s.provider ? `${providerSaid(last.provider)} · ` : "",
        last.model && last.model !== s.models?.[0] ? h("b", { class: "mono" }, last.model, " · ") : null,
        h("span", { class: `chip ${chip}`, title: means || (known ? whereItWent(last) : null) }, how),
        last.sent === "tee" ? " NanoGPT can read it." : last.sent === "clear" ? " The provider can read it." : "",
        last.asked_for ? ` (Claude Code asked for ${last.asked_for})` : "")
        : s.refused ? null : h("div", { class: "small muted" }, "No requests yet · privacy unknown"),
      s.refused ? h("div", { class: "small refused", title: s.refused.error || null }, refusedSaid(s)) : null,
      // an error the provider gave, after the last answer (out of credit, say): said as it came
      s.last && s.last.error && s.last.sent ? h("div", { class: "small bad-text" }, s.last.error) : null,
      s.began_on && !s.refused ? h("div", { class: "small muted" }, `Began in Claude Code as usual, on ${s.began_on}.`) : null,
      s.stops ? h("div", { class: "warnbox" }, h("b", {}, "Will stop at its next request: "), s.stops) : null);
  });
  return panel("running", ["Running now", list.length ? h("span", { class: "count" }, String(list.length)) : null,
    about("Running now", "The Claude Code sessions using DA Private Coder, what each runs on, and where its last answer came from.")],
    rows, h("div", { class: "small muted" }, list.length ? "Claude Code not listed here is normal Claude Code, on Anthropic's servers."
      : "No Claude Code sessions are using DA Private Coder. Any you have open is normal Claude Code, on Anthropic's servers."));
}

// "Normal Claude Code": the editor's own, untouched, on Anthropic's servers ("" in editor-folders.json)
const NORMAL = "Normal Claude Code (Anthropic)";
// a kind of session by its name; a profile of the settings file's own (a folder set to it with the commands:
// `daprivatecoder editor folder PATH work`) by the name it has there. With one in the list the page wasn't drawn at
// all (KINDS[…] of it was read), or it was shown as Private, the first of the choices (until Dec 2026)
const kindLabel = (k) => (KINDS[k] ? KINDS[k].label : `${k} (a profile of your settings file)`);
const kindName = (k) => k ? kindLabel(k) : "normal Claude Code";
const modelsOf = (k) => (KINDS[k] ? kindModels(k) : `the ${k} profile's models`);
// the choices of a folder's list, with the one it has now when that is no kind of session
function profileChoices(now, first = []) {
  return [...first, ...SESSIONS.map((k) => [k, KINDS[k].label]), ...(now && !SESSIONS.includes(now) ? [[now, kindLabel(now)]] : [])]
    .map(([v, l]) => h("option", { value: v, selected: v === now }, l));
}

// Claude Code in VSCodium and VS Code: each editor's switch, which folders use DA Private Coder there, and
// what every other folder uses
function editorSection(st) {
  if (!st.editors.length) return null;
  const f = st.folders;
  const names = [...new Set(st.editors.map((e) => e.name.replace(/ \(Flatpak\)$/, "")))];
  const set = (body, said) => act("POST", "/api/folder", body, said);

  // each editor's switch: off (normal everywhere), on (the folders below), or another program's (left alone)
  const switches = st.editors.map((e) => {
    const on = e.state === "on";
    return check(on || "optional", e.name,
      e.state === "other" ? `Off. ${e.name} starts Claude Code through another program (${e.value}), so DA Private Coder leaves it alone.`
        : !on ? "Off. Claude Code there is normal everywhere."
          : e.mode === PER_FOLDER ? "On. Claude Code there follows the folder list below."
            : `On, set by hand: every Claude Code session in ${e.name} is ${kindName(e.mode)}.`,
      e.state === "off" ? h("button", { class: "small", onclick: () => act("POST", "/api/editor", { name: e.name, on: true },
        `${e.name} now follows the folder list. It applies to new conversations.`) }, "Turn on") : null,
      on ? h("button", { class: "small", onclick: () => act("POST", "/api/editor", { name: e.name, on: false },
        `Claude Code in ${e.name} is normal everywhere again. Conversations that were using DA Private Coder stop at their next request.`) },
        "Turn off") : null);
  });

  // a folder's choice: a kind of session, or off the list (it then does as every other folder does)
  const rows = f.list.map((x) => {
    const [inherited, parent] = st.folder_inheritance?.[x.folder] || [f.other, ""];
    const after = `This folder then uses ${kindName(inherited)}${parent ? " from " + parent : ", like all other folders"}.`;
    return h("div", { class: "item" },
    h("span", { class: "path", title: x.folder }, h("bdi", { dir: "ltr" }, x.folder)),
    h("select", { class: `inline kind-${x.profile}`, "data-key": `folder:${x.folder}`, "aria-label": `What ${x.folder} runs`,
      onchange: (e) => {
        const profile = e.target.value;
        const apply = () => set({ folder: x.folder, profile }, `Saved. New conversations use ${modelsOf(profile)}.`);
        if (x.only) return apply();
        e.target.value = x.profile;
        confirmChange(`Change ${x.folder} to ${kindName(profile)}?`,
          "Folders inside it without their own rule will change too. " + (warningSaid(st, profile)?.said || ""), apply);
      } },
      profileChoices(x.profile)),
    h("label", { class: "tick small muted", title: "Ticked: every folder inside this one that isn't listed itself runs the same way. "
      + "Unticked includes this folder and its Claude Code worktrees." }, h("input", { type: "checkbox", checked: !x.only, "data-key": `inside:${x.folder}`,
      onchange: (e) => set({ folder: x.folder, profile: x.profile, only: !e.target.checked },
        e.target.checked ? "Saved. The folders inside it run the same way." : "Saved. This folder and its Claude Code worktrees keep this rule.") }), "folders inside too"),
    h("button", { class: "small ghost", title: `Remove from the list. ${after}`, "aria-label": `Remove ${x.folder}. ${after}`,
      onclick: () => confirmChange(`Remove ${x.folder}?`, after + (x.only ? "" : " Folders inside may change too."),
        () => set({ folder: x.folder, profile: "", inherited: [inherited, parent] }, `Removed. ${after}`)) }, "×"));
  });

  // a folder typed or chosen here goes on the list as Private: the safe choice, changed in its row
  const add = () => set({ folder: S.drafts.editorFolder || "", profile: "private" },
    "Added as Private. New conversations there use private models.")
    .then((done) => { if (done) { delete S.drafts.editorFolder; render(); } });
  const addInput = h("input", { type: "text", class: "mono", value: S.drafts.editorFolder || "", "data-key": "editor.add", "aria-label": "Add a folder",
    placeholder: st.can_choose_folder ? "Add a folder: type its path, or Choose…" : "Add a folder: type its path",
    oninput: (e) => { S.drafts.editorFolder = e.target.value; }, onkeydown: (e) => { if (e.key === "Enter") add(); } });
  const addRow = h("div", { class: "row" }, addInput,
    st.can_choose_folder ? h("button", { class: "small", onclick: () => once("choose", () => guarded(async () => {
      const { folder: picked } = await api("POST", "/api/choose-folder", { start: S.drafts.editorFolder || "" });
      if (picked) { S.drafts.editorFolder = picked; render(); }
    })) }, "Choose…") : null,
    h("button", { class: "small", onclick: add }, "Add"));

  const other = h("div", { class: "item other" }, h("span", { class: "path plain" }, "All other folders"),
    h("select", { class: "inline", "data-key": "editor.other", "aria-label": "What all other folders run", onchange: (e) => set({ other: e.target.value },
      `Saved. New conversations in all other folders use ${e.target.value ? modelsOf(e.target.value) : "normal Claude Code"}.`) },
      profileChoices(f.other, [["", NORMAL]])));

  const on = st.editors.some((e) => e.state === "on" && e.mode === PER_FOLDER);
  return panel("editor", [`Claude Code in ${names.join(" and ")}`,
    about(`Claude Code in ${names.join(" and ")}`, "Choose which folders' Claude Code uses DA Private Coder, each with the folders "
      + "inside it or on its own. A new folder opened from Start includes its Claude Code worktrees. Existing folders keep their scope. Turn DA Private Coder on in each "
      + "editor for the list to apply there.",
    "Changes apply to new conversations. A conversation already open in a folder whose setting changes stops at its next "
      + "request: open a new Claude Code tab to continue.")],
    switches,
    f.error ? h("div", { class: "warnbox" }, f.error) : null,
    on ? null : h("div", { class: "warnbox" }, `DA Private Coder is off in ${names.length > 1 ? "both editors" : names[0]}, so this list isn't used yet. Turn it on above.`),
    h("div", { class: "folders", "data-scroll": "folder-list" }, rows), other,
    SESSIONS.includes(f.other) ? warningOf(st, f.other) : null,
    addRow);
}

// ------------------------------------------------------------------ the enclaves

// a TEE attestation that held, as its chip names it (manager.tee_attestations, proxy.attested_as: "TEE gateway
// attested" for RedPill's gateway); one logged before Nov 11 2026 doesn't say what was attested
function attestedAs(t) {
  return t.attested_as || (t.level === "full" ? "TEE attested" : "TEE attested, only in part");
}

// the check under way stopped (manager.stop_checks): what it waits on is let go of, and nothing it finds is kept. Until
// Nov 2026 a check had no Stop, and every Check button waited on it
function stopCheck() {
  S.stopping = true;
  render();
  return guarded(() => api("POST", "/api/check", { stop: true }));
}
// beside the spinner of the check under way
function stopButton() {
  return h("button", { disabled: S.stopping, onclick: stopCheck, title: "Stop this check: nothing it finds is kept" },
    S.stopping ? "Stopping…" : "Stop");
}

// what Tinfoil's router's last check was, and how a session checks it (llm/tinfoil_direct.py): Tinfoil's V3
// document, from the endpoint's own host and checked on this computer, then the connection pinned to the TLS key it
// binds; done again once five minutes old, or once past the time the document says it holds until
function tinfoilChecked(ta, plan = false) {
  const at = ta.t ? ta.t.slice(0, 16).replace("T", " ") : "";
  const until = ta.expires_at ? ` Document expiry ${ta.expires_at.slice(0, 16).replace("T", " ")} UTC.` : "";
  if (ta.error) return `Check failed ${at}. ${ta.error}`;
  return `Last checked ${at}.${until} A session on Tinfoil checks Tinfoil's V3 attestation before sending a request. `
    + "The document is checked on this computer and each request is sealed to the key it names. "
    + (plan ? "This check goes through the local proxy, which pins the router's TLS key. "
      : "This check goes directly to Tinfoil. Private Coder pins the router's TLS key. ")
    + "Sessions check again after five minutes, or sooner if the document expires.";
}

function verifySection(st) {
  const a = st.attestation;
  const tee = st.config && st.config.profiles.tee;
  // `service`: "tinfoil" (Tinfoil's router, reached directly) or "chutes" (with `model`, its instances, without the key)
  const run = (model, service = "") => guarded(async () => {
    S.checking = model || service || "private"; S.stopping = false; render();
    try {
      const { attestation } = await api("POST", "/api/check", { ...(model ? { model } : {}), ...(service ? { service } : {}) });
      const n = ++S.asked;
      take(n, await api("GET", "/api/state"));
      toast(model ? `${model}: ${attestedAs(attestation)}.` : service === "tinfoil" ? "Tinfoil's router is verified."
        : "The enclave is verified.", "ok", 4000);
    } catch (e) {
      if (service === "tinfoil" && !S.stopping) await guarded(refresh);
      if (!S.stopping) throw e;
      toast("The check was stopped: nothing it finds is kept.", "info", 4000);      // asked for: not a failure
    } finally { S.checking = ""; S.stopping = false; render(); }
  });
  const when = (t) => (t ? h("span", { class: "muted" }, `${t.slice(0, 16).replace("T", " ")}: `) : null);
  // a check's button, with its spinner and Stop while it runs (`key`: what S.checking holds then)
  const button = (key, label, start, more = {}) => [h("button", { class: "small", disabled: Boolean(S.checking), ...more, onclick: start },
    S.checking === key ? "Checking…" : label), S.checking === key ? [h("span", { class: "spinner" }), stopButton()] : null];
  // an enclave: what it is, whether its last check held, what that found (`found`: an attestation) and its Check button
  const enclave = (name, found, unchecked, explained, ...check) => {
    const expired = found?.expires_at && Date.parse(found.expires_at) <= Date.now();
    const status = !found ? "not checked yet" : found.error ? "check failed" : expired ? "expired"
      : `verified · ${suiteWords(found)}`;
    return h("div", { class: "attest" },
      h("div", { class: "row" }, h("b", {}, name), about(name, found && found.summary, ...explained), h("span", { class: "grow" }), ...check),
      h("div", { class: `small${!found ? " muted" : found.error ? " bad-text" : ""}` },
        h("span", { class: `chip ${!found ? "" : found.error || expired ? "bad" : "ok"}` }, status), " ",
        ...(!found ? [unchecked] : [
          found.enclave ? h("bdi", { class: "mono" }, found.enclave, " · ") : null,
          h("span", { class: "nobr" }, (found.t || "").slice(0, 16).replace("T", " ")),
          found.expires_at ? [" · ", h("span", { class: "nobr" }, `${expired ? "expired" : "expires"} ${found.expires_at.slice(0, 16).replace("T", " ")} UTC`)] : "",
          found.error ? " · " + found.error : ""])),
      found?.summary ? h("div", { class: "small found" }, found.summary) : null,
      found?.key_sha256 ? h("div", { class: "fingerprint", title: `The enclave's key fingerprint (SHA-256): ${found.key_sha256}` },
        `Key SHA-256 ${found.key_sha256}`) : null);
  };
  const ta = st.tinfoil_attestation;
  const onTinfoil = serviceOf(st, "private") === "tinfoil";
  const plan = onPlan(st);
  const tinfoil = onTinfoil || ta ? enclave(plan ? "Tinfoil router · plan proxy" : "Tinfoil router · direct", ta,
    plan ? "Checks the router used by this run of the proxy." : "Free, no key. A session on Tinfoil checks it before sending anything.",
    ["Preliminary.", ta ? tinfoilChecked(ta, plan) : ""], ...button("tinfoil", "Check now", () => run("", "tinfoil"),
      { disabled: Boolean(S.checking) || (plan && st.proxy?.run !== "running") })) : null;
  // NanoGPT's, unless private sessions run on Tinfoil and it was never checked: nothing of theirs uses it then
  const nano = onTinfoil && !a ? null : enclave("NanoGPT private", a, "Free. Every session checks it before sending anything.",
    ["Every session checks it before sending anything, and every five minutes after that."],
    ...button("private", "Check now", () => run("")));
  // the TEE profile's model: NanoGPT's shows its attestation to someone with a key; Chutes' public evidence, for a nonce
  // of ours, to anyone (a session checks each instance's key too)
  const chutes = serviceOf(st, "tee") === "chutes";
  const teeButton = tee && chutes ? button(tee.model, "Check now", () => run(tee.model, "chutes"),
    { title: "Chutes' public evidence for a nonce of ours, checked here: no key is sent" })
    : tee && /^tee\//i.test(tee.model) ? button(tee.model, "Check now", () => run(tee.model), { disabled: Boolean(S.checking) || !st.key.stored,
      title: st.key.stored ? null : "NanoGPT only shows a TEE model's attestation to someone with an API key" }) : [];
  // each TEE model's last attestation: what was attested ("TEE gateway attested": RedPill's gateway, not the
  // machine that runs the model), then what that leaves to someone's word; what was found, and what each shortfall
  // costs (manager.tee_attestations: llm/tee.py SHORTFALL_COSTS), behind its ⓘ
  // the profile's own model first, however long ago: left out behind newer ones, it read as not checked
  const own = (t) => Number(Boolean(tee) && t.model === tee.model);
  const last = [...(st.tee_attestations || [])].sort((x, y) => own(y) - own(x)).slice(0, 4);
  const teeRows = last.map((t) => h("div", { class: "attest" },
    h("div", { class: "row" }, h("b", {}, t.model), t.error ? null : about(t.model, t.summary, ...(t.costs || [])), h("span", { class: "grow" }),
      ...(own(t) ? teeButton : [])),
    h("div", { class: `small${t.error ? " bad-text" : ""}` }, h("span", { class: `chip ${t.error ? "bad" : t.level === "full" ? "ok" : "tee"}` },
      t.error ? "failed" : attestedAs(t)), " ", when(t.t), t.error || t.what || t.summary)));
  if (tee && !last.some(own)) teeRows.unshift(h("div", { class: "attest" },
    h("div", { class: "row" }, h("b", {}, tee.model), h("span", { class: "grow" }), ...teeButton),
    h("div", { class: "small muted" }, h("span", { class: "chip" }, "not checked yet"), " ", "A TEE session checks it before sending it anything.")));
  return panel("verify", ["Enclave checks", about("Enclave checks", "A session checks the enclave of what it runs on before sending it "
    + "anything: a private model's again every five minutes, a TEE model's every 15. Check now does the same without a session.")],
    ...(onTinfoil ? [tinfoil, nano] : [nano, tinfoil]),
    teeRows,
    // Name the provider behind each TEE reply (config.py tee_name_upstreams): off by default, and what it does said
    // beside it (SealedLore's, the author's, Nov 11 2026): the one request that goes to RedPill directly, not through
    // NanoGPT. Running sessions follow it from their next reply
    st.config ? h("div", { class: "radio" }, h("label", { class: "tick" }, h("input", { type: "checkbox", checked: Boolean(st.config.tee_name_upstreams),
      "data-key": "tee.names", onchange: (e) => act("POST", "/api/tee-names", { on: e.target.checked }, e.target.checked
        ? "TEE replies name the provider that ran them, from the next one." : "Nothing more is asked of api.redpill.ai.") }),
      "Name the provider behind each TEE reply"), about("Name the provider behind each TEE reply", st.tee_upstreams_note),
      h("span", { class: "small muted" }, "Asks api.redpill.ai, which sees your internet address.")) : null);
}

// ------------------------------------------------------------------ usage

// how each request left this computer (manager.py's "sent"): sealed to the enclave, to an attested TEE
// through NanoGPT, in the clear (a search, a standard session's models), or not at all (refused here first).
// A TEE request shows its reply's check (REPLY); one with no reply to check isn't shown to have reached the
// attested enclave, and says so rather than "TEE" (SealedLore's, Nov 11 2026)
const SENT = {
  sealed: ["private", "sealed"], chutes: ["tee", "sealed (Chutes, partial)"],
  tee: ["warn", "TEE ⚠ not shown to reach the enclave"], clear: ["warn", "clear"], "": ["", "not sent"],
  "tinfoil-search": ["tee", "sealed to Tinfoil"],
};
// a search on Tinfoil (llm/tinfoil_search.py): sealed as far as its enclave, no further
const SEARCH_SEALED = "End-to-end encrypted to Tinfoil's verified search server, which passes the query to Exa, a search company. Exa reads "
  + "the query, not who asked, and keeps nothing (zero data retention).";
// what a request sealed to a Chutes instance was (llm/privacy.py CHUTES_NOTE, in short)
function chutesTip() {
  return "End-to-end encrypted to one Chutes instance (preliminary), whose Intel TDX attestation, for our nonce, binds the "
    + "key it was sealed to. Partial privacy: that only the model can read it rests on software Chutes signs (its closed "
    + "aegis library, admitted by Chutes' signature, not measured). Its reply streamed, each piece held to its number.";
}

// Usage's heading: what today and this month cost, and how many requests today
function usageSaid(u) {
  const n = u.requests_today;
  return `${money(u.today) || "$0.00"} today (${n} request${n === 1 ? "" : "s"}) · ${money(u.month) || "$0.00"} this month`;
}

function usageSection(st) {
  const u = st.usage;
  const rows = u.last.flatMap((r) => {
    const [chip, how, means] = sentChip(r);
    const where = r.provider && r.provider !== "nanogpt" ? ` · ${providerSaid(r.provider)}` : "";
    const what = r.kind === "search"
      ? `web search${r.what ? `, ${r.what}` : ""}${r.results !== null && r.results !== undefined ? ` · ${r.results} results` : ""}`
      : r.what + (r.kind === "vision" ? " (image)" : "") + (r.check ? " (auto mode check)" : "") + where;
    const wait = r.waited ? (r.waited < 1 ? "<1 s" : `${Math.round(r.waited)} s`) : "—";
    const detail = `${r.t} · Wait ${wait} · In ${tokens(r.input)} · Cached ${tokens(r.cached)} · Out ${tokens(r.output)}`;
    const row = h("tr", { class: r.error ? "bad has-note" : "" },
      h("td", { class: "when" }, r.t.slice(5, 16)),
      h("td", { class: "what", title: what
        + (r.refused ? `\nRefused ${r.refused} time${r.refused === 1 ? "" : "s"} for the provider's limit, then asked again` : "")
        + (r.asked_for ? `\nClaude Code asked for ${r.asked_for}` : "") },
        h("span", { class: "wide-model" }, what),
        h("details", { class: "compact-model" }, h("summary", {}, what), h("div", {}, detail))),
      h("td", {}, h("span", { class: `chip ${chip}`, title: means || null }, how)),
      h("td", { class: "num wait", title: "Time waiting for a turn" }, wait),
      h("td", { class: "num tokens" }, tokens(r.input)),
      h("td", { class: "num tokens" }, tokens(r.cached)),
      h("td", { class: "num tokens" }, tokens(r.output)),
      h("td", { class: "num", title: r.estimated ? "estimated from the provider's listed prices" : "" },
        money(r.cost, true) + (r.estimated ? "~" : "")));
    // what went wrong, under it and wrapped: a column of its own would be off the window's edge
    return r.error ? [row, h("tr", { class: "bad note" }, h("td", { colspan: "8" }, r.error))] : [row];
  });
  return panel("usage", ["Usage", h("span", { class: "said" }, usageSaid(u)),
    about("Usage", "Each request, its tokens and its cost, never its content. The request log's address is in Setup.",
      "Sealed: end-to-end encrypted. TEE: to an attested enclave (for most TEE models RedPill's gateway, which passes it on to "
      + "the machine running the model), through NanoGPT, which can read it. Clear: unencrypted, readable by the provider. Not "
      + "sent: stopped on this computer.",
      "Each TEE reply is checked against the record its enclave signed: verified (the same, byte for byte), signed "
      + "(its text couldn't be compared), ⚠ not verified (no record could be read), or ⚠ check failed. Only a verified "
      + "or signed reply shows its request reached the attested enclave: one with no reply to check is ⚠ not shown to "
      + "reach it. Hover over a mark for what in it is the gateway's word.")],
    rows.length ? h("table", { class: "usage" },
      h("thead", {}, h("tr", {}, ["When", "Model", "Sent", "Wait", "In", "Cached", "Out", "Cost"].map((c, i) =>
        h("th", { class: ["when", "", "", "wait", "tokens", "tokens", "tokens", ""][i] }, c)))),
      h("tbody", {}, rows)) : h("div", { class: "small muted" }, "Nothing yet. Each request's cost will show here, never its content."));
}

// ------------------------------------------------------------------ the page

// The panels and where they stand: Start, what runs now and the enclaves on the left; the settings beside them, over the
// editor's folders and usage, and what is set up: Tinfoil's proxy, where it is used, and Setup. Setup comes first, across the
// window, if it was still needed when the window opened, with the proxy beside it and the enclaves in its place. In a narrow
// window they follow one another in this order (style.css)
function layout(setupFirst, section) {
  const box = (name, ...inside) => h("div", { class: name }, ...inside);
  const setup = () => [section("proxy"), section("setup")];
  return [setupFirst ? box("first", ...setup().reverse()) : null,
    box("left", section("start"), section("sessions"), setupFirst ? null : section("verify")),
    box("main", section("models"),
      box("lower", box("mid", section("editor"), section("usage")), box("side", ...(setupFirst ? [section("verify")] : setup()))))]
    .filter(Boolean);
}

function render() {
  const st = S.state;
  if (!st) return;
  applyTheme(st.theme);
  renderTop(st);
  renderBar(st);
  const page = $("#page");
  // where Setup goes is settled once, as the window opens: choosing a provider there whose key isn't stored yet
  // (Tinfoil, say) made it needed again and moved the whole section to the top, and back on choosing NanoGPT
  if (S.setupFirst === null) S.setupFirst = needsSetup(st);
  const sections = { setup: setupSection, start: startSection, proxy: proxySection, sessions: sessionsSection, editor: editorSection,
    models: modelsSection, verify: verifySection, usage: usageSection };
  const scroll = page.scrollTop, scrolled = scrollsAt(page), focused = fieldAt(page, document.activeElement);
  const expanded = new Set([...page.querySelectorAll(".compact-model[open]")].map((el) => el.parentNode.title + el.lastChild.textContent));
  page.className = S.setupFirst ? "setup-first" : "";
  page.replaceChildren(...layout(S.setupFirst, (name) => sections[name](st)));
  if (expanded.size) for (const el of page.querySelectorAll(".compact-model")) {
    if (expanded.has(el.parentNode.title + el.lastChild.textContent)) el.open = true;
  }
  page.scrollTop = scroll;
  scrollsBack(page, scrolled);
  fieldBack(page, focused);
  watchProxy();
}

// where each panel is scrolled to, by its name: the page is drawn anew at every look, and a list of requests being read
// went back to its top
function scrollsAt(page) {
  return Object.fromEntries([...page.querySelectorAll("[data-scroll]")].map((el) => [el.dataset.scroll, el.scrollTop]));
}
function scrollsBack(page, at) {
  for (const el of page.querySelectorAll("[data-scroll]")) if (at[el.dataset.scroll]) el.scrollTop = at[el.dataset.scroll];
}

// The field with the focus, by its name (data-key: which setting of which kind of session it is), and where in its
// text the cursor was: the page is drawn anew, and the same field is given them back. The list of models arriving as
// the window opened took the focus from the project folder being typed, and the rest of the path went nowhere; a list
// changed with the keyboard lost it too (until Nov 2026). By its name, not its place: with three kinds of session side
// by side, a list arriving for one adds fields before another's, and the next key would have changed that one instead.
const FIELDS = "input, select, textarea";
function fieldAt(page, el) {
  if (!el || !el.matches || !el.matches(FIELDS) || !page.contains(el) || !el.dataset.key) return null;
  let start = null, end = null;
  try { start = el.selectionStart ?? null; end = el.selectionEnd ?? null; } catch { /* a field without a cursor */ }
  return { key: el.dataset.key, start, end };
}
function fieldBack(page, at) {
  const el = at && [...page.querySelectorAll(FIELDS)].find((f) => f.dataset.key === at.key);
  if (!el) return;
  el.focus({ preventScroll: true });
  if (at.start !== null) try { el.setSelectionRange(at.start, at.end); } catch { /* a field without a cursor */ }
}

async function refresh() {
  const n = ++S.asked;
  take(n, await api("GET", "/api/state"));
}

// a kind's list of models, asked for unless it is there or on its way (not while drawing), by whatever shows it: until
// Nov 2026 choosing a kind showed its settings without asking for its list, and "Loading…" stayed for good
function wantModels(tab) {
  if (S.models[tab] || S.modelsLoading[tab]) return;
  S.modelsLoading[tab] = -1;
  setTimeout(() => loadModels(tab), 0);
}

// a profile's list of models. Only the last one asked for is kept: the list of an
// address left behind, slower to answer (one that never did, after 30 s), came after the new address's and put its
// error in its place (until Nov 2026). While one is on its way, its column says so (S.modelsLoading)
async function loadModels(profile, fresh = false) {
  const n = ++S.modelsAsked;
  S.modelsLoading[profile] = n;
  let models = [], error = "";
  try {
    models = (await api("GET", `/api/models?profile=${encodeURIComponent(profile)}${fresh ? "&fresh=1" : ""}`)).models;
  } catch (e) {
    error = e.message;
  }
  if (S.modelsLoading[profile] !== n) return;         // asked for again since: that answer is the one shown
  delete S.modelsLoading[profile];
  S.models[profile] = models;
  S.modelsError[profile] = error;
  render();
}

$("#refresh-btn").addEventListener("click", () => guarded(async () => { S.hosts = {}; await refresh();
  // the lists shown, of the kinds whose list was asked for
  await Promise.all(Object.keys(S.models).map((kind) => loadModels(kind, true))); }));
// what an ⓘ says is put away by a click elsewhere, Escape, or the window made another size
document.addEventListener("pointerdown", (e) => { if (!(e.target instanceof Element) || !e.target.closest("#about, .about")) closeAbout(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeAbout(); });
window.addEventListener("resize", closeAbout);

// A link or a file dropped on the window would load in its place: in the app window, a web page (or a
// file) where DA Private Coder's was, as if it were the app's. Every drop is cancelled, but for words
// dropped into a text field, which go into it as typed ones would.
function intoField(e) {
  const types = [...((e.dataTransfer && e.dataTransfer.types) || [])];
  return e.target instanceof Element && Boolean(e.target.closest("input, textarea")) && !types.includes("Files");
}
for (const kind of ["dragover", "drop"]) {
  document.addEventListener(kind, (e) => { if (!intoField(e)) e.preventDefault(); });
}
// whether the user is in the middle of something the page would lose if drawn again: a field or a
// list with the focus, or a key typed and not yet saved
// Only while the window itself has the focus: a field keeps the page's focus when the user goes elsewhere, and is
// given it back each time the page is drawn (fieldBack), so after Enter in the folder field, or a list changed, no
// look was made again until something else in the window was clicked: the session just started never showed under
// Running now (until Dec 2026). Drawn again meanwhile, a field keeps what is typed in it and its cursor. And a key
// typed counts where it can be seen: one left in a Replace field put away again stopped every look for good.
function editing() {
  const a = document.activeElement;
  if (document.hasFocus() && a && $("#page").contains(a) && a.matches("input, select, textarea")) return true;
  return [...document.querySelectorAll("#page input[type=password]")].some((i) => i.value && !i.closest(".hidden"));
}

// usage and the editor's settings can change outside the window: looked at again now and then, but never while the
// last look is still on its way (one slow behind a keyring that didn't answer started another every 20 s, each waiting
// on a worker of the server's, until there were none left: until Nov 2026)
let looking = null;
let lookOut = false;
async function lookAgain() {
  if (lookOut || document.hidden || editing()) return;
  lookOut = true;
  try { await guarded(refresh); } finally { lookOut = false; }
}
function begin() {
  looking = setInterval(lookAgain, 20000);
  guarded(refresh);              // the lists of models are asked for by what shows them (wantModels)
}
// in a browser opened on a one-time code: the token first, for it (launchToken)
if (!LAUNCH) begin();
else launchToken(LAUNCH).then((t) => { TOKEN = t; begin(); }, (e) => {
  document.body.replaceChildren(h("div", { class: "section" }, h("h3", {}, "This link can't open DA Private Coder."),
    h("p", { class: "lead" }, e.message)));
});

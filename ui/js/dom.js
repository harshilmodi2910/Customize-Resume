// Small helpers shared by every screen: an element builder, a fetch wrapper,
// toasts and a busy indicator. No framework.

/**
 * h("div.card#main", {onclick, dataset, ...}, child, [children], "text")
 * Attributes starting with "on" become listeners. null/false children are skipped.
 */
export function h(tag, attrs, ...children) {
  if (attrs == null || typeof attrs !== "object" || attrs instanceof Node || Array.isArray(attrs)) {
    children.unshift(attrs);
    attrs = {};
  }
  const [, name = "div", rest = ""] = tag.match(/^([a-z0-9-]*)(.*)$/i);
  const el = document.createElement(name || "div");
  for (const part of rest.match(/[.#][^.#]+/g) || []) {
    if (part[0] === ".") el.classList.add(part.slice(1));
    else el.id = part.slice(1);
  }
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (k === "class") el.className = [el.className, v].filter(Boolean).join(" ");
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k in el && typeof v !== "string") el[k] = v;
    else if (v === true) el.setAttribute(k, "");
    else if (k === "value" || k === "checked") el[k] = v;
    else el.setAttribute(k, v);
  }
  append(el, children);
  return el;
}

function append(el, kids) {
  for (const c of kids) {
    if (c == null || c === false) continue;
    if (Array.isArray(c)) append(el, c);
    else el.append(c instanceof Node ? c : String(c));
  }
}

/** Replace the contents of el with the given children. */
export function mount(el, ...children) {
  el.replaceChildren();
  append(el, children);
  return el;
}

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

function detailText(detail) {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    // FastAPI validation errors
    return detail.map(d => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ");
  }
  return JSON.stringify(detail);
}

/** fetch wrapper: JSON in, JSON out, errors thrown as ApiError with the server's message. */
export async function api(path, { method = "GET", body, form } = {}) {
  const opts = { method, headers: {} };
  if (form) opts.body = form;
  else if (body !== undefined) {
    opts.body = JSON.stringify(body);
    opts.headers["Content-Type"] = "application/json";
  }
  let res;
  try {
    res = await fetch(path, opts);
  } catch {
    throw new ApiError(0, "Could not reach the app server. Is `tailor serve` still running?");
  }
  const type = res.headers.get("content-type") || "";
  const data = type.includes("json") ? await res.json() : await res.text();
  if (!res.ok) {
    const msg = data && data.detail ? detailText(data.detail) : `${res.status} ${res.statusText}`;
    throw new ApiError(res.status, msg);
  }
  return data;
}

export function toast(message, kind = "") {
  const host = document.getElementById("toasts");
  const t = h("div.toast", { class: kind, role: kind === "bad" ? "alert" : "status" }, message);
  host.append(t);
  while (host.children.length > 3) host.firstChild.remove();
  setTimeout(() => t.remove(), kind === "bad" ? 7000 : 3500);
}

export function spinner(text) {
  return h("span.busy", h("span.spinner", { "aria-hidden": "true" }), text);
}

/**
 * Run an async action with a button disabled and its label swapped for a spinner.
 * Errors become a red toast; the result (or undefined on error) is returned.
 */
export async function withBusy(button, label, fn, errorHost = null) {
  const old = [...button.childNodes];
  button.disabled = true;
  if (label) mount(button, h("span.spinner", { "aria-hidden": "true" }), label);
  if (errorHost) mount(errorHost);
  try {
    return await fn();
  } catch (e) {
    // Long messages (a missing font, LibreOffice, OpenRouter) stay on the page; short ones toast.
    if (errorHost) mount(errorHost, errorNote(e));
    else toast(e.message || String(e), "bad");
    return undefined;
  } finally {
    button.disabled = false;
    mount(button, old);
  }
}

/** A red note that stays until dismissed, for errors the user has to act on. */
export function errorNote(e) {
  const note = h("div.note.bad", { role: "alert" },
    h("div.msg", h("strong", "That did not work. "), e.message || String(e)),
    h("button.ghost.small", { type: "button", "aria-label": "Dismiss", onclick: () => note.remove() }, "Dismiss"));
  return note;
}

export function pageHead(title, lede, ...actions) {
  return h("div.page-head",
    h("div", h("h1", title), lede && h("p.lede", lede)),
    actions.length ? h("div.row", actions) : null);
}

export function emptyState(title, text, ...actions) {
  return h("div.card.empty", h("h2", title), h("p", text), actions.length > 0 && h("div.row", { style: { justifyContent: "center", marginTop: "18px" } }, actions));
}

export function fmtDate(iso) {
  const d = new Date(iso);
  return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) +
    " " + d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}

/** Text with the given terms wrapped in <strong>, matched on word boundaries, case-insensitive. */
export function boldTerms(text, terms) {
  if (!terms || !terms.length) return [text];
  const esc = terms.map(t => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).sort((a, b) => b.length - a.length);
  const re = new RegExp(`(?<![\\w])(${esc.join("|")})(?![\\w])`, "gi");
  const out = [];
  let last = 0;
  for (const m of text.matchAll(re)) {
    if (m.index > last) out.push(text.slice(last, m.index));
    out.push(h("strong", m[0]));
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

/** Word-level diff (LCS over tokens). Returns nodes for the new text with <ins>/<del>. */
export function wordDiff(a, b) {
  const A = a.split(/(\s+)/).filter(Boolean);
  const B = b.split(/(\s+)/).filter(Boolean);
  const n = A.length, m = B.length;
  if (n * m > 250000) return [b]; // too big to bother; never happens for bullets
  const dp = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--)
    for (let j = m - 1; j >= 0; j--)
      dp[i][j] = A[i] === B[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
  const out = [];
  const push = (kind, tok) => {
    const last = out[out.length - 1];
    if (last && last.kind === kind) last.text += tok;
    else out.push({ kind, text: tok });
  };
  let i = 0, j = 0;
  while (i < n && j < m) {
    if (A[i] === B[j]) { push("same", A[i]); i++; j++; }
    else if (dp[i + 1][j] >= dp[i][j + 1]) push("del", A[i++]);
    else push("ins", B[j++]);
  }
  while (i < n) push("del", A[i++]);
  while (j < m) push("ins", B[j++]);
  return out.map(p => {
    // Whitespace-only changes are noise.
    if (p.kind !== "same" && !p.text.trim()) return p.kind === "del" ? "" : p.text;
    if (p.kind === "ins") return h("ins", p.text);
    if (p.kind === "del") return h("del", p.text);
    return p.text;
  });
}

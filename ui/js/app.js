// App shell: hash router, theme toggle and the status bar.
import { api, h, mount } from "./dom.js";
import * as master from "./screens/master.js";
import * as newApp from "./screens/new.js";
import * as fit from "./screens/fit.js";
import * as review from "./screens/review.js";
import * as exportScreen from "./screens/export.js";
import * as history from "./screens/history.js";

const view = document.getElementById("view");
export const state = { status: null };

const routes = [
  [/^#\/master$/, () => master.render(view), "master"],
  [/^#\/new$/, () => newApp.render(view), "new"],
  [/^#\/history$/, () => history.render(view), "history"],
  [/^#\/run\/([\w-]+)\/fit$/, m => fit.render(view, m[1]), "history"],
  [/^#\/run\/([\w-]+)\/review$/, m => review.render(view, m[1]), "history"],
  [/^#\/run\/([\w-]+)\/export$/, m => exportScreen.render(view, m[1]), "history"],
];

let renderToken = 0;
/** Lets a screen know whether the user has moved on while it was waiting on the server. */
export function currentToken() { return renderToken; }

async function route() {
  const hash = location.hash || "";
  const match = routes.find(([re]) => re.test(hash));
  if (!match) {
    const st = await refreshStatus();
    location.replace(st && st.master ? "#/new" : "#/master");
    return;
  }
  const [re, fn, nav] = match;
  for (const a of document.querySelectorAll(".nav a"))
    a.classList.toggle("active", a.dataset.nav === nav);
  const token = ++renderToken;
  mount(view, h("div.muted", { style: { padding: "40px 0" } }, h("span.spinner", { "aria-hidden": "true" }), " Loading"));
  try {
    await fn(hash.match(re));
  } catch (e) {
    if (token !== renderToken) return;
    mount(view, h("div.card.empty", h("h2", "Something went wrong"), h("p", e.message || String(e))));
  }
  if (token === renderToken) {
    window.scrollTo(0, 0);
    view.focus({ preventScroll: true });
  }
}

export async function refreshStatus() {
  const bar = document.getElementById("statusbar");
  try {
    state.status = await api("/api/status");
  } catch (e) {
    mount(bar, h("span.pill.bad", "Offline"), e.message);
    return null;
  }
  const s = state.status, notes = [];
  if (!s.api_key) notes.push([h("span.pill.warn", "No API key"), "Set OPENROUTER_API_KEY in .env, then restart the server. Analyze and rewrite need it."]);
  if (!s.libreoffice) notes.push([h("span.pill.warn", "No LibreOffice"), "PDF export needs LibreOffice. The .docx still exports."]);
  mount(bar, notes.map(n => h("div", n)));
  return s;
}

/** Stepper for a run: Fit, Review, Export. */
export function stepper(runId, active) {
  const steps = [["fit", "Fit and missing skills"], ["review", "Review bullets"], ["export", "Export"]];
  const at = steps.findIndex(s => s[0] === active);
  return h("nav.stepper", { "aria-label": "Steps" },
    steps.map(([key, label], i) => h("a", {
      href: `#/run/${runId}/${key}`,
      class: i === at ? "active" : i < at ? "done" : "",
      "aria-current": i === at ? "step" : null,
    }, label)));
}

// ----- theme -----
const toggle = document.getElementById("themeToggle");
function effectiveTheme() {
  return document.documentElement.dataset.theme ||
    (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
}
function syncToggle() {
  const dark = effectiveTheme() === "dark";
  toggle.setAttribute("aria-label", dark ? "Switch to light theme" : "Switch to dark theme");
  toggle.title = toggle.getAttribute("aria-label");
  toggle.innerHTML = dark
    ? '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><circle cx="12" cy="12" r="4.5" fill="currentColor"/><g stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></g></svg>'
    : '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="M12 3a9 9 0 1 0 9 9 7 7 0 0 1-9-9z" fill="currentColor"/></svg>';
}
toggle.addEventListener("click", () => {
  const next = effectiveTheme() === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  localStorage.setItem("theme", next);
  syncToggle();
});
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", syncToggle);
syncToggle();

window.addEventListener("hashchange", route);
refreshStatus().then(route);

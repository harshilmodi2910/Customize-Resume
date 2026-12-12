// History: every run, newest first. Reopen into Fit, Review or Export.
import { api, emptyState, fmtDate, h, mount, pageHead, toast, withBusy } from "../dom.js";

export async function render(view) {
  const runs = await api("/api/runs");
  if (!runs.length) {
    mount(view, pageHead("History"),
      emptyState("No applications yet", "Each tailored resume you make is kept here with the exact master it was built from.",
        h("a.btn.primary", { href: "#/new" }, "New application")));
    return;
  }

  const tbody = h("tbody");
  const table = h("table.runs",
    h("thead", h("tr", ["Company", "Role", "Created", "Fit", "Files", ""].map(t => h("th", { scope: "col", class: t === "Created" ? "col-date" : null }, t)))),
    tbody);

  for (const r of runs) {
    const del = h("button.ghost.small.danger", { type: "button", "aria-label": `Delete run for ${r.company || "no company"}` }, "Delete");
    const tr = h("tr",
      h("td", h("a", { href: `#/run/${r.run_id}/${r.exported.length ? "export" : "review"}` }, r.company || h("span.muted", "No company"))),
      h("td", r.role_title || h("span.muted", "Untitled role")),
      h("td.small.muted.col-date", fmtDate(r.created_at)),
      h("td", h("span.fit-cell", { class: fitClass(r.fit), title: `Fit ${Math.round(r.fit)} of 100` },
        h("strong", Math.round(r.fit)),
        h("span.fit-bar", { "aria-hidden": "true" }, h("span", { style: { width: `${Math.max(0, Math.min(100, r.fit))}%` } })))),
      h("td.small",
        r.exported.length
          ? h("span.row", { style: { gap: "6px" } }, r.exported.map(k => h("a", { href: `/api/runs/${r.run_id}/files/${k}` }, k)),
            r.pages ? h("span.muted", `${r.pages} p`) : null)
          : h("span.muted", "Not exported")),
      h("td", { style: { textAlign: "right", whiteSpace: "nowrap" } },
        h("a.btn.small", { href: `#/run/${r.run_id}/fit` }, "Fit"), " ",
        h("a.btn.small", { href: `#/run/${r.run_id}/review` }, "Review"), " ",
        del));
    del.addEventListener("click", async () => {
      if (!confirm(`Delete the run for ${r.company || "no company"} (${r.role_title || "untitled role"})? Its files are removed too.`)) return;
      const ok = await withBusy(del, "", () => api(`/api/runs/${r.run_id}`, { method: "DELETE" }));
      if (ok) { tr.remove(); toast("Run deleted"); if (!tbody.children.length) render(view); }
    });
    tbody.append(tr);
  }

  mount(view,
    pageHead("History", `${runs.length} application${runs.length === 1 ? "" : "s"}. Each run keeps a snapshot of the master it used, so it reopens exactly.`,
      h("a.btn.primary", { href: "#/new" }, "New application")),
    h("div.card", { style: { padding: "6px 8px", overflowX: "auto" } }, table));
}

export function fitClass(score) {
  return score >= 70 ? "ok" : score >= 45 ? "accent" : "warn";
}

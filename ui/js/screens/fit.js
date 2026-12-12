// Fit: score ring, matched and missing keywords, and approve/reject for each missing skill.
// Only items approved here can ever reach the output.
import { api, h, mount, pageHead, toast, withBusy } from "../dom.js";
import { currentToken, stepper } from "../app.js";
import { fitClass } from "./history.js";

export async function render(view, runId) {
  const token = currentToken();
  const data = await api(`/api/runs/${runId}`);
  if (token !== currentToken()) return;
  let run = data.run;
  const categories = [...new Set(Object.values(data.skills).map(s => s.category))];
  const rewritten = run.audit_report.checks.some(c => c.check === "rewrite_ids_match");

  const list = h("div.review-list");
  const counts = h("span.small.muted");

  function drawList() {
    const items = run.missing_skills_review;
    const n = { approved: 0, rejected: 0, pending: 0 };
    for (const i of items) n[i.decision]++;
    counts.textContent = `${n.approved} approved, ${n.rejected} rejected, ${n.pending} undecided`;
    if (!items.length) {
      mount(list, h("p.muted", "Nothing missing. Every requirement the job description names is backed by your master resume."));
      return;
    }
    const jd = items.filter(i => i.suggested_by === "jd");
    const ind = items.filter(i => i.suggested_by === "industry");
    mount(list,
      jd.length > 0 && h("h3", { style: { marginTop: "4px" } }, "Named in the job description"),
      jd.map(decisionRow),
      ind.length > 0 && h("h3", { style: { marginTop: "14px" } }, `Common in ${run.industry || "this industry"}`),
      ind.map(decisionRow));
  }

  async function save(decisions, categoriesBody = {}) {
    counts.textContent = "Saving...";
    list.setAttribute("aria-busy", "true");
    try {
      run = await api(`/api/runs/${runId}/decisions`, { method: "POST", body: { decisions, categories: categoriesBody } });
      drawList();
    } catch (e) {
      toast(e.message, "bad");
      drawList();
    } finally {
      list.removeAttribute("aria-busy");
    }
  }

  function decisionRow(item) {
    const name = `d-${item.term.replace(/[^\w]+/g, "_")}`;
    const seg = h("div.seg", { role: "radiogroup", "aria-label": `Decision for ${item.term}` },
      ["approved", "pending", "rejected"].flatMap(d => {
        const id = `${name}-${d}`;
        return [
          h("input", { type: "radio", name, id, value: d, checked: item.decision === d,
            onchange: () => save({ [item.term]: d }) }),
          h("label", { for: id }, { approved: "I have this", pending: "Undecided", rejected: "Leave out" }[d]),
        ];
      }));
    const why = item.suggested_by === "jd"
      ? "The job description asks for it and no master skill or bullet shows it."
      : "Often expected for this industry. Not named in the job description.";
    const cat = item.decision === "approved" && item.kind !== "certification"
      ? h("label.cat", "Listed under",
        h("select", { onchange: e => save({}, { [item.term]: e.target.value }) },
          [...new Set([item.category, ...categories].filter(Boolean))].map(c => h("option", { value: c, selected: c === item.category }, c))))
      : null;
    return h("div.decision", { class: item.decision },
      h("div",
        h("div.row", { style: { gap: "8px" } }, h("span.term", item.term), h("span.pill", item.kind)),
        h("p.small.muted.why", why),
        cat),
      seg);
  }

  const errors = h("div");
  const cont = h("button.primary", { type: "button" }, rewritten ? "Rewrite again" : "Continue to rewrite");
  cont.addEventListener("click", async () => {
    const pending = run.missing_skills_review.filter(i => i.decision === "pending").length;
    if (pending && !confirm(`${pending} item${pending === 1 ? " is" : "s are"} still undecided. Undecided items are left out. Continue?`)) return;
    const edited = run.bullets.filter(b => b.status === "edited").length;
    if (edited && !confirm(`Rewriting replaces your ${edited} hand-edited bullet${edited === 1 ? "" : "s"}. Continue?`)) return;
    const out = await withBusy(cont, "Rewriting bullets (this can take a minute)",
      () => api(`/api/runs/${runId}/rewrite`, { method: "POST" }), errors);
    if (out) location.hash = `#/run/${runId}/review`;
  });

  const bulk = (d, label) => h("button.ghost.small", { type: "button",
    onclick: () => save(Object.fromEntries(run.missing_skills_review.filter(i => i.decision === "pending").map(i => [i.term, d]))),
  }, label);

  const req = run.requirements;
  mount(view,
    stepper(runId, "fit"),
    pageHead([run.company || "No company", run.role_title && h("span.muted", { style: { fontWeight: 400 } }, ` · ${run.role_title}`)],
      "How well your master resume covers this job. Decide on the missing items before anything is rewritten."),
    h("div.stack",
      h("div.card.fit-top",
        ring(run.fit.score),
        h("div.stack",
          h("div.row",
            h("span.pill", { class: fitClass(run.fit.score) }, `${Math.round(run.fit.coverage * 100)}% of terms covered`),
            req.seniority !== "unknown" && h("span.pill", `Seniority: ${req.seniority}`),
            run.industry && h("span.pill", `Industry: ${run.industry}`)),
          h("div", h("h3", { style: { marginBottom: "8px" } }, `Matched (${run.fit.matched.length})`),
            h("div.chips", run.fit.matched.length ? run.fit.matched.map(t => h("span.chip.hit", t)) : h("span.muted.small", "None"))),
          h("div", h("h3", { style: { marginBottom: "8px" } }, `Missing (${run.fit.missing.length})`),
            h("div.chips", run.fit.missing.length ? run.fit.missing.map(t => h("span.chip.miss", t)) : h("span.muted.small", "None"))))),
      h("div.card",
        h("div.card-head", h("h2", "Missing skills"), h("span.spacer"), counts),
        h("p.note", { style: { marginBottom: "14px" } },
          "Approve only what you can back up in an interview. Approved items can go on your skills lines. They are never added to bullets, and nothing else is invented."),
        h("div.row", { style: { marginBottom: "10px", gap: "4px" } },
          bulk("rejected", "Leave out all undecided"), bulk("approved", "Approve all undecided")),
        list),
      errors,
      h("div.row", h("a.btn", { href: "#/new" }, "Back"), h("span.spacer"),
        rewritten && h("a.btn", { href: `#/run/${runId}/review` }, "Go to review"), cont)));
  drawList();
}

function ring(score) {
  const r = 78, c = 2 * Math.PI * r, pct = Math.max(0, Math.min(100, score)) / 100;
  return h("div.ring", { role: "img", "aria-label": `Fit score ${Math.round(score)} out of 100` },
    svg(`<svg width="180" height="180" viewBox="0 0 180 180" aria-hidden="true">
      <circle cx="90" cy="90" r="${r}" fill="none" stroke="var(--surface-2)" stroke-width="12"/>
      <circle cx="90" cy="90" r="${r}" fill="none" stroke="var(--accent)" stroke-width="12" stroke-linecap="round"
        stroke-dasharray="${c * pct} ${c}"/></svg>`),
    h("div.value", h("div", h("strong", Math.round(score)), h("span", "Fit score"))));
}

function svg(markup) {
  const t = document.createElement("template");
  t.innerHTML = markup.trim();
  return t.content.firstChild;
}

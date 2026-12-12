// Review: master text on the left, tailored text on the right, one card per bullet.
// Accept, revert or edit each one. Edits are re-checked on the server and kept,
// with any problems shown as warnings.
import { api, boldTerms, emptyState, h, mount, pageHead, toast, withBusy, wordDiff } from "../dom.js";
import { currentToken, stepper } from "../app.js";

const STATUS = {
  original: ["", "Unchanged"],
  rewritten: ["accent", "Rewritten"],
  edited: ["ok", "Edited by you"],
  fallback: ["warn", "Kept original"],
};

export async function render(view, runId) {
  const token = currentToken();
  const data = await api(`/api/runs/${runId}`);
  if (token !== currentToken()) return;
  const run = data.run;
  const rewritten = run.audit_report.checks.some(c => c.check === "rewrite_ids_match");

  if (!rewritten) {
    mount(view, stepper(runId, "review"), pageHead("Review bullets"),
      emptyState("Not rewritten yet", "Decide on the missing skills first, then run the rewrite.",
        h("a.btn.primary", { href: `#/run/${runId}/fit` }, "Go to fit")));
    return;
  }

  const seenKey = `reviewed:${runId}`;
  const seen = new Set(JSON.parse(localStorage.getItem(seenKey) || "[]"));
  const markSeen = id => { seen.add(id); localStorage.setItem(seenKey, JSON.stringify([...seen])); updateProgress(); };

  let showDiff = localStorage.getItem("reviewShowDiff") !== "0";
  const diffToggle = h("input", { type: "checkbox", checked: showDiff, onchange: e => {
    showDiff = e.target.checked;
    localStorage.setItem("reviewShowDiff", showDiff ? "1" : "0");
    for (const redraw of redraws.values()) redraw();
  } });

  const progress = h("span.small.muted");
  const bar = h("div.progress-fill");
  const updateProgress = () => {
    const done = run.bullets.filter(b => seen.has(b.source_id)).length;
    progress.textContent = `${done} of ${run.bullets.length} reviewed`;
    bar.style.width = `${run.bullets.length ? (100 * done) / run.bullets.length : 0}%`;
  };

  const FILTERS = [
    ["all", "All", () => true],
    ["changed", "Changed", b => b.final_text !== b.original_text],
    ["warnings", "Warnings", b => b.issues.length > 0],
    ["todo", "Not reviewed", b => !seen.has(b.source_id)],
  ];
  let filter = sessionStorage.getItem(`reviewFilter:${runId}`) || "all";
  const groupEls = [];
  function applyFilter() {
    const test = (FILTERS.find(f => f[0] === filter) || FILTERS[0])[2];
    let shown = 0;
    for (const { title, cards } of groupEls) {
      let any = false;
      for (const [b, card] of cards) {
        const on = test(b);
        card.hidden = !on;
        if (on) { any = true; shown++; }
      }
      title.hidden = !any;
    }
    emptyMsg.hidden = shown > 0;
  }
  const emptyMsg = h("p.muted.empty", { hidden: true }, "Nothing matches this filter.");
  const filterSeg = h("div.seg", { role: "radiogroup", "aria-label": "Show bullets" },
    FILTERS.flatMap(([key, label]) => [
      h("input", { type: "radio", name: "rf", id: `rf-${key}`, value: key, checked: filter === key,
        onchange: () => { filter = key; sessionStorage.setItem(`reviewFilter:${runId}`, key); applyFilter(); } }),
      h("label", { for: `rf-${key}` }, label),
    ]));

  const redraws = new Map();
  const groups = [];
  let current = null;
  for (const b of run.bullets) {
    if (!current || current.parent !== b.parent_id) {
      current = { parent: b.parent_id, bullets: [] };
      groups.push(current);
    }
    current.bullets.push(b);
  }

  function bulletCard(b) {
    const card = h("article.bullet", { id: `b-${b.source_id}` });
    let editing = false;

    function draw() {
      const [cls, label] = STATUS[b.status] || ["", b.status];
      const changed = b.final_text !== b.original_text;
      const right = editing ? editor() : h("div.text",
        showDiff && changed ? wordDiff(b.original_text, b.final_text) : boldTerms(b.final_text, b.bold_terms));

      const accept = h("button.small", { type: "button", "aria-pressed": seen.has(b.source_id) ? "true" : "false" },
        seen.has(b.source_id) ? "Accepted" : "Accept");
      accept.addEventListener("click", async () => {
        const out = await withBusy(accept, "", () => api(`/api/runs/${runId}/bullets/${encodeURIComponent(b.source_id)}`,
          { method: "PATCH", body: { action: "accept" } }));
        if (out) { Object.assign(b, out); markSeen(b.source_id); draw(); }
      });
      const revert = h("button.small.ghost", { type: "button", disabled: !changed }, "Revert");
      revert.addEventListener("click", async () => {
        const out = await withBusy(revert, "", () => api(`/api/runs/${runId}/bullets/${encodeURIComponent(b.source_id)}`,
          { method: "PATCH", body: { action: "revert" } }));
        if (out) { Object.assign(b, out); markSeen(b.source_id); draw(); toast("Back to your master text"); }
      });
      const edit = h("button.small.ghost", { type: "button", onclick: () => { editing = true; draw(); card.querySelector("textarea").focus(); } }, "Edit");

      card.classList.toggle("reviewed", seen.has(b.source_id));
      mount(card,
        h("div.orig",
          h("div.side-label", "Master", h("span.mono", b.source_id)),
          h("div.text", b.original_text)),
        h("div",
          h("div.side-label", "Tailored", h("span.pill", { class: cls }, label),
            seen.has(b.source_id) && h("span.pill.ok", "Reviewed")),
          right,
          b.issues.length > 0 && h("div.issues", b.issues.map(i =>
            h("div.issue", h("span", { "aria-hidden": "true" }, "!"), h("span", i.message)))),
          !editing && h("div.actions", accept, edit, revert)));
    }

    function editor() {
      const ta = h("textarea", { rows: 4, maxLength: 1000, value: b.final_text, "aria-label": `Edit bullet ${b.source_id}` });
      const save = h("button.small.primary", { type: "button" }, "Save");
      const cancel = h("button.small.ghost", { type: "button", onclick: () => { editing = false; draw(); } }, "Cancel");
      save.addEventListener("click", async () => {
        const text = ta.value.trim();
        if (!text) { toast("A bullet cannot be empty. Use Revert to go back to the master text.", "bad"); return; }
        const out = await withBusy(save, "Checking", () => api(`/api/runs/${runId}/bullets/${encodeURIComponent(b.source_id)}`,
          { method: "PATCH", body: { action: "edit", text } }));
        if (out) {
          Object.assign(b, out);
          editing = false;
          markSeen(b.source_id);
          draw();
          toast(out.issues.length ? "Saved, with warnings. Check them before you export." : "Saved. It passed every check.");
        }
      });
      ta.addEventListener("keydown", e => {
        if (e.key === "Escape") { editing = false; draw(); }
        if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) save.click();
      });
      return h("div", ta, h("p.small.muted", { style: { marginTop: "6px" } },
        "Your edit is checked for new numbers, tools and skills, and for banned phrasing. Ctrl+Enter saves."),
      h("div.actions", save, cancel));
    }

    redraws.set(b.source_id, draw);
    draw();
    return card;
  }

  const counts = {};
  for (const b of run.bullets) counts[b.status] = (counts[b.status] || 0) + 1;
  const warnings = run.bullets.filter(b => b.issues.length).length;
  const failed = run.audit_report.checks.filter(c => !c.passed);

  const acceptAll = h("button.ghost.small", { type: "button", onclick: () => {
    for (const b of run.bullets) seen.add(b.source_id);
    localStorage.setItem(seenKey, JSON.stringify([...seen]));
    updateProgress();
    for (const redraw of redraws.values()) redraw();
  } }, "Mark all reviewed");

  mount(view,
    stepper(runId, "review"),
    pageHead("Review bullets", "Your master text is on the left. Changes are highlighted on the right. Nothing here can add a number, tool or skill that is not in your master resume or approved by you.",
      h("a.btn.primary", { href: `#/run/${runId}/export` }, "Continue to export")),
    h("div.stack",
      h("div.card.flat.toolbar",
        h("div.row",
          Object.entries(STATUS).filter(([k]) => counts[k]).map(([k, [cls, label]]) => h("span.pill", { class: cls }, `${counts[k]} ${label.toLowerCase()}`)),
          warnings > 0 && h("span.pill.warn", `${warnings} with warnings`),
          h("span.spacer"),
          progress, acceptAll),
        h("div.row",
          filterSeg,
          h("span.spacer"),
          h("label.check-row", { style: { alignItems: "center" } }, diffToggle, "Highlight changes")),
        h("div.progress", { "aria-hidden": "true" }, bar)),
      failed.length > 0 && h("div.note.warn", failed.map(c => h("div", h("strong", c.check.replace(/_/g, " ")), ": ", c.detail))),
      h("div", groups.map(g => {
        const title = h("h2.group-title", data.parents[g.parent] || g.parent, h("span.muted", `${g.bullets.length} bullet${g.bullets.length === 1 ? "" : "s"}`));
        const cards = g.bullets.map(b => [b, bulletCard(b)]);
        groupEls.push({ title, cards });
        return [title, cards.map(c => c[1])];
      }), emptyMsg),
      h("div.row", h("a.btn", { href: `#/run/${runId}/fit` }, "Back to fit"), h("span.spacer"),
        h("a.btn.primary", { href: `#/run/${runId}/export` }, "Continue to export"))));
  updateProgress();
  applyFilter();
}

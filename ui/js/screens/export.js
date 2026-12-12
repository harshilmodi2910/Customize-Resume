// Export: render the .docx and .pdf, preview the PDF, show the audit checklist, download.
import { api, emptyState, h, mount, pageHead, withBusy } from "../dom.js";
import { currentToken, refreshStatus, stepper } from "../app.js";

const CHECK_NAMES = {
  jd_hidden_text_removed: "Hidden text stripped from the job description",
  jd_isolated: "Job description kept away from your resume text",
  rewrite_ids_match: "Rewrite returned exactly the bullets it was given",
  facts_and_lint: "No new facts, banned phrases or buzzwords",
  no_orphan_skills: "Every skill is backed or approved",
  bold_rules: "Bold limited to approved terms",
  llm_errors: "Model calls",
  page_count: "Fits the page limit",
  layout_locked: "Layout matches your master",
  header_footer_unchanged: "Header and footer unchanged",
  fonts_embedded: "Fonts embedded in the PDF",
  pdf_created: "PDF created",
  pdf_metadata: "PDF metadata cleaned",
  docx_core_properties: "Document properties blanked",
  docx_company_blank: "Company field blanked",
  docx_no_comments: "No comments",
  docx_no_tracked_changes: "No tracked changes",
  docx_no_watermark: "No watermark",
  no_empty_bullets: "No empty bullets",
  no_em_dashes: "No em dashes",
  headings_kept_with_next: "No heading stranded at the bottom of a page",
};

export async function render(view, runId) {
  const token = currentToken();
  const [data, status] = await Promise.all([api(`/api/runs/${runId}`), refreshStatus()]);
  if (token !== currentToken()) return;
  let run = data.run, files = data.files, dropped = run.dropped_ids || [];
  const rewritten = run.audit_report.checks.some(c => c.check === "rewrite_ids_match");

  if (!rewritten) {
    mount(view, stepper(runId, "export"), pageHead("Export"),
      emptyState("Not rewritten yet", "Run the rewrite and review the bullets before exporting.",
        h("a.btn.primary", { href: `#/run/${runId}/fit` }, "Go to fit")));
    return;
  }

  const body = h("div");
  const errors = h("div", { style: { marginBottom: "14px" } });
  const go = h("button.primary", { type: "button" });

  function draw() {
    const hasPdf = files.some(f => f.endsWith(".pdf"));
    const hasDocx = files.some(f => f.endsWith(".docx"));
    mount(go, hasDocx ? "Export again" : "Export");
    const checks = run.audit_report.checks;
    const failed = checks.filter(c => !c.passed).length;

    if (!hasDocx) {
      mount(body, emptyState("Ready to export",
        `Builds a .docx from your master's own styles${status && status.libreoffice ? " and a matching PDF" : ""}, trimmed to ${status ? status.max_pages : 2} pages if needed. Layout is never squeezed to fit: the lowest-scoring lines are dropped instead.`));
      return;
    }

    // Pages of the exported PDF itself, drawn as images so every browser shows them.
    const v = Date.now();
    const preview = hasPdf
      ? h("div.preview-pages", { "aria-label": "Preview of the exported PDF" },
          Array.from({ length: run.page_count || 1 }, (_, i) => h("img.preview-page", {
            src: `/api/runs/${runId}/preview/${i + 1}.png?v=${v}`, loading: "lazy",
            alt: `Page ${i + 1} of the exported PDF`, width: 1224, height: 1584 })),
          h("a.small", { href: `/api/runs/${runId}/files/pdf?inline=true`, target: "_blank", rel: "noopener" },
            "Open the PDF in a new tab"))
      : h("div.card.empty", h("h2", "No PDF preview"), h("p", "LibreOffice was not found, so only the .docx was made."));

    mount(body, h("div.export-grid",
      preview,
      h("div.stack",
        h("div.card.row", { style: { gap: "28px" } },
          h("div.stat", h("strong", run.page_count ?? "?"), h("span", run.page_count === 1 ? "Page" : "Pages")),
          h("div.stat", h("strong", Math.round(run.fit.score)), h("span", "Fit")),
          h("div.stat", h("strong", checks.length - failed, h("span.muted", { style: { fontSize: "18px" } }, ` / ${checks.length}`)), h("span", "Checks passed"))),
        h("div.card",
          h("div.card-head", h("h2", "Download")),
          h("div.row",
            hasDocx && h("a.btn.primary", { href: `/api/runs/${runId}/files/docx` }, ".docx"),
            hasPdf && h("a.btn.primary", { href: `/api/runs/${runId}/files/pdf` }, ".pdf"),
            h("a.btn", { href: `/api/runs/${runId}/files/json` }, ".json")),
          h("p.small.muted", { style: { marginTop: "10px" } }, files.join(", "))),
        dropped.length > 0 && h("div.note.warn",
          h("strong", `Trimmed to fit: ${dropped.length} line${dropped.length === 1 ? "" : "s"} left out`),
          h("div.mono", { style: { marginTop: "6px" } }, dropped.join(", "))),
        h("details.card.audit", { open: failed > 0 },
          h("summary.card-head", h("h2", "Audit"), h("span.spacer"),
            h("span.pill", { class: failed ? "bad" : "ok" }, failed ? `${failed} failed` : "All passed")),
          h("ul.checks",
            // Failures first, so they are the first thing seen when the list opens.
            [...checks].sort((a, b) => a.passed - b.passed).map(c => h("li",
              h("span.ico", { class: c.passed ? "ok" : "bad", "aria-label": c.passed ? "Passed" : "Failed" }, c.passed ? "✓" : "✕"),
              h("div", h("div.name", CHECK_NAMES[c.check] || sentence(c.check)), c.detail && h("div.detail", c.detail)))))))));
  }

  go.addEventListener("click", async () => {
    const out = await withBusy(go, "Rendering, converting to PDF and fitting to the page limit",
      () => api(`/api/runs/${runId}/export`, { method: "POST" }), errors);
    if (out) {
      run = out.run; files = out.files; dropped = out.dropped || [];
      draw();
    }
  });

  mount(view,
    stepper(runId, "export"),
    pageHead("Export", [run.company, run.role_title].filter(Boolean).join(" · ") || "Untitled run",
      h("a.btn", { href: `#/run/${runId}/review` }, "Back to review"), go),
    errors,
    body);
  draw();
}

function sentence(key) {
  const s = key.replace(/_/g, " ");
  return s[0].toUpperCase() + s.slice(1);
}

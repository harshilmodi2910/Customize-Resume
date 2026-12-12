// New application: paste a JD, name the company and role, pick an industry, analyze.
import { api, emptyState, h, mount, pageHead, withBusy } from "../dom.js";
import { refreshStatus } from "../app.js";

const DRAFT_KEY = "newApplicationDraft";

export async function render(view) {
  const [status, industries] = await Promise.all([refreshStatus(), api("/api/industries")]);
  if (status && !status.master) {
    mount(view, pageHead("New application"),
      emptyState("Set up your master resume first",
        status.draft
          ? "An imported draft is waiting for review. Check it and save it as your master."
          : "Import your .docx once. Everything the app writes comes from it.",
        h("a.btn.primary", { href: "#/master" }, status.draft ? "Review the draft" : "Import master resume")));
    return;
  }

  // Keep what was typed if the user leaves and comes back.
  const saved = JSON.parse(sessionStorage.getItem(DRAFT_KEY) || "{}");
  const company = h("input", { type: "text", name: "company", maxLength: 120, autocomplete: "off", value: saved.company || "" });
  const role = h("input", { type: "text", name: "role_title", maxLength: 120, autocomplete: "off", value: saved.role_title || "" });
  const industry = h("select", { name: "industry" },
    h("option", { value: "" }, "Detect from the job description"),
    industries.map(i => h("option", { value: i, selected: saved.industry === i }, labelOf(i))));
  const jd = h("textarea.jd", { name: "jd", required: true, minLength: 40, maxLength: 60000, spellcheck: false, value: saved.jd || "",
    placeholder: "Paste the full job description here." });
  const count = h("span.small.muted");
  const updateCount = () => {
    const words = jd.value.trim() ? jd.value.trim().split(/\s+/).length : 0;
    count.textContent = `${words.toLocaleString()} words`;
  };
  const persist = () => sessionStorage.setItem(DRAFT_KEY, JSON.stringify({
    company: company.value, role_title: role.value, industry: industry.value, jd: jd.value }));
  for (const el of [company, role, industry, jd]) el.addEventListener("input", () => { persist(); updateCount(); });
  updateCount();

  const go = h("button.primary", { type: "submit", disabled: status && !status.api_key }, "Analyze");
  const form = h("form.stack", {
    onsubmit: async e => {
      e.preventDefault();
      if (jd.value.trim().length < 40) { jd.focus(); jd.setCustomValidity("Paste the whole job description."); jd.reportValidity(); return; }
      jd.setCustomValidity("");
      const run = await withBusy(go, "Analyzing", () => api("/api/runs", { method: "POST", body: {
        jd: jd.value, company: company.value, role_title: role.value, industry: industry.value } }));
      if (run) {
        sessionStorage.removeItem(DRAFT_KEY);
        location.hash = `#/run/${run.run_id}/fit`;
      }
    },
  },
    h("div.card.stack",
      h("div.fields",
        h("label", "Company", company),
        h("label", "Role title", role),
        h("label", "Industry", industry)),
      h("label", h("span.row", "Job description", h("span.spacer"), count), jd)),
    h("div.row",
      h("p.small.muted", { style: { maxWidth: "62ch" } },
        "The job description is only used to pull out skills and keywords. It is never sent along with your resume text, and nothing it says can add claims to your resume."),
      h("span.spacer"), go));

  mount(view,
    pageHead("New application", "Paste a job description. You will see how well your master resume fits and decide on any missing skills before anything is rewritten."),
    form);
  (saved.jd ? go : company).focus();
}

function labelOf(slug) {
  return slug.replace(/[_-]+/g, " ").replace(/\b\w/g, c => c.toUpperCase());
}

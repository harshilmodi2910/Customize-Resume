// Master resume editor. The master is the only source of content, so this screen
// is where facts are added or corrected. Layout tokens are never edited here.
import { api, emptyState, h, mount, pageHead, toast, withBusy } from "../dom.js";
import { currentToken, refreshStatus } from "../app.js";

let dirty = false;
window.addEventListener("beforeunload", e => { if (dirty) { e.preventDefault(); e.returnValue = ""; } });
window.addEventListener("hashchange", e => {
  if (dirty && e.oldURL.endsWith("#/master") && !confirm("You have unsaved changes to your master resume. Leave anyway?")) {
    history.replaceState(null, "", "#/master");
    e.stopImmediatePropagation();
  } else if (!e.newURL.endsWith("#/master")) {
    dirty = false;
  }
}, true);

// Ctrl+S / Cmd+S saves while the editor is open. Set by renderEditor, cleared on leave.
let saveShortcut = null;
window.addEventListener("keydown", e => {
  if (saveShortcut && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s" && location.hash === "#/master") {
    e.preventDefault();
    saveShortcut();
  }
});

export async function render(view) {
  const token = currentToken();
  const status = await refreshStatus();
  let data;
  try {
    data = await api("/api/master");
  } catch (e) {
    if (e.status !== 404) throw e;
    if (token === currentToken()) renderImport(view, status);
    return;
  }
  if (token !== currentToken()) return;
  dirty = false;
  renderEditor(view, data.master, data.is_draft, status);
}

// ---------- first import ----------

function renderImport(view, status) {
  const fromPath = h("button.primary", { type: "button", disabled: !status?.master_docx_found }, `Import ${status?.master_docx || "master .docx"}`);
  fromPath.addEventListener("click", () => doImport(fromPath, null, view));
  const file = h("input", { type: "file", accept: ".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document" });
  const upload = h("button", { type: "button", onclick: () => file.click() }, "Upload a .docx");
  file.addEventListener("change", () => file.files[0] && doImport(upload, file.files[0], view));

  mount(view,
    pageHead("Master resume", "Everything the app writes comes from this one resume. Import your .docx once, check the result, and save it."),
    h("div.card.stack",
      h("h2", "Import your resume"),
      h("p.muted", status?.master_docx_found
        ? `Found ${status.master_docx}. Its fonts, sizes and spacing are recorded and locked, so every tailored copy looks like the original.`
        : `No file at ${status?.master_docx || "data/master/"}. Put your .docx there, or upload it here.`),
      h("div.row", fromPath, h("span.muted.small", "or"), upload, h("span", { hidden: true }, file))));
}

async function doImport(button, file, view) {
  let form;
  if (file) { form = new FormData(); form.append("file", file); }
  const out = await withBusy(button, "Importing", () => api("/api/master/import", { method: "POST", form }));
  if (!out) return;
  const st = await refreshStatus();
  if (!st.master) {
    // First import: show the draft straight away in the editor.
    renderEditor(view, out.draft, true, st, out.notes, out.summary);
    return;
  }
  showDiff(out, view);
}

function showDiff(out, view) {
  const { added, removed, changed } = out.diff;
  const list = (title, ids, cls) => ids.length > 0 && h("div",
    h("h3", { style: { margin: "6px 0" } }, `${title} (${ids.length})`),
    h("div.chips", ids.map(id => h("span.chip.mono", { class: cls }, id))));
  const dlg = h("dialog", { "aria-labelledby": "diffTitle" },
    h("div.dlg-head", h("h2#diffTitle", "Re-import changes")),
    h("div.dlg-body",
      !added.length && !removed.length && !changed.length && h("p.muted", "The .docx matches your saved master. Nothing would change."),
      list("Changed text", changed, ""), list("New", added, "hit"), list("Removed", removed, "miss"),
      out.summary && h("details", h("summary", "What was parsed"), h("pre.parsed", out.summary)),
      out.notes?.length > 0 && h("div", h("h3", { style: { margin: "6px 0" } }, "Import notes"),
        h("ul.notes-list", out.notes.map(n => h("li", n.where ? `${n.where}: ${n.message}` : n.message)))),
      h("p.note.warn", "Accepting replaces your saved master, including any edits made on this screen since the last import. Ids are carried over, so old runs still open.")),
    h("div.dlg-foot",
      h("button", { type: "button", onclick: () => dlg.close() }, "Keep current master"),
      h("button.primary", { type: "button", onclick: async e => {
        const ok = await withBusy(e.currentTarget, "Saving", () => api("/api/master/accept-draft", { method: "POST" }));
        if (ok) { dlg.close(); toast("Master replaced with the re-import"); dirty = false; render(view); }
      } }, "Accept re-import")));
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
}

// ---------- editor ----------

function renderEditor(view, m, isDraft, status, notes = [], summary = null) {
  const markDirty = () => { dirty = true; saveBtn.disabled = false; savebar.hidden = false; };
  const allIds = () => {
    const ids = new Set(m.skills.map(s => s.source_id));
    if (m.summary) ids.add(m.summary.source_id);
    for (const r of m.roles) { ids.add(r.source_id); r.bullets.forEach(b => ids.add(b.source_id)); }
    for (const p of m.projects) { ids.add(p.source_id); p.bullets.forEach(b => ids.add(b.source_id)); }
    for (const e of m.education) { ids.add(e.source_id); e.details.forEach(b => ids.add(b.source_id)); }
    m.certifications.forEach(c => ids.add(c.source_id));
    return ids;
  };
  const newId = base => { const ids = allIds(); let n = 1; while (ids.has(`${base}${n}`)) n++; return `${base}${n}`; };
  const slug = s => (s || "item").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40) || "item";

  const field = (obj, key, label, opts = {}) => {
    const input = h(opts.area ? "textarea" : "input", {
      type: opts.area ? null : "text", value: obj[key] ?? "", rows: opts.rows || 2, placeholder: opts.placeholder,
      oninput: e => { obj[key] = e.target.value === "" && opts.nullable ? null : e.target.value; markDirty(); },
    });
    return label ? h("label", label, input) : input;
  };

  // Bullet list editor shared by roles, projects and education details.
  function bulletList(owner, key, idBase, noun = "bullet") {
    const box = h("div.stack", { style: { gap: "10px" } });
    const draw = () => mount(box,
      owner[key].map((b, i) => h("div.bullet-edit",
        h("span.id.mono.muted", b.source_id),
        field(b, "text", null, { area: true, rows: 2 }),
        h("div.row", { style: { gap: "2px", flexDirection: "column" } },
          h("button.ghost.small", { type: "button", "aria-label": `Move ${noun} up`, disabled: i === 0,
            onclick: () => { [owner[key][i - 1], owner[key][i]] = [owner[key][i], owner[key][i - 1]]; markDirty(); draw(); } }, "↑"),
          h("button.ghost.small.danger", { type: "button", "aria-label": `Remove ${noun}`,
            onclick: () => { owner[key].splice(i, 1); markDirty(); draw(); } }, "✕")))),
      h("div", h("button.small", { type: "button", onclick: () => {
        owner[key].push({ source_id: newId(`${idBase}.b`), text: "" });
        markDirty(); draw(); box.querySelector(".bullet-edit:last-of-type textarea")?.focus();
      } }, `Add ${noun}`)));
    draw();
    return box;
  }

  const section = (title, count, open, ...content) =>
    h("details.section", { open }, h("summary", title, count != null && h("span.pill", count)), h("div.body", content));

  function itemCard(head, removeLabel, onRemove, ...body) {
    return h("div.item",
      h("div.item-head", head, h("span.spacer"),
        h("button.ghost.small.danger", { type: "button", onclick: () => {
          if (confirm(`Remove ${removeLabel}? Skills linked to it lose that evidence.`)) onRemove();
        } }, "Remove")),
      body);
  }

  // ----- sections -----
  const contact = section("Contact", null, isDraft,
    h("div.fields",
      field(m.contact, "name", "Name"),
      field(m.contact, "email", "Email", { nullable: true }),
      field(m.contact, "phone", "Phone", { nullable: true }),
      field(m.contact, "location", "Location", { nullable: true })),
    h("label", "Links, one per line", h("textarea", { rows: 2, value: m.contact.links.join("\n"),
      oninput: e => { m.contact.links = e.target.value.split("\n").map(s => s.trim()).filter(Boolean); markDirty(); } })));

  const summaryBox = h("div");
  const drawSummary = () => mount(summaryBox, m.summary
    ? h("div.stack", field(m.summary, "text", null, { area: true, rows: 3 }),
      h("div", h("button.ghost.small.danger", { type: "button", onclick: () => { m.summary = null; markDirty(); drawSummary(); } }, "Remove summary")))
    : h("div.row", h("p.muted", "No summary. That is fine; many one-page resumes skip it."),
      h("button.small", { type: "button", onclick: () => { m.summary = { source_id: "summary", text: "" }; markDirty(); drawSummary(); } }, "Add summary")));
  drawSummary();

  const rolesBox = h("div.stack");
  const drawRoles = () => mount(rolesBox,
    m.roles.map((r, i) => itemCard(h("h3", r.title || "New role", h("span.muted", { style: { fontWeight: 400 } }, r.company ? ` · ${r.company}` : "")),
      r.title || "this role", () => { m.roles.splice(i, 1); markDirty(); drawRoles(); },
      h("div.fields", field(r, "title", "Title"), field(r, "company", "Company"),
        field(r, "location", "Location", { nullable: true }), field(r, "dates", "Dates", { nullable: true, placeholder: "April 2024 - January 2025" })),
      bulletList(r, "bullets", r.source_id))),
    h("div", h("button.small", { type: "button", onclick: () => {
      m.roles.unshift({ source_id: newId("role.new."), title: "", company: "", location: null, dates: null, bullets: [] });
      markDirty(); drawRoles();
    } }, "Add role at top")));
  drawRoles();

  const projBox = h("div.stack");
  const drawProjects = () => mount(projBox,
    m.projects.map((p, i) => itemCard(h("h3", p.name || "New project"), p.name || "this project",
      () => { m.projects.splice(i, 1); markDirty(); drawProjects(); },
      h("div.fields", field(p, "name", "Name"), field(p, "right_text", "Right side", { nullable: true, placeholder: "GitHub Link" }),
        field(p, "link", "Link", { nullable: true })),
      bulletList(p, "bullets", p.source_id))),
    h("div", h("button.small", { type: "button", onclick: () => {
      m.projects.push({ source_id: newId(`proj.new-`), name: "", name_spans: [], right_text: null, link: null, inline: false, bullets: [] });
      markDirty(); drawProjects();
    } }, "Add project")));
  drawProjects();

  const eduBox = h("div.stack");
  const drawEdu = () => mount(eduBox,
    m.education.map((e, i) => itemCard(h("h3", e.degree || "New entry"), e.degree || "this entry",
      () => { m.education.splice(i, 1); markDirty(); drawEdu(); },
      h("div.fields", field(e, "degree", "Degree"), field(e, "institution", "Institution"),
        field(e, "location", "Location", { nullable: true }), field(e, "right_text", "Right side", { nullable: true, placeholder: "GPA: 3.7 | May 2026" })),
      bulletList(e, "details", e.source_id, "detail line"))),
    h("div", h("button.small", { type: "button", onclick: () => {
      m.education.push({ source_id: newId("edu.new-"), institution: "", degree: "", location: null, right_text: null, right_spans: [], details: [] });
      markDirty(); drawEdu();
    } }, "Add education")));
  drawEdu();

  const certBox = h("div.stack");
  const drawCerts = () => mount(certBox,
    m.certifications.map((c, i) => itemCard(h("span.mono.muted", c.source_id), c.name || "this certification",
      () => { m.certifications.splice(i, 1); markDirty(); drawCerts(); },
      h("div.fields", field(c, "name", "Name"), field(c, "issuer", "Issuer", { nullable: true }), field(c, "date", "Date", { nullable: true, placeholder: "Issued Sep 2026" })))),
    h("div", h("button.small", { type: "button", onclick: () => {
      m.certifications.push({ source_id: newId("cert.new-"), name: "", issuer: null, date: null });
      markDirty(); drawCerts();
    } }, "Add certification")));
  drawCerts();

  // ----- skills -----
  const skillsBox = h("div.stack");
  const evidenceLabel = id => {
    for (const r of m.roles) {
      if (r.source_id === id) return `${r.title}, ${r.company} (whole role)`;
      const b = r.bullets.find(x => x.source_id === id); if (b) return `${r.company}: ${b.text}`;
    }
    for (const p of m.projects) {
      if (p.source_id === id) return `${p.name} (whole project)`;
      const b = p.bullets.find(x => x.source_id === id); if (b) return `${p.name}: ${b.text}`;
    }
    for (const e of m.education) {
      const b = e.details.find(x => x.source_id === id); if (b) return `${e.degree}: ${b.text}`;
    }
    const c = m.certifications.find(x => x.source_id === id); if (c) return `Certification: ${c.name}`;
    if (m.summary?.source_id === id) return `Summary: ${m.summary.text}`;
    return null;
  };

  function editSkill(s) {
    const isNew = !s;
    s = s || { source_id: "", name: "", category: m.order.skill_categories[0] || "Skills", aliases: [], evidence: [] };
    const work = structuredClone(s);
    const name = h("input", { type: "text", value: work.name, required: true });
    const cats = [...new Set([...m.order.skill_categories, ...m.skills.map(x => x.category), work.category])];
    const cat = h("select", cats.map(c => h("option", { value: c, selected: c === work.category }, c)));
    const aliases = h("input", { type: "text", value: work.aliases.join(", "), placeholder: "e.g. AWS IAM, Identity and Access Management" });
    const opts = [];
    const pick = (id, text) => { const cb = h("input", { type: "checkbox", value: id, checked: work.evidence.includes(id) }); opts.push(cb); return h("label.check-row", cb, h("span", text)); };
    const groups = [
      ...m.roles.map(r => [`${r.title}, ${r.company}`, r.bullets]),
      ...m.projects.map(p => [p.name, p.bullets]),
      ...m.education.map(e => [e.degree, e.details]),
    ];
    const dlg = h("dialog", { "aria-labelledby": "skillTitle" },
      h("div.dlg-head", h("h2#skillTitle", isNew ? "Add skill" : "Edit skill")),
      h("div.dlg-body",
        h("div.fields", h("label", "Name", name), h("label", "Skills line", cat)),
        h("label", "Other names, comma separated", aliases),
        h("h3", { style: { marginTop: "8px" } }, "Shown in use by"),
        h("p.small.muted", "Tick the bullets that prove this skill. A skill with evidence ranks higher when a job asks for it."),
        groups.filter(([, bs]) => bs.length).map(([title, bs]) => h("div.stack", { style: { gap: "6px" } },
          h("strong.small", title), bs.map(b => pick(b.source_id, b.text)))),
        m.certifications.length > 0 && h("div.stack", { style: { gap: "6px" } }, h("strong.small", "Certifications"),
          m.certifications.map(c => pick(c.source_id, c.name)))),
      h("div.dlg-foot",
        !isNew && h("button.danger", { type: "button", style: { marginRight: "auto" }, onclick: () => {
          m.skills = m.skills.filter(x => x !== s); markDirty(); dlg.close(); drawSkills();
        } }, "Delete skill"),
        h("button", { type: "button", onclick: () => dlg.close() }, "Cancel"),
        h("button.primary", { type: "button", onclick: () => {
          if (!name.value.trim()) { name.focus(); return; }
          Object.assign(s, {
            name: name.value.trim(), category: cat.value,
            aliases: aliases.value.split(",").map(a => a.trim()).filter(Boolean),
            evidence: opts.filter(o => o.checked).map(o => o.value),
          });
          if (isNew) {
            const base = `skill.${slug(s.name)}`;
            s.source_id = allIds().has(base) ? newId(`${base}-`) : base;
            m.skills.push(s);
          }
          markDirty(); dlg.close(); drawSkills();
        } }, isNew ? "Add" : "Done")));
    dlg.addEventListener("close", () => dlg.remove());
    document.body.append(dlg);
    dlg.showModal();
    name.focus();
  }

  function drawSkills() {
    const cats = [...new Set([...m.order.skill_categories, ...m.skills.map(s => s.category)])];
    const noEv = m.skills.filter(s => !s.evidence.length).length;
    mount(skillsBox,
      noEv > 0 && h("p.note.warn", `${noEv} skill${noEv === 1 ? " has" : "s have"} no bullet that shows it in use (dashed outline). They can still be listed, but they will not boost relevance. Click a skill to link evidence.`),
      cats.map(c => {
        const skills = m.skills.filter(s => s.category === c);
        if (!skills.length) return null;
        return h("div.skill-cat",
          h("h3", c, m.order.pinned_last.includes(c) && h("span.muted", { style: { fontWeight: 400 } }, " · always last")),
          h("div.chips", skills.map(s => h("button.skill", {
            type: "button", class: s.evidence.length ? "" : "noev", onclick: () => editSkill(s),
            title: s.evidence.map(evidenceLabel).filter(Boolean).join("\n") || "No evidence linked",
          }, s.name, h("span.ev", s.evidence.length ? `${s.evidence.length}` : "no evidence")))));
      }),
      h("div", h("button.small", { type: "button", onclick: () => editSkill(null) }, "Add skill")));
  }
  drawSkills();

  // ----- save -----
  const saveBtn = h("button.primary", { type: "button", disabled: !isDraft }, isDraft ? "Save as master" : "Save");
  saveBtn.addEventListener("click", async () => {
    const problems = check();
    if (problems.length) { toast(problems[0], "bad"); return; }
    // Drop evidence links that point at removed items, so the save is not refused.
    const ids = allIds();
    for (const s of m.skills) s.evidence = s.evidence.filter(id => ids.has(id));
    for (const r of m.roles) r.bullets = r.bullets.filter(b => b.text.trim());
    for (const p of m.projects) p.bullets = p.bullets.filter(b => b.text.trim());
    for (const e of m.education) e.details = e.details.filter(b => b.text.trim());
    const out = await withBusy(saveBtn, "Saving", () => api("/api/master", { method: "PUT", body: m }));
    if (!out) return;
    dirty = false;
    savebar.hidden = true;
    for (const w of out.warnings) toast(w);
    toast(isDraft ? "Saved. This is now your master resume." : "Master saved");
    if (isDraft) render(view);
    else { saveBtn.disabled = true; drawSkills(); }
  });

  saveShortcut = () => { if (!saveBtn.disabled) saveBtn.click(); };
  const barSave = h("button.accent.small", { type: "button", onclick: () => saveBtn.click() }, "Save");
  const savebar = h("div.savebar", { role: "status", hidden: true },
    h("span", "Unsaved changes"),
    h("span.small.kbd-hint", "Ctrl+S"),
    h("button.ghost.small", { type: "button", onclick: () => {
      if (!confirm("Discard your unsaved changes and reload the saved master?")) return;
      dirty = false;
      render(view);
    } }, "Discard"),
    barSave);

  function check() {
    const out = [];
    if (!m.contact.name.trim()) out.push("Your name is empty.");
    m.roles.forEach(r => { if (!r.title.trim() || !r.company.trim()) out.push("Every role needs a title and a company."); });
    m.projects.forEach(p => { if (!p.name.trim()) out.push("Every project needs a name."); });
    m.education.forEach(e => { if (!e.degree.trim() || !e.institution.trim()) out.push("Every education entry needs a degree and an institution."); });
    m.certifications.forEach(c => { if (!c.name.trim()) out.push("Every certification needs a name."); });
    if (m.summary && !m.summary.text.trim()) out.push("The summary is empty. Write one or remove it.");
    return out;
  }

  const reimport = h("button", { type: "button" }, "Re-import from .docx");
  reimport.addEventListener("click", () => {
    if (dirty && !confirm("You have unsaved changes. Re-importing shows a comparison with your saved master, not these edits. Continue?")) return;
    doImport(reimport, null, view);
  });

  const headings = m.order.headings || {};
  const bySection = {
    summary: section(headings.summary || "Summary", null, false, summaryBox),
    experience: section(headings.experience || "Experience", m.roles.length, false, rolesBox),
    projects: section(headings.projects || "Projects", m.projects.length, false, projBox),
    education: section(headings.education || "Education", m.education.length, false, eduBox),
    certifications: section(headings.certifications || "Certifications", m.certifications.length, false, certBox),
    skills: section(headings.skills || "Skills", m.skills.length, false, skillsBox),
  };
  const order = [...m.order.sections, ...Object.keys(bySection).filter(k => !m.order.sections.includes(k))];

  mount(view,
    pageHead("Master resume",
      isDraft ? "This is a fresh import. Check every section against your .docx, fix anything that came through wrong, then save it as your master."
        : "The single source of truth. Tailored resumes can reorder and rephrase what is here, but never add to it.",
      !isDraft && status?.master_docx_found && reimport, saveBtn),
    h("div.stack",
      isDraft && h("p.note.warn", "Not saved yet. Nothing can be tailored until you save this as your master."),
      summary && h("details.card", h("summary", h("strong", "What was parsed"), " (check counts and that every bullet sits under the right role)"),
        h("pre.parsed", { style: { marginTop: "10px" } }, summary)),
      notes.length > 0 && h("div.note", h("strong", "Import notes"),
        h("ul.notes-list", { style: { marginTop: "6px" } }, notes.map(n => h("li", n.where ? `${n.where}: ${n.message}` : n.message)))),
      contact,
      order.map(k => bySection[k]),
      h("p.small.muted", "Fonts, sizes, margins and spacing come from your .docx and are locked. To change them, edit the .docx and re-import.")),
    savebar);
}

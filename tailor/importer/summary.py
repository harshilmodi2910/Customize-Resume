"""A readable summary of a parsed master resume, to check the import by eye."""

from __future__ import annotations

from tailor.models import MasterResume


def _words(text: str, n: int = 9) -> str:
    words = text.split()
    return " ".join(words[:n]) + (" ..." if len(words) > n else "")


def summarize(m: MasterResume, *, paragraphs_total: int | None = None,
              paragraphs_mapped: int | None = None, notes: list | None = None) -> str:
    lines: list[str] = []
    add = lines.append
    c = m.contact
    add(f"Name:     {c.name}")
    add(f"Contact:  {' | '.join(x for x in [c.location, c.phone, c.email, *c.links] if x)}")
    add(f"Sections: {' > '.join(m.order.headings.get(s, s) for s in m.order.sections)}")
    if paragraphs_total is not None:
        ok = "all accounted for" if paragraphs_mapped == paragraphs_total else "SOME WERE NOT PLACED"
        add(f"Paragraphs: {paragraphs_mapped} of {paragraphs_total} placed ({ok})")
    add("")
    add(f"Counts: {len(m.education)} education, {len(m.order.skill_categories)} skill groups "
        f"({len(m.skills)} skills), {len(m.roles)} roles ({sum(len(r.bullets) for r in m.roles)} bullets), "
        f"{len(m.certifications)} certifications, {len(m.projects)} projects "
        f"({sum(len(p.bullets) for p in m.projects)} bullets)"
        + (", 1 summary" if m.summary else ""))

    if m.summary:
        add("")
        add("SUMMARY")
        add(f"  [{m.summary.source_id}] {_words(m.summary.text, 14)}")

    for section in m.order.sections:
        add("")
        add(m.order.headings.get(section, section).upper())
        if section == "education":
            for e in m.education:
                add(f"  [{e.source_id}]")
                add(f"    {e.degree}  |  {e.right_text or '-'}")
                add(f"    {e.institution}  |  {e.location or '-'}")
                for d in e.details:
                    add(f"      - [{d.source_id}] {_words(d.text)}")
        elif section == "skills":
            for cat in m.order.skill_categories:
                items = [s for s in m.skills if s.category == cat]
                shown = ", ".join(s.name for s in items[:4]) + (", ..." if len(items) > 4 else "")
                add(f"  {cat} ({len(items)}): {shown}")
        elif section == "experience":
            for r in m.roles:
                add(f"  [{r.source_id}]")
                add(f"    {r.title}  |  {r.company}  |  {r.location or '-'}  |  {r.dates or '-'}")
                for b in r.bullets:
                    add(f"      - [{b.source_id}] {_words(b.text)}")
        elif section == "certifications":
            for cert in m.certifications:
                add(f"  [{cert.source_id}] {cert.name}  |  {cert.issuer or '-'}  |  {cert.date or '-'}")
        elif section == "projects":
            for p in m.projects:
                kind = "inline" if p.inline else (p.right_text or "-")
                add(f"  [{p.source_id}] {p.name}  |  {kind}" + (f"  ->  {p.link}" if p.link else ""))
                if p.inline and p.bullets:
                    add(f"      {_words(p.bullets[0].text)}")
                    continue
                for b in p.bullets:
                    add(f"      - [{b.source_id}] {_words(b.text)}")
    if notes:
        add("")
        add("NOTES (check these)")
        for n in notes:
            add(f"  - [{n.where}] {n.message}")
    return "\n".join(lines)


def refresh_formatting(old: MasterResume, new: MasterResume) -> tuple[MasterResume, int]:
    """Copy formatting from a fresh import onto a saved master, matched by source_id.

    Text, ids, order and every edit in the saved master stay as they are. Only the
    bold/italic records, skill separators and the layout (the docx the template is
    built from) are taken from the new import. Returns the master and how many
    items were updated.
    """
    out = old.model_copy(deep=True)
    fresh = new.all_bullets()
    n = 0
    for sid, b in out.all_bullets().items():
        if sid in fresh and (b.bold, b.italic) != (fresh[sid].bold, fresh[sid].italic):
            b.bold, b.italic = list(fresh[sid].bold), list(fresh[sid].italic)
            n += 1
    fresh_skills = {s.source_id: s for s in new.skills}
    for s in out.skills:
        f = fresh_skills.get(s.source_id)
        if f and (s.bold, s.sep) != (f.bold, f.sep):
            s.bold, s.sep = list(f.bold), f.sep
            n += 1
    fresh_proj = {p.source_id: p for p in new.projects}
    for p in out.projects:
        f = fresh_proj.get(p.source_id)
        if f and not p.name_spans and f.name_spans:
            p.name_spans = f.name_spans
            n += 1
    out.layout = new.layout
    return out, n

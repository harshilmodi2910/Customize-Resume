"""Writes a TailoredResume to .docx through the template built from the master docx.

The master .docx is the template (see tailor/template/build.py). Each role,
bullet, project, skills line, degree and certification is written into a copy of
the paragraph it came from, so styles, fonts, sizes, spacing, tab stops, bullet
numbering, borders and the page header are the original's. Only text changes,
and bold keywords are set on runs that otherwise keep the original formatting.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from docx.oxml.ns import qn
from docxtpl import DocxTemplate

from tailor.models import (
    Decision,
    FitResult,
    JobRequirements,
    MasterResume,
    Span,
    TailoredBullet,
    TailoredResume,
)
from tailor.template.build import TemplateMeta, TemplatePaths, ensure_template
from tailor.validate.lexicon import find_spans


class RenderError(RuntimeError):
    pass


# ---------- Segments: text with bold and italic ----------


def _find(text: str, term: str, taken: list[bool]) -> tuple[int, int] | None:
    spans = find_spans(text, term) or []
    if not spans:
        k = text.find(term)
        spans = [(k, k + len(term))] if k >= 0 and term else []
    for s, e in spans:
        if not any(taken[s:e]):
            return s, e
    return None


def segments(text: str, b: bool = False, i: bool = False, bold: list[str] = (),
             italic: list[str] = ()) -> list[dict]:
    """Split text into runs. b and i are the slot's own look; listed terms add to it.

    Each term is set on its first free occurrence. Bold terms skip text that is
    already italic through an italic term.
    """
    if not text:
        return []
    bf, itf = [b] * len(text), [i] * len(text)
    # Italic first: a phrase set in italic on purpose (a lab name, say) is not
    # broken up by a bold keyword inside it.
    marked = [False] * len(text)
    for term in italic:
        hit = _find(text, term, marked)
        if hit:
            for k in range(*hit):
                itf[k] = marked[k] = True
    taken = list(marked)
    for term in bold:
        hit = _find(text, term, taken)
        if hit:
            for k in range(*hit):
                bf[k] = taken[k] = True
    out: list[dict] = []
    for k, ch in enumerate(text):
        if out and out[-1]["b"] == bf[k] and out[-1]["i"] == itf[k]:
            out[-1]["t"] += ch
        else:
            out.append({"t": ch, "b": bf[k], "i": itf[k]})
    return out


def _from_spans(spans: list[Span], text: str, b: bool, i: bool) -> list[dict]:
    """Formatting from the master's recorded spans, carried over to edited text.

    If the text was edited after import (say a space added), each character keeps
    the look of the character it lines up with in the recorded text; inserted
    characters take the look of the one before them.
    """
    if not spans or not text:
        return segments(text, b, i)
    old = "".join(s.text for s in spans)
    flags = [(s.bold, s.italic) for s in spans for _ in s.text]
    if old == text:
        new_flags = flags
    else:
        from difflib import SequenceMatcher

        new_flags: list[tuple[bool, bool]] = []
        for op, a1, a2, b1, b2 in SequenceMatcher(None, old, text, autojunk=False).get_opcodes():
            if op == "equal":
                new_flags += flags[a1:a2]
            elif op == "replace" and a2 - a1 == b2 - b1:
                new_flags += flags[a1:a2]
            else:
                fill = new_flags[-1] if new_flags else (flags[a1] if a1 < len(flags) else (b, i))
                new_flags += [fill] * (b2 - b1)
    out: list[dict] = []
    for ch, (fb, fi) in zip(text, new_flags):
        if out and out[-1]["b"] == fb and out[-1]["i"] == fi:
            out[-1]["t"] += ch
        else:
            out.append({"t": ch, "b": fb, "i": fi})
    return out


# ---------- Picking variants ----------


def _slot(meta: TemplateMeta, key: str, name: str) -> tuple[bool, bool]:
    s = meta.variants.get(key, {}).get("slots", {}).get(name) or {}
    return bool(s.get("b")), bool(s.get("i"))


def _bullet_key(meta: TemplateMeta, v: str, j: int, n: int, m: int) -> str:
    """Variant for the j-th of n output bullets of an item that had m in the master docx.

    The first and last bullets keep the first and last bullet's spacing, so a role
    still starts and ends the way it did; middle ones use middle bullets.
    """
    if m <= 1:
        pos = 0
    elif j == n - 1:
        pos = m - 1
    elif j == 0:
        pos = 0
    else:
        pos = min(j, m - 2)
    key = f"{v}.{pos}"
    if key in meta.variants:
        return key
    prefix = v.split(".")[0] + "."
    return next((k for k in meta.variants if k.startswith(prefix) and k.count(".") == 2), key)


def _item_variant(store: dict, sid: str, prefix: str) -> tuple[str, int]:
    """(variant key, bullets it had in the docx) for an item, falling back to the first one."""
    entry = store.get(sid) or next(iter(store.values()), {"v": f"{prefix}.0", "bullets": []})
    return entry["v"], len(entry["bullets"])


# ---------- Context ----------


def build_context(t: TailoredResume, master: MasterResume, tp: TemplatePaths, tpl: DocxTemplate) -> dict:
    meta = tp.meta
    dropped = set(t.dropped_ids)
    master_bullets = master.all_bullets()
    by_parent: dict[str, list[TailoredBullet]] = {}
    for b in t.bullets:
        if b.source_id not in dropped:
            by_parent.setdefault(b.parent_id, []).append(b)

    def bullet_list(parent: str, v: str, m: int) -> list[dict]:
        items = by_parent.get(parent, [])
        out = []
        for j, b in enumerate(items):
            key = _bullet_key(meta, v, j, len(items), m)
            sb, si = _slot(meta, key, "segs")
            mb = master_bullets.get(b.source_id)
            italic = mb.italic if mb else []
            out.append({"v": key, "segs": segments(b.final_text, sb, si, b.bold_terms, italic)})
        return out

    approved = [i for i in t.missing_skills_review if i.decision == Decision.approved]
    ctx: dict = {"show": {}}

    # Summary
    summary = None
    if master.summary and master.summary.source_id not in dropped:
        b = next((x for x in t.bullets if x.parent_id == "summary"), None)
        if b:
            sb, si = _slot(meta, "summary", "segs")
            summary = {"v": "summary", "segs": segments(b.final_text, sb, si, b.bold_terms,
                                                        master.summary.italic)}
    ctx["summary"] = summary
    ctx["show"]["summary"] = summary is not None

    # Skills
    skills_by_id = {s.source_id: s for s in master.skills}
    order_in_cat: dict[str, list[str]] = {}
    for s in master.skills:
        order_in_cat.setdefault(s.category, []).append(s.source_id)
    lines = []
    for cat in t.skill_category_order:
        chosen = [skills_by_id[sid] for sid in t.skill_ids if skills_by_id[sid].category == cat]
        extra = [i.term for i in approved if i.category == cat and i.kind != "certification"]
        if not chosen and not extra:
            continue
        v = meta.skills.get(cat)
        key = f"skill.{v if v is not None else 0}"
        sb, si = _slot(meta, key, "segs")
        segs = segments(" ", sb, si)
        prev = None
        for s in chosen:
            if prev is not None:
                cat_ids = order_in_cat[cat]
                k = cat_ids.index(s.source_id)
                follows = k > 0 and cat_ids[k - 1] == prev
                segs += segments(s.sep if follows else ", ", sb, si)
            segs += segments(s.name, sb, si, s.bold)
            prev = s.source_id
        for term in extra:
            if prev is not None or segs[1:]:
                segs += segments(", ", sb, si)
            segs += segments(term, sb, si)
            prev = term
        lines.append({"v": key, "segs": segs})
    ctx["skills"] = lines
    ctx["show"]["skills"] = bool(lines)

    # Experience
    roles = {r.source_id: r for r in master.roles}
    out_roles = []
    for rid in t.role_ids:
        r = roles[rid]
        v, m = _item_variant(meta.roles, rid, "role")
        out_roles.append({
            "v": v,
            "left": segments(r.title, *_slot(meta, v, "left")),
            "right": segments(r.dates or "", *_slot(meta, v, "right")),
            "line2": {"left": segments(r.company, *_slot(meta, v + "~2", "left")),
                      "right": segments(r.location or "", *_slot(meta, v + "~2", "right"))},
            "bullets": bullet_list(rid, v, m),
        })
    ctx["experience"] = out_roles
    ctx["show"]["experience"] = bool(out_roles)

    # Education
    edus = {e.source_id: e for e in master.education}
    out_edu = []
    for eid in t.education_ids:
        e = edus[eid]
        v, m = _item_variant(meta.education, eid, "edu")
        rb, ri = _slot(meta, v, "right")
        out_edu.append({
            "v": v,
            "left": segments(e.degree, *_slot(meta, v, "left")),
            "right": _from_spans(e.right_spans, e.right_text or "", rb, ri),
            "line2": {"left": segments(e.institution, *_slot(meta, v + "~2", "left")),
                      "right": segments(e.location or "", *_slot(meta, v + "~2", "right"))},
            "bullets": bullet_list(eid, v, m),
        })
    ctx["education"] = out_edu
    ctx["show"]["education"] = bool(out_edu)

    # Certifications
    certs = {c.source_id: c for c in master.certifications}
    out_certs = []
    for cid in t.certification_ids:
        c = certs[cid]
        n = meta.certs.get(cid, 0)
        segs = segments(c.name, True, False)
        if c.issuer:
            segs += segments(f" | {c.issuer}" + (" - " if c.date else ""))
        elif c.date:
            segs += segments(" - ")
        if c.date:
            segs += segments(c.date, False, True)
        out_certs.append({"v": f"cert.{n}", "segs": segs})
    for item in approved:
        if item.kind == "certification":
            out_certs.append({"v": "cert.0", "segs": segments(item.term, True, False)})
    ctx["certifications"] = out_certs
    ctx["show"]["certifications"] = bool(out_certs)

    # Projects
    projects = {p.source_id: p for p in master.projects}
    out_projects = []
    for pid in t.project_ids:
        if pid in dropped:
            continue
        pr = projects[pid]
        v, m = _item_variant(meta.projects, pid, "proj")
        kind = meta.variants.get(v, {}).get("kind")
        if kind == "project_inline" or (pr.inline and kind != "project_header"):
            b = (by_parent.get(pid) or [None])[0]
            gap_bold = _slot(meta, v, "gap")[0]
            segs = segments(f"{pr.name}:", True, False) + segments(" ", gap_bold, False)
            if b:
                mb = master_bullets.get(b.source_id)
                segs += segments(b.final_text, False, False, b.bold_terms, mb.italic if mb else [])
            out_projects.append({"v": v, "segs": segs, "bullets": []})
            continue
        lb, li = _slot(meta, v, "left")
        rb, ri = _slot(meta, v, "right")
        out_projects.append({
            "v": v,
            "left": _from_spans(pr.name_spans, pr.name, lb, li),
            "right": segments(pr.right_text or "", rb, ri),
            "rid": tpl.build_url_id(pr.link) if pr.link else "",
            "bullets": bullet_list(pid, v, m),
        })
    ctx["projects"] = out_projects
    ctx["show"]["projects"] = bool(out_projects)
    return ctx


def _drop_empty_runs(body) -> None:
    """docxtpl leaves an empty run on each side of every {%r %} tag; they draw nothing."""
    t_tag, rpr_tag = qn("w:t"), qn("w:rPr")
    for r in list(body.iter(qn("w:r"))):
        kids = [c for c in r if c.tag != rpr_tag]
        if all(c.tag == t_tag and not c.text for c in kids):
            r.getparent().remove(r)


def render_docx(t: TailoredResume, master: MasterResume, out_path: Path,
                template: TemplatePaths | None = None) -> Path:
    if t.layout != master.layout:
        raise RenderError("Layout tokens differ from the master. They are locked and may not change.")
    src = master.layout.source_docx
    if template is None:
        if not src or not Path(src).exists():
            raise RenderError(f"Master .docx not found at {src!r}. Re-import or fix paths.master_docx.")
        template = ensure_template(Path(src))
    tpl = DocxTemplate(str(template.template))
    ctx = build_context(t, master, template, tpl)
    tpl.render(ctx, autoescape=True)
    _drop_empty_runs(tpl.docx.element.body)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tpl.save(str(out_path))
    return out_path


def untailored(master: MasterResume) -> TailoredResume:
    """The master as a TailoredResume with nothing changed, in master order with master bold."""
    bullets: list[TailoredBullet] = []
    if master.summary:
        s = master.summary
        bullets.append(TailoredBullet(source_id=s.source_id, parent_id="summary", original_text=s.text,
                                      final_text=s.text, bold_terms=s.bold))
    for parent, kids in ([(r.source_id, r.bullets) for r in master.roles] +
                         [(p.source_id, p.bullets) for p in master.projects] +
                         [(e.source_id, e.details) for e in master.education]):
        for b in kids:
            bullets.append(TailoredBullet(source_id=b.source_id, parent_id=parent, original_text=b.text,
                                          final_text=b.text, bold_terms=b.bold))
    return TailoredResume(
        run_id="untailored", created_at=datetime.now(timezone.utc), jd_hash="", master_hash="",
        prompt_version="", model="", requirements=JobRequirements(), fit=FitResult(),
        role_ids=[r.source_id for r in master.roles],
        project_ids=[p.source_id for p in master.projects],
        education_ids=[e.source_id for e in master.education],
        certification_ids=[c.source_id for c in master.certifications],
        skill_ids=[s.source_id for s in master.skills],
        skill_category_order=list(master.order.skill_categories),
        bullets=bullets, layout=master.layout,
    )

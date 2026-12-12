"""Writes a TailoredResume to .docx using the locked layout tokens.

The master .docx is the base document, so its styles, bullet numbering, page
setup, theme, and header (name, contact line, icons, links) carry over as they
are. The body is cleared and rebuilt line by line, with every paragraph and run
given the formatting recorded at import. Nothing here changes a token to make
content fit; the fit loop drops content instead.
"""

from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING, WD_TAB_ALIGNMENT
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from tailor.models import (
    Decision,
    MasterResume,
    ParaStyle,
    RunStyle,
    Span,
    TailoredBullet,
    TailoredResume,
)
from tailor.validate.lexicon import find_spans

_ALIGN = {
    "left": WD_ALIGN_PARAGRAPH.LEFT,
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
    "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
}


class RenderError(RuntimeError):
    pass


class _Writer:
    def __init__(self, doc, tokens):
        self.doc = doc
        self.tokens = tokens
        self.body = doc.element.body
        self.style_names = {s.name for s in doc.styles}

    # ----- paragraphs -----
    def para(self, kind: str, *, first: bool = False, last: bool = False, right_tab: bool = False):
        st: ParaStyle = self.tokens.style(kind)
        p = self.doc.add_paragraph()
        if st.style_name and st.style_name in self.style_names:
            p.style = self.doc.styles[st.style_name]
        pf = p.paragraph_format
        pf.alignment = _ALIGN[st.alignment]
        before = st.first_space_before if first and st.first_space_before is not None else st.space_before
        after = st.last_space_after if last and st.last_space_after is not None else st.space_after
        pf.space_before, pf.space_after = Pt(before), Pt(after)
        if st.line_rule == "multiple" and st.line_value:
            pf.line_spacing = st.line_value
        elif st.line_rule == "at_least" and st.line_value:
            pf.line_spacing, pf.line_spacing_rule = Pt(st.line_value), WD_LINE_SPACING.AT_LEAST
        elif st.line_rule == "exact" and st.line_value:
            pf.line_spacing, pf.line_spacing_rule = Pt(st.line_value), WD_LINE_SPACING.EXACTLY
        if st.left_indent is not None:
            pf.left_indent = Pt(st.left_indent)
        if st.hanging_indent is not None:
            pf.first_line_indent = Pt(-st.hanging_indent)
        if st.num_id is not None:
            ppr = p._p.get_or_add_pPr()
            numpr = OxmlElement("w:numPr")
            ilvl = OxmlElement("w:ilvl")
            ilvl.set(qn("w:val"), "0")
            num = OxmlElement("w:numId")
            num.set(qn("w:val"), str(st.num_id))
            numpr.append(ilvl)
            numpr.append(num)
            ppr.insert(0, numpr) if ppr.find(qn("w:pStyle")) is None else ppr.find(qn("w:pStyle")).addnext(numpr)
        ppr = p._p.get_or_add_pPr()
        spacing = ppr.find(qn("w:spacing"))
        if spacing is not None:
            # Auto spacing only between lines of a group; the first and last line use
            # their own recorded values.
            if st.before_auto and not (first and st.first_space_before is not None):
                spacing.set(qn("w:beforeAutospacing"), "1")
            if st.after_auto and not (last and st.last_space_after is not None):
                spacing.set(qn("w:afterAutospacing"), "1")
        # Always written, so a style's own setting cannot change the spacing.
        ctx = OxmlElement("w:contextualSpacing")
        ctx.set(qn("w:val"), "1" if st.contextual_spacing else "0")
        ppr.insert_element_before(ctx, "w:mirrorIndents", "w:suppressOverlap", "w:jc", "w:textDirection",
                                  "w:textAlignment", "w:textboxTightWrap", "w:outlineLvl", "w:divId",
                                  "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange")
        if right_tab:
            indent = st.left_indent or 0.0
            pf.tab_stops.add_tab_stop(Pt(self.tokens.text_width - indent), WD_TAB_ALIGNMENT.RIGHT)
        return p, st

    # ----- runs -----
    def run(self, p, text: str, style: RunStyle, *, bold: bool | None = None, italic: bool | None = None):
        r = p.add_run(text)
        self._format(r._r, style, bold, italic)
        return r

    def _format(self, r_el, style: RunStyle, bold, italic):
        rpr = r_el.get_or_add_rPr()
        if style.char_style and style.char_style in self.style_names:
            rstyle = OxmlElement("w:rStyle")
            rstyle.set(qn("w:val"), self.doc.styles[style.char_style].style_id)
            rpr.insert(0, rstyle)
        fonts = OxmlElement("w:rFonts")
        for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            fonts.set(qn(attr), style.font)
        rpr.append(fonts)
        b = style.bold if bold is None else bold
        i = style.italic if italic is None else italic
        for tag, on in (("w:b", b), ("w:bCs", b), ("w:i", i), ("w:iCs", i), ("w:caps", style.all_caps)):
            el = OxmlElement(tag)
            if not on:
                el.set(qn("w:val"), "0")
            rpr.append(el)
        if style.color:
            c = OxmlElement("w:color")
            c.set(qn("w:val"), style.color)
            rpr.append(c)
        size = OxmlElement("w:sz")
        size.set(qn("w:val"), str(int(round(style.size * 2))))
        size_cs = OxmlElement("w:szCs")
        size_cs.set(qn("w:val"), str(int(round(style.size * 2))))
        rpr.append(size)
        rpr.append(size_cs)
        u = OxmlElement("w:u")
        u.set(qn("w:val"), "single" if style.underline else "none")
        rpr.append(u)

    def link(self, p, text: str, url: str, style: RunStyle):
        r_id = p.part.relate_to(url, RT.HYPERLINK, is_external=True)
        h = OxmlElement("w:hyperlink")
        h.set(qn("r:id"), r_id)
        r = OxmlElement("w:r")
        t = OxmlElement("w:t")
        t.text = text
        t.set(qn("xml:space"), "preserve")
        r.append(t)
        h.append(r)
        p._p.append(h)
        self._format(r, style, None, None)

    def bullet_runs(self, p, text: str, bold_terms: list[str], style: RunStyle):
        """Write text, bolding the chosen terms (first occurrence of each)."""
        spans: list[tuple[int, int]] = []
        for term in bold_terms:
            for s, e in find_spans(text, term):
                if not any(a < e and s < b for a, b in spans):
                    spans.append((s, e))
                    break
        pos = 0
        for s, e in sorted(spans):
            if s > pos:
                self.run(p, text[pos:s], style)
            self.run(p, text[s:e], style, bold=True)
            pos = e
        if pos < len(text):
            self.run(p, text[pos:], style)


def _spans_match(spans: list[Span], name: str) -> bool:
    return bool(spans) and "".join(s.text for s in spans).strip() == name.strip()


def render_docx(t: TailoredResume, master: MasterResume, out_path: Path) -> Path:
    tokens = t.layout
    if tokens != master.layout:
        raise RenderError("Layout tokens differ from the master. They are locked and may not change.")
    src = tokens.source_docx
    if not src or not Path(src).exists():
        raise RenderError(f"Master .docx not found at {src!r}. Re-import or fix paths.master_docx.")

    doc = Document(src)
    body = doc.element.body
    for child in list(body):
        if child.tag != qn("w:sectPr"):
            body.remove(child)
    w = _Writer(doc, tokens)

    dropped = set(t.dropped_ids)
    bullets_by_parent: dict[str, list[TailoredBullet]] = {}
    for b in t.bullets:
        if b.source_id not in dropped:
            bullets_by_parent.setdefault(b.parent_id, []).append(b)

    def write_bullets(kind: str, parent_id: str):
        items = bullets_by_parent.get(parent_id, [])
        st = tokens.style(kind)
        for k, b in enumerate(items):
            p, _ = w.para(kind, first=k == 0, last=k == len(items) - 1)
            w.bullet_runs(p, b.final_text, b.bold_terms, st.run("main"))

    def heading(key: str):
        text = master.order.headings.get(key, key.title())
        p, st = w.para("section_heading")
        w.run(p, text, st.run("main"))

    roles = {r.source_id: r for r in master.roles}
    projects = {p.source_id: p for p in master.projects}
    edus = {e.source_id: e for e in master.education}
    certs = {c.source_id: c for c in master.certifications}
    skills = {s.source_id: s for s in master.skills}
    approved = [i for i in t.missing_skills_review if i.decision == Decision.approved]

    for section in master.order.sections:
        if section == "summary" and master.summary and master.summary.source_id not in dropped:
            heading("summary")
            b = next(x for x in t.bullets if x.parent_id == "summary")
            p, st = w.para("summary")
            w.run(p, b.final_text, st.run("main"))

        elif section == "skills":
            lines = []
            for cat in t.skill_category_order:
                items = [skills[sid].name for sid in t.skill_ids if skills[sid].category == cat]
                items += [i.term for i in approved if i.category == cat and i.kind != "certification"]
                if items:
                    lines.append((cat, items))
            if lines:
                heading("skills")
                for cat, items in lines:
                    p, st = w.para("skill_line")
                    w.run(p, f"{cat}:", st.run("label"))
                    w.run(p, " " + ", ".join(items), st.run("main"))

        elif section == "experience":
            heading("experience")
            for rid in t.role_ids:
                r = roles[rid]
                p, st = w.para("role_title", right_tab=bool(r.dates))
                w.run(p, r.title, st.run("main"))
                if r.dates:
                    w.run(p, "\t" + r.dates, st.run("meta"))
                p, st = w.para("role_company", right_tab=bool(r.location))
                w.run(p, r.company, st.run("main"))
                if r.location:
                    w.run(p, "\t" + r.location, st.run("meta"))
                write_bullets("role_bullet", rid)

        elif section == "education":
            heading("education")
            for eid in t.education_ids:
                e = edus[eid]
                p, st = w.para("edu_degree", right_tab=bool(e.right_text))
                w.run(p, e.degree, st.run("main"))
                if e.right_text:
                    meta = st.run("meta")
                    w.run(p, "\t", meta)
                    if _spans_match(e.right_spans, e.right_text):
                        for s in e.right_spans:
                            w.run(p, s.text, meta, bold=s.bold, italic=s.italic)
                    else:
                        w.run(p, e.right_text, meta)
                p, st = w.para("edu_school", right_tab=bool(e.location))
                w.run(p, e.institution, st.run("main"))
                if e.location:
                    w.run(p, "\t" + e.location, st.run("meta"))
                write_bullets("edu_detail", eid)

        elif section == "certifications":
            approved_certs = [i for i in approved if i.kind == "certification"]
            if t.certification_ids or approved_certs:
                heading("certifications")
            for cid in t.certification_ids:
                c = certs[cid]
                p, st = w.para("cert_line")
                w.run(p, c.name, st.run("label"))
                if c.issuer:
                    w.run(p, f" | {c.issuer}" + (" - " if c.date else ""), st.run("main"))
                elif c.date:
                    w.run(p, " - ", st.run("main"))
                if c.date:
                    w.run(p, c.date, st.run("meta"))
            for item in approved_certs:
                p, st = w.para("cert_line")
                w.run(p, item.term, st.run("label"))

        elif section == "projects":
            shown = [pid for pid in t.project_ids if pid not in dropped]
            if shown:
                heading("projects")
            for pid in shown:
                pr = projects[pid]
                if pr.inline:
                    b = (bullets_by_parent.get(pid) or [None])[0]
                    p, st = w.para("project_inline")
                    w.run(p, f"{pr.name}:", st.run("label"))
                    if b:
                        w.run(p, " " + b.final_text, st.run("main"))
                    continue
                p, st = w.para("project_header", right_tab=bool(pr.right_text))
                main = st.run("main")
                if _spans_match(pr.name_spans, pr.name):
                    for s in pr.name_spans:
                        w.run(p, s.text, main, bold=s.bold, italic=s.italic)
                else:
                    w.run(p, pr.name, main)
                if pr.right_text:
                    meta = st.run("meta")
                    w.run(p, "\t", main)  # the gap is never underlined
                    if pr.link:
                        w.link(p, pr.right_text, pr.link, meta)
                    else:
                        # Same look as the link text, minus the link styling.
                        plain = meta.model_copy(update={"char_style": None, "underline": False, "color": None})
                        w.run(p, pr.right_text, plain)
                write_bullets("project_bullet", pid)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return out_path

"""Builds a docxtpl template from the master .docx.

The template is the reference copy (see normalize.py) with its body turned into
Jinja loops. Every body paragraph of the original becomes one prototype
"variant" and keeps its own paragraph and run properties byte for byte; only the
text inside the runs is replaced with tags. At render time each role, bullet,
project, skills line and so on picks the variant it came from, so a resume
rendered with no changes is the original, run for run.

Text slots are written as a loop over segments, each a piece of text with its
own bold and italic. A segment's run is the slot's original run with only bold
and italic set, so font, size, colour and spacing never change.

Section headings are kept as they are, with "keep with next" set so a heading
is never the last line of a page (the same for role, project and degree lines).
"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph

from tailor.importer.docx_import import ParaRef, import_docx
from tailor.template.normalize import NormalizeReport, _label_start, _tokens, normalize_docx
from tailor.validate.lexicon import Lexicon

# Bump to rebuild cached templates after a change to this module or normalize.py.
BUILDER_VERSION = "5"

W_R, W_T, W_TAB, W_RPR = qn("w:r"), qn("w:t"), qn("w:tab"), qn("w:rPr")
W_HYPERLINK = qn("w:hyperlink")
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"

LINE_KINDS = {"role_title", "role_company", "edu_degree", "edu_school", "project_header"}
TEXT_KINDS = {"role_bullet", "edu_detail", "project_bullet", "summary", "cert_line", "project_inline"}
KEEP_NEXT = {"heading", "role_title", "role_company", "edu_degree", "edu_school", "project_header"}


class TemplateError(RuntimeError):
    pass


# ---------- Small XML builders ----------


def _tag_run(text: str):
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = text
    r.append(t)
    return r


def _tag_para(text: str):
    p = OxmlElement("w:p")
    p.append(_tag_run(text))
    return p


def _flag_on(rpr, tag: str) -> bool:
    if rpr is None:
        return False
    el = rpr.find(qn(tag))
    return el is not None and el.get(qn("w:val"), "1") not in ("0", "false", "off")


def _rpr_variant(base, bold: bool, italic: bool):
    """Copy of base rPr with only bold and italic changed."""
    rpr = copy.deepcopy(base) if base is not None else OxmlElement("w:rPr")
    for tag in ("w:b", "w:bCs", "w:i", "w:iCs"):
        for el in rpr.findall(qn(tag)):
            rpr.remove(el)
    # Schema order: rStyle, rFonts, b, bCs, i, iCs, ...
    pos = 0
    for k, child in enumerate(rpr):
        if child.tag in (qn("w:rStyle"), qn("w:rFonts")):
            pos = k + 1
    adds = ([("w:b"), ("w:bCs")] if bold else []) + ([("w:i"), ("w:iCs")] if italic else [])
    for k, tag in enumerate(adds):
        rpr.insert(pos + k, OxmlElement(tag))
    return rpr


def _text_run(rpr, text: str):
    r = OxmlElement("w:r")
    if rpr is not None and len(rpr):
        r.append(rpr)
    t = OxmlElement("w:t")
    t.text = text
    t.set(XML_SPACE, "preserve")
    r.append(t)
    return r


def _segment_chain(var: str, base_rpr) -> list:
    """Runs that write each segment of var with the base run's formatting."""
    out = [_tag_run(f"{{%r for s in {var} %}}")]
    for cond, b, i in (("if s.b and s.i", True, True), ("elif s.b", True, False),
                       ("elif s.i", False, True), ("else", False, False)):
        out.append(_tag_run(f"{{%r {cond} %}}"))
        out.append(_text_run(_rpr_variant(base_rpr, b, i), "{{ s.t }}"))
    out.append(_tag_run("{%r endif %}"))
    out.append(_tag_run("{%r endfor %}"))
    return out


def _first_text_rpr(runs) -> tuple:
    """rPr of the first run with visible text, and its own bold and italic."""
    for r in runs:
        text = "".join(t.text or "" for t in r.findall(W_T))
        if text.strip():
            rpr = r.find(W_RPR)
            return rpr, _flag_on(rpr, "w:b"), _flag_on(rpr, "w:i")
    rpr = runs[0].find(W_RPR) if runs else None
    return rpr, _flag_on(rpr, "w:b"), _flag_on(rpr, "w:i")


def _new_para_like(p_el, keep_next: bool):
    """Empty paragraph with a copy of p_el's properties."""
    p = OxmlElement("w:p")
    ppr = p_el.find(qn("w:pPr"))
    if ppr is not None:
        p.append(copy.deepcopy(ppr))
    if keep_next:
        Paragraph(p, None).paragraph_format.keep_with_next = True
    return p


# ---------- Slot templating per kind of line ----------


@dataclass
class Slot:
    """Formatting the original run of a slot had, so data can say 'as written'."""

    b: bool = False
    i: bool = False


@dataclass
class Variant:
    kind: str
    slots: dict[str, Slot] = field(default_factory=dict)
    link: bool = False  # the right side is a hyperlink


def _all_runs(p_el) -> list:
    return [r for r in p_el.iter(W_R)]


def _templatize_line(p_el, var: str, keep_next: bool) -> tuple[object, Variant]:
    """'left<tab>right' line: two slots, the tab run kept as is."""
    runs = _all_runs(p_el)
    tab_k = next((k for k, r in enumerate(runs) if r.find(W_TAB) is not None), None)
    v = Variant(kind="line")
    p = _new_para_like(p_el, keep_next)
    left = runs if tab_k is None else runs[:tab_k]
    right = [] if tab_k is None else runs[tab_k + 1:]
    rpr, b, i = _first_text_rpr(left)
    v.slots["left"] = Slot(b, i)
    p.extend(_segment_chain(f"{var}.left", rpr))
    if tab_k is None:
        return p, v
    tab_run = OxmlElement("w:r")
    if runs[tab_k].find(W_RPR) is not None:
        tab_run.append(copy.deepcopy(runs[tab_k].find(W_RPR)))
    tab_run.append(OxmlElement("w:tab"))
    p.append(_tag_run(f"{{%r if {var}.right %}}"))
    p.append(tab_run)
    rpr, b, i = _first_text_rpr(right)
    v.slots["right"] = Slot(b, i)
    link_el = next((r.getparent() for r in right if r.getparent().tag == W_HYPERLINK), None)
    if link_el is not None:
        v.link = True
        h = OxmlElement("w:hyperlink")
        for k, val in link_el.attrib.items():
            if k != qn("r:id"):
                h.set(k, val)
        h.set(qn("r:id"), f"{{{{ {var}.rid }}}}")
        h.extend(_segment_chain(f"{var}.right", rpr))
        p.append(_tag_run(f"{{%r if {var}.rid %}}"))
        p.append(h)
        p.append(_tag_run("{%r else %}"))
        plain = copy.deepcopy(rpr) if rpr is not None else None
        if plain is not None:
            for tag in ("w:rStyle", "w:color", "w:u"):
                for el in plain.findall(qn(tag)):
                    plain.remove(el)
        p.extend(_segment_chain(f"{var}.right", plain))
        p.append(_tag_run("{%r endif %}"))
    else:
        p.extend(_segment_chain(f"{var}.right", rpr))
    p.append(_tag_run("{%r endif %}"))
    return p, v


def _templatize_text(p_el, var: str, kind: str) -> tuple[object, Variant]:
    """Whole paragraph is one slot (bullets, cert lines, inline projects)."""
    runs = _all_runs(p_el)
    p = _new_para_like(p_el, False)
    if kind in ("cert_line", "project_inline"):
        # These mix a bold label with plain text; the base is the plain look.
        rpr = runs[0].find(W_RPR) if runs else None
        rpr, b, i = _rpr_variant(rpr, False, False), False, False
    else:
        rpr, b, i = _first_text_rpr(runs)
    p.extend(_segment_chain(f"{var}.segs", rpr))
    v = Variant(kind="text", slots={"segs": Slot(b, i)})
    if kind == "project_inline":
        # Is the space after "Label:" part of the bold label? Written back the same way.
        chars = [(ch, _flag_on(r.find(W_RPR), "w:b")) for r in runs
                 for t in r.findall(W_T) for ch in (t.text or "")]
        k = next((n for n, (ch, _) in enumerate(chars) if ch == ":"), None)
        if k is not None and k + 1 < len(chars):
            v.slots["gap"] = Slot(b=chars[k + 1][1])
    return p, v


def _templatize_skill(p_el, var: str) -> tuple[object, Variant]:
    """Bold label kept as written; the items after it are one slot."""
    toks = _tokens(p_el)
    start = _label_start(p_el) or 0
    end = next((k for k in range(start, len(toks)) if ":" in toks[k][2]), start)
    label_runs = []
    for r, _, _ in toks[: end + 1]:
        if r not in label_runs:
            label_runs.append(r)
    rest = [r for r in _all_runs(p_el) if r not in label_runs]
    p = _new_para_like(p_el, False)
    for r in label_runs:
        p.append(copy.deepcopy(r))
    rpr, b, i = _first_text_rpr(rest) if rest else (label_runs[-1].find(W_RPR), False, False)
    if rest == [] and rpr is not None:
        rpr = _rpr_variant(rpr, False, False)
    p.extend(_segment_chain(f"{var}.segs", rpr))
    return p, Variant(kind="skill", slots={"segs": Slot(b, i)})


# ---------- The whole template ----------


@dataclass
class TemplateMeta:
    """What the renderer needs to pick variants. Keys are source_ids of the reference import."""

    builder: str
    sections: list[str]
    roles: dict[str, dict] = field(default_factory=dict)  # sid -> {"v": n, "bullets": [bullet sids]}
    projects: dict[str, dict] = field(default_factory=dict)
    education: dict[str, dict] = field(default_factory=dict)
    certs: dict[str, int] = field(default_factory=dict)
    skills: dict[str, int] = field(default_factory=dict)  # category -> variant
    variants: dict[str, dict] = field(default_factory=dict)  # "role.0" -> Variant as dict
    normalize: dict = field(default_factory=dict)


def _chain(var: str, keyed: list[tuple[str, list]]) -> list:
    """{%p if var.v == key %} paragraphs {%p elif ...%} ... {%p endif %}."""
    out = []
    for n, (key, paras) in enumerate(keyed):
        out.append(_tag_para(f'{{%p {"if" if n == 0 else "elif"} {var}.v == "{key}" %}}'))
        out.extend(paras)
    if keyed:
        out.append(_tag_para("{%p endif %}"))
    return out


def build_template(reference: Path, out: Path) -> TemplateMeta:
    result = import_docx(reference, Lexicon())
    master = result.master
    doc = Document(str(reference))
    paras = doc.paragraphs
    body = doc.element.body
    if body.find(qn("w:tbl")) is not None:
        raise TemplateError("Tables in the resume body are not supported by the template builder.")

    meta = TemplateMeta(builder=BUILDER_VERSION, sections=list(master.order.sections))
    by_section: dict[str, list[ParaRef]] = {}
    headings: dict[str, object] = {}
    for ref in result.paragraphs:
        if ref.kind == "heading":
            headings[ref.section] = paras[ref.index]._p
        else:
            by_section.setdefault(ref.section, []).append(ref)

    def tmpl(ref: ParaRef, var: str, key: str):
        p_el = paras[ref.index]._p
        if ref.kind in LINE_KINDS:
            p, v = _templatize_line(p_el, var, ref.kind in KEEP_NEXT)
        elif ref.kind == "skill_line":
            p, v = _templatize_skill(p_el, var)
        else:
            p, v = _templatize_text(p_el, var, ref.kind)
        v.kind = ref.kind
        meta.variants[key] = asdict(v)
        return p

    new_body: list = []
    for section in master.order.sections:
        refs = by_section.get(section, [])
        heading = copy.deepcopy(headings[section])
        Paragraph(heading, None).paragraph_format.keep_with_next = True
        new_body.append(_tag_para(f"{{%p if show.{section} %}}"))
        new_body.append(heading)

        if section == "summary":
            first = next((r for r in refs if r.kind == "summary"), None)
            if first:
                new_body.append(_tag_para("{%p if summary %}"))
                new_body.append(tmpl(first, "summary", "summary"))
                new_body.append(_tag_para("{%p endif %}"))

        elif section == "skills":
            keyed = []
            for r in refs:
                key = f"skill.{r.item}"
                meta.skills[master.order.skill_categories[r.item]] = r.item
                keyed.append((key, [tmpl(r, "l", key)]))
            new_body.append(_tag_para("{%p for l in skills %}"))
            new_body.extend(_chain("l", keyed))
            new_body.append(_tag_para("{%p endfor %}"))

        elif section in ("experience", "education", "projects"):
            item_kinds = {"experience": ("role_title", "role_company"),
                          "education": ("edu_degree", "edu_school"),
                          "projects": ("project_header", "project_inline")}[section]
            sub_kind = {"experience": "role_bullet", "education": "edu_detail",
                        "projects": "project_bullet"}[section]
            items = {"experience": master.roles, "education": master.education,
                     "projects": master.projects}[section]
            store = {"experience": meta.roles, "education": meta.education,
                     "projects": meta.projects}[section]
            prefix = {"experience": "role", "education": "edu", "projects": "proj"}[section]
            heads: dict[int, list] = {}
            subs = []
            for r in refs:
                if r.kind in item_kinds:
                    # The second line (company, school) reads it.line2 and has its own meta key.
                    second = r.kind in ("role_company", "edu_school")
                    heads.setdefault(r.item, []).append(
                        tmpl(r, "it.line2" if second else "it", f"{prefix}.{r.item}" + ("~2" if second else "")))
                elif r.kind == sub_kind:
                    key = f"{prefix}.{r.item}.{r.sub}"
                    subs.append((key, [tmpl(r, "b", key)]))
            for n, item in enumerate(items):
                kids = item.bullets if hasattr(item, "bullets") else item.details
                store[item.source_id] = {"v": f"{prefix}.{n}", "bullets": [b.source_id for b in kids]}
            new_body.append(_tag_para("{%p for it in " + section + " %}"))
            new_body.extend(_chain("it", [(f"{prefix}.{n}", ps) for n, ps in sorted(heads.items())]))
            if subs:
                new_body.append(_tag_para("{%p for b in it.bullets %}"))
                new_body.extend(_chain("b", subs))
                new_body.append(_tag_para("{%p endfor %}"))
            new_body.append(_tag_para("{%p endfor %}"))

        elif section == "certifications":
            keyed = []
            for r in refs:
                key = f"cert.{r.item}"
                meta.certs[master.certifications[r.item].source_id] = r.item
                keyed.append((key, [tmpl(r, "c", key)]))
            new_body.append(_tag_para("{%p for c in certifications %}"))
            new_body.extend(_chain("c", keyed))
            new_body.append(_tag_para("{%p endfor %}"))

        new_body.append(_tag_para("{%p endif %}"))

    sect = body.find(qn("w:sectPr"))
    for child in list(body):
        body.remove(child)
    body.extend(new_body)
    if sect is not None:
        body.append(sect)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))
    return meta


# ---------- Cache ----------


@dataclass
class TemplatePaths:
    folder: Path
    reference: Path
    template: Path
    meta: TemplateMeta


def ensure_template(master_docx: Path, cache_root: Path | None = None,
                    *, rebuild: bool = False) -> TemplatePaths:
    """Reference copy, template and meta for this master docx, built once and cached.

    The cache key is the docx bytes plus the builder version, so editing the docx
    or this code rebuilds it.
    """
    master_docx = Path(master_docx)
    if not master_docx.exists():
        raise TemplateError(f"Master .docx not found at {master_docx}.")
    digest = hashlib.sha256(master_docx.read_bytes() + BUILDER_VERSION.encode()).hexdigest()[:16]
    root = Path(cache_root) if cache_root else master_docx.parent / "template"
    folder = root / digest
    ref, tpl, meta_path = folder / "reference.docx", folder / "template.docx", folder / "meta.json"
    if not rebuild and ref.exists() and tpl.exists() and meta_path.exists():
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        return TemplatePaths(folder, ref, tpl, TemplateMeta(**data))
    folder.mkdir(parents=True, exist_ok=True)
    report: NormalizeReport = normalize_docx(master_docx, ref)
    meta = build_template(ref, tpl)
    meta.normalize = asdict(report)
    meta_path.write_text(json.dumps(asdict(meta), indent=1), encoding="utf-8")
    return TemplatePaths(folder, ref, tpl, meta)

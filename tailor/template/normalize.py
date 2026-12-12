"""Makes the reference copy of the master .docx.

The reference is the master with the smallest changes needed for LibreOffice to
lay it out the way Word does, plus the fixes the importer applies to the text:

1. A header line that pushes dates or a location right with a pile of default
   tabs and spaces gets one right-aligned tab stop at the margin and a single
   tab instead. Word and LibreOffice measure default tabs differently, so the
   pile wraps in LibreOffice; one right tab lands in the same place in both.
2. On skills lines, stray text before the bold label is dropped (one or two
   characters) or moved to the end of the line above (a stray paragraph break).
3. A bulleted paragraph's mark loses bold and italic. The mark only styles the
   bullet glyph; Word draws it upright anyway, LibreOffice slants it.

Nothing else changes: styles, fonts, sizes, spacing, numbering, borders, the
page header and every other property stay as they are. The template is built
from this copy, and the golden test compares the rendered template against it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from tailor.importer.docx_import import _section_of

W_R, W_T, W_TAB = qn("w:r"), qn("w:t"), qn("w:tab")


@dataclass
class NormalizeReport:
    tab_lines: list[int] = field(default_factory=list)  # paragraph indexes given a right tab
    text_fixes: list[str] = field(default_factory=list)
    upright_bullets: list[int] = field(default_factory=list)


def upright_bullet(p_el) -> bool:
    """Drop bold and italic from a numbered paragraph's mark. Returns True if changed."""
    ppr = p_el.pPr
    if ppr is None or ppr.find(qn("w:numPr")) is None:
        return False
    rpr = ppr.find(qn("w:rPr"))
    if rpr is None:
        return False
    hits = [c for c in rpr if c.tag in (qn("w:b"), qn("w:bCs"), qn("w:i"), qn("w:iCs"))]
    for c in hits:
        rpr.remove(c)
    return bool(hits)


def _tokens(p_el) -> list[tuple]:
    """(run, child, text) for every text and tab child of every run, in reading order."""
    out = []
    for r in p_el.iter(W_R):
        for child in r:
            if child.tag == W_T:
                out.append((r, child, child.text or ""))
            elif child.tag == W_TAB:
                out.append((r, child, "\t"))
    return out


def _drop_empty_runs(p_el) -> None:
    for r in list(p_el.iter(W_R)):
        if not any(c.tag != qn("w:rPr") for c in r):
            r.getparent().remove(r)


def text_width_twips(doc) -> int:
    sec = doc.sections[0]
    return int(round((sec.page_width - sec.left_margin - sec.right_margin) / 635))  # EMU -> twips


def _left_indent(p_el) -> int:
    ind = p_el.find(f"{qn('w:pPr')}/{qn('w:ind')}")
    if ind is None:
        return 0
    val = ind.get(qn("w:left")) or ind.get(qn("w:start")) or "0"
    return int(val)


def collapse_tabs(p_el, width: int) -> bool:
    """Turn 'left<tabs and spaces>right' into 'left<tab>right' with a right tab stop.

    Returns True if the paragraph was changed.
    """
    toks = _tokens(p_el)
    tabs = [k for k, t in enumerate(toks) if t[2] == "\t"]
    if not tabs:
        return False
    i1, i2 = tabs[0], tabs[-1]
    left = "".join(t[2] for t in toks[:i1])
    if not left.strip():
        return False
    if any(t[2].strip() for t in toks[i1:i2]):
        return False  # text between tabs: not a simple left/right line
    j = next((k for k in range(i2 + 1, len(toks)) if toks[k][2].strip()), None)
    if j is None:
        return False
    for k in range(i1 + 1, j):
        _, child, _ = toks[k]
        child.getparent().remove(child)
    first = toks[j][1]
    first.text = first.text.lstrip()
    _drop_empty_runs(p_el)

    ppr = p_el.get_or_add_pPr()
    old = ppr.find(qn("w:tabs"))
    if old is not None:
        ppr.remove(old)
    tabs_el = ppr.get_or_add_tabs()
    tab = OxmlElement("w:tab")
    tab.set(qn("w:val"), "right")
    tab.set(qn("w:pos"), str(width - _left_indent(p_el)))
    tabs_el.append(tab)
    return True


def _bold(r) -> bool:
    rpr = r.find(qn("w:rPr"))
    el = rpr.find(qn("w:b")) if rpr is not None else None
    return el is not None and el.get(qn("w:val"), "1") not in ("0", "false", "off")


def _label_start(p_el) -> int | None:
    """Token index where the bold 'Label:' of a skills line starts."""
    toks = _tokens(p_el)
    for k, (r, _, text) in enumerate(toks):
        if _bold(r) and ":" in text:
            j = k
            while j > 0 and _bold(toks[j - 1][0]) and toks[j - 1][2].strip():
                j -= 1
            return j
    return None


def fix_skill_line(p_el, prev_el, report: NormalizeReport) -> None:
    toks = _tokens(p_el)
    start = _label_start(p_el)
    if not start:
        return
    before = "".join(t[2] for t in toks[:start])
    stray = re.sub(r"\s+", " ", before).strip()
    if not stray:
        return
    for _, child, _ in toks[:start]:
        child.getparent().remove(child)
    _drop_empty_runs(p_el)
    if len(stray) <= 2:
        report.text_fixes.append(f'dropped stray "{stray}"')
        return
    if prev_el is None:
        return
    prev = [t for t in _tokens(prev_el) if t[1].tag == W_T and t[2]]
    if not prev:
        return
    last = prev[-1][1]
    head = last.text.rstrip()
    joiner = " " if head.endswith((",", "|")) else ", "
    last.text = head + joiner + stray
    last.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    report.text_fixes.append(f'moved "{stray}" to the end of the line above')


def normalize_docx(src: Path, dst: Path) -> NormalizeReport:
    doc = Document(str(src))
    width = text_width_twips(doc)
    report = NormalizeReport()
    section = None
    prev_skill = None
    for idx, p in enumerate(doc.paragraphs):
        key = _section_of(p)
        if key:
            section, prev_skill = key, None
            continue
        if not p.text.strip():
            continue
        if upright_bullet(p._p):
            report.upright_bullets.append(idx)
        if section == "skills":
            fix_skill_line(p._p, prev_skill, report)
            prev_skill = p._p
            continue
        if collapse_tabs(p._p, width):
            report.tab_lines.append(idx)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dst))
    return report

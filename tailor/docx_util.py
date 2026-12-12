"""Helpers for reading formatting out of a .docx.

Word lets formatting come from many places: the run, its paragraph style, the
style it is based on, and the document defaults. These helpers walk that chain
so we record what actually renders, not just what is set on the run.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from docx.document import Document as DocxDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml.ns import nsmap, qn
from docx.shared import Length
from docx.text.hyperlink import Hyperlink
from docx.text.paragraph import Paragraph
from docx.text.run import Run
from lxml import etree

from tailor.models import ParaStyle, RunStyle

TWIP = 20  # twentieths of a point


def xpath(el, query: str) -> list:
    return etree._Element.xpath(el, query, namespaces=nsmap)


# ---------- Runs ----------


@dataclass
class Piece:
    """One run of text in reading order, with the link it sits in, if any."""

    run: Run
    text: str
    start: int  # offset in the paragraph text
    link: str | None = None


def pieces(p: Paragraph) -> list[Piece]:
    out: list[Piece] = []
    pos = 0
    for item in p.iter_inner_content():
        if isinstance(item, Hyperlink):
            url = item.address or None
            if url and item.fragment:
                url = f"{url}#{item.fragment}"
            for r in item.runs:
                out.append(Piece(r, r.text, pos, url))
                pos += len(r.text)
        else:
            out.append(Piece(item, item.text, pos))
            pos += len(item.text)
    return out


def piece_at(ps: list[Piece], offset: int) -> Piece | None:
    for pc in ps:
        if pc.start <= offset < pc.start + len(pc.text):
            return pc
    return None


class StyleResolver:
    """Resolves effective run and paragraph formatting for one document."""

    def __init__(self, doc: DocxDocument):
        self.doc = doc
        styles_el = doc.styles.element
        self._default_rpr = (xpath(styles_el, "./w:docDefaults/w:rPrDefault/w:rPr") or [None])[0]
        self._default_ppr = (xpath(styles_el, "./w:docDefaults/w:pPrDefault/w:pPr") or [None])[0]
        self._theme_fonts = self._read_theme_fonts()

    # -- theme --
    def _read_theme_fonts(self) -> dict[str, str]:
        fonts = {"minor": "Calibri", "major": "Calibri Light"}
        for rel in self.doc.part.rels.values():
            if rel.reltype.endswith("/theme"):
                root = etree.fromstring(rel.target_part.blob)
                ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
                for key in ("minor", "major"):
                    found = root.xpath(f"//a:{key}Font/a:latin/@typeface", namespaces=ns)
                    if found:
                        fonts[key] = found[0]
        return fonts

    def _font_from_rpr(self, rpr) -> str | None:
        if rpr is None:
            return None
        fonts = xpath(rpr, "./w:rFonts")
        if not fonts:
            return None
        f = fonts[0]
        if f.get(qn("w:ascii")):
            return f.get(qn("w:ascii"))
        theme = f.get(qn("w:asciiTheme"))
        if theme:
            return self._theme_fonts["major" if theme.startswith("major") else "minor"]
        return None

    def _style_chain(self, style):
        while style is not None:
            yield style
            style = style.base_style

    def run_style(self, run: Run, p: Paragraph) -> RunStyle:
        font = run.font.name
        if font is None:
            font = self._font_from_rpr(run._r.rPr)
        size = run.font.size.pt if run.font.size else None
        bold, italic, caps, underline = run.bold, run.italic, run.font.all_caps, run.underline

        def rgb(font) -> str | None:
            try:
                return str(font.color.rgb) if font.color is not None and font.color.rgb else None
            except (AttributeError, ValueError):
                return None

        color = rgb(run.font)
        char_style = None
        if run.style is not None and run.style.name != "Default Paragraph Font":
            char_style = run.style.name
        for st in list(self._style_chain(run.style if run.style else None)) + list(
            self._style_chain(p.style)
        ):
            f = st.font
            font = font or f.name or self._font_from_rpr(st.element.rPr)
            size = size or (f.size.pt if f.size else None)
            bold = f.bold if bold is None else bold
            italic = f.italic if italic is None else italic
            caps = f.all_caps if caps is None else caps
            underline = f.underline if underline is None else underline
            color = color or rgb(f)
        if font is None:
            font = self._font_from_rpr(self._default_rpr) or self._theme_fonts["minor"]
        if size is None and self._default_rpr is not None:
            sz = xpath(self._default_rpr, "./w:sz/@w:val")
            size = int(sz[0]) / 2 if sz else None
        return RunStyle(
            font=font,
            size=size or 11.0,
            bold=bool(bold),
            italic=bool(italic),
            all_caps=bool(caps),
            underline=bool(underline),
            color=color,
            char_style=char_style,
        )

    # -- paragraphs --
    def _ppr_value(self, p: Paragraph, getter):
        """First non-None value from the paragraph, then its style chain."""
        v = getter(p.paragraph_format)
        if v is not None:
            return v
        for st in self._style_chain(p.style):
            v = getter(st.paragraph_format)
            if v is not None:
                return v
        return None

    def _default_spacing(self, attr: str) -> float:
        if self._default_ppr is None:
            return 0.0
        v = xpath(self._default_ppr, f"./w:spacing/@w:{attr}")
        return int(v[0]) / TWIP if v else 0.0

    def para_style(self, p: Paragraph, runs: dict[str, RunStyle]) -> ParaStyle:
        sb = self._ppr_value(p, lambda f: f.space_before)
        sa = self._ppr_value(p, lambda f: f.space_after)
        align = self._ppr_value(p, lambda f: f.alignment)
        rule = self._ppr_value(p, lambda f: f.line_spacing_rule)
        line = self._ppr_value(p, lambda f: f.line_spacing)
        left = p.paragraph_format.left_indent
        first = p.paragraph_format.first_line_indent

        line_rule, line_value = None, None
        if rule in (WD_LINE_SPACING.AT_LEAST,):
            line_rule, line_value = "at_least", Length(line).pt if line is not None else None
        elif rule == WD_LINE_SPACING.EXACTLY:
            line_rule, line_value = "exact", Length(line).pt if line is not None else None
        elif line is not None:
            line_rule, line_value = "multiple", float(line)

        num_ids = xpath(p._p, "./w:pPr/w:numPr/w:numId/@w:val")

        def on(val: str | None) -> bool:
            return val not in ("0", "false", "off")

        # contextualSpacing: the paragraph's own setting wins, then its style chain.
        contextual = None
        for el in [p._p] + [st.element for st in self._style_chain(p.style)]:
            found = xpath(el, "./w:pPr/w:contextualSpacing")
            if found:
                contextual = on(found[0].get(qn("w:val")))
                break
        spacing = (xpath(p._p, "./w:pPr/w:spacing") or [None])[0]
        before_auto = spacing is not None and on(spacing.get(qn("w:beforeAutospacing"), "0"))
        after_auto = spacing is not None and on(spacing.get(qn("w:afterAutospacing"), "0"))
        return ParaStyle(
            contextual_spacing=bool(contextual),
            before_auto=before_auto,
            after_auto=after_auto,
            alignment=_ALIGN.get(align, "left"),
            space_before=sb.pt if sb is not None else self._default_spacing("before"),
            space_after=sa.pt if sa is not None else self._default_spacing("after"),
            line_rule=line_rule,
            line_value=round(line_value, 4) if line_value is not None else None,
            left_indent=round(left.pt, 2) if left is not None else None,
            hanging_indent=round(-first.pt, 2) if first is not None and first < 0 else None,
            style_name=p.style.name if p.style is not None else None,
            num_id=int(num_ids[0]) if num_ids else None,
            runs=runs,
        )


_ALIGN = {
    WD_ALIGN_PARAGRAPH.LEFT: "left",
    WD_ALIGN_PARAGRAPH.CENTER: "center",
    WD_ALIGN_PARAGRAPH.RIGHT: "right",
    WD_ALIGN_PARAGRAPH.JUSTIFY: "justify",
}


# ---------- Text ----------

_GAP_RE = re.compile(r"\t+|\s{3,}")


def split_left_right(text: str) -> tuple[str, str | None]:
    """Split a header line into left text and right text (dates, locations).

    Many resumes push dates right with tabs or runs of spaces. The first such
    gap marks the split; whitespace in the right part is collapsed.
    """
    m = _GAP_RE.search(text)
    if not m:
        return text.strip(), None
    left = text[: m.start()].strip()
    right = re.sub(r"\s+", " ", text[m.end():]).strip()
    return left, right or None


def is_list_paragraph(p: Paragraph) -> bool:
    if xpath(p._p, "./w:pPr/w:numPr/w:numId"):
        return True
    style = p.style
    while style is not None:
        if xpath(style.element, "./w:pPr/w:numPr/w:numId"):
            return True
        style = style.base_style
    return False


def part_sha(part) -> str | None:
    """sha256 of a header or footer part's XML, or None if the part is empty."""
    import hashlib

    if part is None:
        return None
    # Revision ids (w:rsid*) are editing noise that export strips, so ignore them.
    el = etree.fromstring(etree.tostring(part.element))
    for node in el.iter():
        for attr in [a for a in node.attrib if "rsid" in a]:
            del node.attrib[attr]
    blob = etree.tostring(el, method="c14n")
    return hashlib.sha256(blob).hexdigest()

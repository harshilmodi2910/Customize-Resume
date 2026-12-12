"""Builds locked LayoutTokens from sample paragraphs gathered during import."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from docx.document import Document as DocxDocument
from docx.text.paragraph import Paragraph

from tailor.docx_util import Piece, StyleResolver, part_sha
from tailor.models import LayoutTokens, ParaStyle, RunStyle


@dataclass
class Sample:
    """One paragraph of a given kind, with the pieces that show each run role."""

    paragraph: Paragraph
    roles: dict[str, Piece]  # "main", "label", "meta"
    first_in_group: bool = False
    last_in_group: bool = False


@dataclass
class SampleBook:
    by_kind: dict[str, list[Sample]] = field(default_factory=dict)

    def add(self, kind: str, sample: Sample) -> None:
        self.by_kind.setdefault(kind, []).append(sample)


def _mode(values, keep_none: bool = False):
    """Most common value. With keep_none, "not set" counts as a value too."""
    if not keep_none:
        values = [v for v in values if v is not None]
    if not values:
        return None
    return Counter(values).most_common(1)[0][0]


def _style_for(kind: str, samples: list[Sample], res: StyleResolver) -> ParaStyle:
    styles = []
    for s in samples:
        runs = {role: res.run_style(pc.run, s.paragraph) for role, pc in s.roles.items()}
        styles.append((s, res.para_style(s.paragraph, runs)))

    # Typical values come from lines in the middle of a group, so the extra space
    # on a first or last line does not leak into every line.
    middle = [st for s, st in styles if not s.first_in_group and not s.last_in_group]
    pool = middle or [st for _, st in styles]
    firsts = [st.space_before for s, st in styles if s.first_in_group]
    lasts = [st.space_after for s, st in styles if s.last_in_group]

    run_keys = {k for _, st in styles for k in st.runs}
    runs: dict[str, RunStyle] = {}
    for key in run_keys:
        runs[key] = _mode([st.runs[key] for _, st in styles if key in st.runs])

    base = pool[0]
    return ParaStyle(
        alignment=_mode([st.alignment for st in pool]) or base.alignment,
        space_before=_mode([st.space_before for st in pool]) or 0.0,
        space_after=_mode([st.space_after for st in pool]) or 0.0,
        first_space_before=_mode(firsts),
        last_space_after=_mode(lasts),
        line_rule=_mode([st.line_rule for st in pool]),
        line_value=_mode([st.line_value for st in pool if st.line_rule == _mode([x.line_rule for x in pool])]),
        contextual_spacing=bool(_mode([st.contextual_spacing for st in pool])),
        before_auto=bool(_mode([st.before_auto for st in pool])),
        after_auto=bool(_mode([st.after_auto for st in pool])),
        left_indent=_mode([st.left_indent for st in pool], keep_none=True),
        hanging_indent=_mode([st.hanging_indent for st in pool], keep_none=True),
        style_name=_mode([st.style_name for st in pool]),
        num_id=_mode([st.num_id for st in pool], keep_none=True),
        runs=runs,
    )


def build_layout(doc: DocxDocument, book: SampleBook, source_path: str) -> LayoutTokens:
    res = StyleResolver(doc)
    sec = doc.sections[0]
    header = None if sec.header.is_linked_to_previous else sec.header
    footer = None if sec.footer.is_linked_to_previous else sec.footer
    has_header = header is not None and bool(
        "".join(p.text for p in header.paragraphs).strip()
        or len(header._element.xpath(".//w:drawing"))
    )
    has_footer = footer is not None and bool("".join(p.text for p in footer.paragraphs).strip())

    styles = {kind: _style_for(kind, samples, res) for kind, samples in book.by_kind.items()}
    return LayoutTokens(
        page_width=sec.page_width.pt,
        page_height=sec.page_height.pt,
        margin_top=sec.top_margin.pt,
        margin_bottom=sec.bottom_margin.pt,
        margin_left=sec.left_margin.pt,
        margin_right=sec.right_margin.pt,
        styles=styles,
        has_header=has_header,
        has_footer=has_footer,
        header_sha=part_sha(header.part) if has_header else None,
        footer_sha=part_sha(footer.part) if has_footer else None,
        source_docx=source_path,
    )

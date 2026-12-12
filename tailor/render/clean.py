"""Removes personal and editing metadata from the exported .docx, then verifies it.

Cleaned: core properties (author, last modified by, comments, revision and the
rest), extended properties (company, manager, template, editing time), custom
properties, comments, tracked changes, revision ids, and watermarks. Headers
and footers must match the master's exactly.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from lxml import etree

from tailor.docx_util import part_sha, xpath
from tailor.models import AuditReport, LayoutTokens

_TRACKED = ".//w:ins | .//w:del | .//w:moveFrom | .//w:moveTo"
_CHANGES = (".//w:rPrChange | .//w:pPrChange | .//w:sectPrChange | .//w:tblPrChange | "
            ".//w:trPrChange | .//w:tcPrChange | .//w:numberingChange")
_COMMENT_MARKS = ".//w:commentRangeStart | .//w:commentRangeEnd | .//w:commentReference"
_WATERMARK_IDS = re.compile(r"WaterMark|Watermark", re.IGNORECASE)
_PERSONAL_PARTS = ("comments", "commentsExtended", "commentsIds", "commentsExtensible", "people",
                   "custom-properties")


def _story_parts(doc):
    parts = [doc.part]
    for sec in doc.sections:
        for hf in (sec.header, sec.footer, sec.first_page_header, sec.first_page_footer,
                   sec.even_page_header, sec.even_page_footer):
            if not hf.is_linked_to_previous:
                parts.append(hf.part)
    seen, out = set(), []
    for p in parts:
        if id(p) not in seen:
            seen.add(id(p))
            out.append(p)
    return out


def _strip_rsids(el) -> None:
    for node in el.iter():
        for attr in list(node.attrib):
            if "rsid" in attr:
                del node.attrib[attr]


def _clean_story(el) -> int:
    """Accept tracked insertions, drop deletions, remove comment marks. Returns edits made."""
    edits = 0
    for node in xpath(el, _TRACKED):
        tag = etree.QName(node).localname
        parent = node.getparent()
        if tag in ("ins", "moveTo") and parent is not None:
            for child in list(node):
                node.addprevious(child)
        if parent is not None:
            parent.remove(node)
            edits += 1
    for node in xpath(el, _CHANGES) + xpath(el, _COMMENT_MARKS):
        node.getparent().remove(node)
        edits += 1
    _strip_rsids(el)
    return edits


def _remove_watermarks(el) -> int:
    removed = 0
    for node in xpath(el, ".//w:pict | .//w:drawing"):
        ids = " ".join(str(v) for n in node.iter() for v in n.attrib.values())
        if _WATERMARK_IDS.search(ids):
            run = node.getparent()
            run.remove(node)
            removed += 1
    return removed


def clean_docx(path: Path, title: str) -> None:
    doc = Document(str(path))
    for part in _story_parts(doc):
        _clean_story(part.element)
        _remove_watermarks(part.element)

    # Settings: stop tracking changes; drop the revision id list.
    settings = doc.settings.element
    for tag in ("w:trackRevisions", "w:rsids", "w:attachedTemplate", "w:documentProtection"):
        for node in xpath(settings, f"./{tag}"):
            settings.remove(node)

    # Parts that carry names or notes.
    for rel_id, rel in list(doc.part.rels.items()):
        name = rel.reltype.rsplit("/", 1)[-1]
        if name in _PERSONAL_PARTS:
            doc.part.drop_rel(rel_id)
    pkg_rels = doc.part.package.rels
    for rel_id, rel in list(pkg_rels.items()):
        if rel.reltype.rsplit("/", 1)[-1] in _PERSONAL_PARTS:
            pkg_rels.pop(rel_id)

    cp = doc.core_properties
    now = datetime.now(timezone.utc).replace(microsecond=0)
    cp.author = ""
    cp.last_modified_by = ""
    cp.comments = ""
    cp.keywords = ""
    cp.category = ""
    cp.subject = ""
    cp.content_status = ""
    cp.identifier = ""
    cp.language = ""
    cp.version = ""
    cp.title = title
    cp.revision = 1
    cp.created = now
    cp.modified = now
    cp.last_printed = datetime(2000, 1, 1, tzinfo=timezone.utc)
    doc.save(str(path))
    _clean_app_xml(path)


def _clean_app_xml(path: Path) -> None:
    """Blank company, manager, template and editing stats in docProps/app.xml."""
    import zipfile

    tmp = path.with_suffix(".tmp.docx")
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "docProps/app.xml":
                root = etree.fromstring(data)
                for el in root:
                    name = etree.QName(el).localname
                    if name in ("Company", "Manager", "Template", "HyperlinkBase"):
                        el.text = ""
                    elif name == "TotalTime":
                        el.text = "0"
                data = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
            zout.writestr(item, data)
    tmp.replace(path)


def audit_docx(path: Path, tokens: LayoutTokens, title: str, report: AuditReport) -> None:
    """Re-open the cleaned file and record every check."""
    import zipfile

    doc = Document(str(path))
    cp = doc.core_properties
    leftovers = {k: v for k, v in {
        "author": cp.author, "last_modified_by": cp.last_modified_by, "comments": cp.comments,
        "keywords": cp.keywords, "category": cp.category, "subject": cp.subject,
    }.items() if v}
    report.add("docx_core_properties", not leftovers and cp.revision == 1 and cp.title == title,
               "author, last modified by, comments, keywords, category and subject are blank; "
               "revision is 1" if not leftovers else f"still set: {', '.join(leftovers)}")

    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        app = z.read("docProps/app.xml") if "docProps/app.xml" in names else b""
    company = re.search(rb"<(?:\w+:)?Company>([^<]+)<", app)
    report.add("docx_company_blank", company is None,
               "no company or manager in extended properties" if company is None else "company still set")
    bad_parts = [n for n in names if re.search(r"comments|people\.xml|custom\.xml", n, re.I)]
    report.add("docx_no_comments", not bad_parts, ", ".join(bad_parts) or "no comment or people parts")

    tracked = sum(len(xpath(p.element, _TRACKED)) + len(xpath(p.element, _CHANGES)) for p in _story_parts(doc))
    track_flag = bool(xpath(doc.settings.element, "./w:trackRevisions"))
    report.add("docx_no_tracked_changes", tracked == 0 and not track_flag,
               "no tracked changes and tracking is off" if tracked == 0 and not track_flag
               else f"{tracked} tracked changes found")
    marks = sum(_remove_watermarks(etree.fromstring(etree.tostring(p.element))) for p in _story_parts(doc))
    report.add("docx_no_watermark", marks == 0, "no watermark shapes" if marks == 0 else f"{marks} found")

    sec = doc.sections[0]
    header = None if sec.header.is_linked_to_previous else sec.header
    footer = None if sec.footer.is_linked_to_previous else sec.footer
    h_ok = (part_sha(header.part) if header is not None else None) == tokens.header_sha or (
        tokens.header_sha is None and (header is None or not "".join(p.text for p in header.paragraphs).strip()))
    f_ok = (part_sha(footer.part) if footer is not None else None) == tokens.footer_sha or (
        tokens.footer_sha is None and (footer is None or not "".join(p.text for p in footer.paragraphs).strip()))
    extra_refs = [r.get(qn("w:type")) for r in xpath(sec._sectPr, "./w:headerReference | ./w:footerReference")
                  if r.get(qn("w:type")) != "default"]
    report.add("header_footer_unchanged", h_ok and f_ok and not extra_refs,
               "header and footer match the master; no extra first-page or even-page versions"
               if h_ok and f_ok and not extra_refs else
               f"header ok={h_ok}, footer ok={f_ok}, extra={extra_refs}")

    margins = (sec.top_margin.pt, sec.bottom_margin.pt, sec.left_margin.pt, sec.right_margin.pt,
               sec.page_width.pt, sec.page_height.pt)
    expected = (tokens.margin_top, tokens.margin_bottom, tokens.margin_left, tokens.margin_right,
                tokens.page_width, tokens.page_height)
    allowed_fonts = {r.font for st in tokens.styles.values() for r in st.runs.values()}
    allowed_sizes = {r.size for st in tokens.styles.values() for r in st.runs.values()}
    used = set()
    for p in doc.paragraphs:
        for r in p.runs:
            if r.text.strip():
                used.add((r.font.name, r.font.size.pt if r.font.size else None))
    off = [u for u in used if u[0] not in allowed_fonts or u[1] not in allowed_sizes]
    same_page = all(abs(a - b) < 0.1 for a, b in zip(margins, expected))
    report.add("layout_locked", same_page and not off,
               "page size, margins, fonts and sizes match the master" if same_page and not off
               else f"page match={same_page}; unexpected fonts or sizes: {off}")

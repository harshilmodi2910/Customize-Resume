"""Rendering, clean export, and fitting to two pages."""

import json
import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree

from tailor import ROOT
from tailor.config import load_settings
from tailor.docx_util import xpath
from tailor.importer.docx_import import import_docx
from tailor.llm.base import CachedLLM
from tailor.llm.fake import FakeProvider
from tailor.models import AuditReport
from tailor.pipeline import run
from tailor.render.clean import audit_docx, clean_docx
from tailor.render.docx_render import RenderError, render_docx
from tailor.render.fit import export
from tailor.render.pdf import read_pdf_metadata
from tailor.validate.lexicon import Lexicon
from tests.fixtures.build_docx import FakeRole, build, default_resume
from tests.fixtures.jds import CLEAN_JD


@pytest.fixture(scope="module")
def lexicon():
    return Lexicon.load(ROOT / "config" / "tech_lexicon.txt")


def identity(step, messages):
    return {"bullets": [{"id": b["id"], "text": b["text"]} for b in json.loads(messages[1]["content"])["bullets"]]}


def extractor(step, messages):
    return {"tools": ["Splunk", "Python", "Kubernetes"], "frameworks": ["PCI DSS"]}


def tailored(master, settings):
    llm = CachedLLM(FakeProvider({"extract": extractor, "rewrite": identity}), None)
    t = run.analyze(master, CLEAN_JD, llm, settings)
    run.rewrite(t, master, llm, settings)
    return t


@pytest.fixture
def setup(tmp_path, lexicon):
    master = import_docx(build(tmp_path / "master.docx"), lexicon).master
    settings = load_settings()
    return master, settings, tailored(master, settings)


def paragraphs(path):
    return [p for p in Document(str(path)).paragraphs if p.text.strip()]


def test_render_writes_every_section_in_master_order(tmp_path, setup):
    master, _, t = setup
    out = render_docx(t, master, tmp_path / "out.docx")
    texts = [p.text for p in paragraphs(out)]
    headings = [x for x in texts if x in ("Education", "Skills", "Professional Experience", "Certifications", "Projects")]
    assert headings == ["Education", "Skills", "Professional Experience", "Certifications", "Projects"]
    assert "Security Analyst\tJune 2023 - Present" in texts
    assert "Northwind Labs\tColumbus, Ohio" in texts
    assert any(x.startswith("Security:") for x in texts)


def _ppr(p):
    """Paragraph properties without keep-with-next, which the template adds to headings and header lines."""
    ppr = p._p.find(qn("w:pPr"))
    if ppr is None:
        return b""
    el = etree.fromstring(etree.tostring(ppr))
    for k in el.findall(qn("w:keepNext")):
        el.remove(k)
    return etree.tostring(el, method="c14n")


def test_render_copies_original_paragraphs(tmp_path, setup):
    """Only text changes: every line keeps the paragraph and run formatting of the line it came from."""
    master, _, t = setup
    out = render_docx(t, master, tmp_path / "out.docx")
    src = Document(master.layout.source_docx)
    doc = Document(str(out))
    original = {p.text.split("\t")[0][:20]: p for p in src.paragraphs if p.text.strip()}
    bullet = next(p for p in doc.paragraphs if p.text.startswith("Triaged"))
    assert _ppr(bullet) == _ppr(original["Triaged 150+ weekly "])  # same style, numbering, spacing
    for r in bullet.runs:
        assert r.font.name == "Calibri" and r.font.size.pt == 10
    bold = [r.text for r in bullet.runs if r.bold]
    assert bold and all(x in ("Splunk", "SIEM") for x in bold)
    title = next(p for p in doc.paragraphs if p.text.startswith("Security Analyst"))
    assert title.paragraph_format.keep_with_next
    stops = [(s.alignment, s.position.pt) for s in title.paragraph_format.tab_stops]
    assert stops == [(stops[0][0], pytest.approx(master.layout.text_width, abs=0.1))]
    assert doc.sections[0].left_margin.pt == master.layout.margin_left


def test_render_keeps_header_from_master(tmp_path, setup):
    master, _, t = setup
    out = render_docx(t, master, tmp_path / "out.docx")
    header_text = "\n".join(p.text for p in Document(str(out)).sections[0].header.paragraphs)
    assert "Alex Rivera" in header_text


def test_render_refuses_changed_layout(tmp_path, setup):
    master, _, t = setup
    t2 = t.model_copy(update={"layout": master.layout.model_copy(update={"margin_left": 10})})
    with pytest.raises(RenderError):
        render_docx(t2, master, tmp_path / "out.docx")


def test_clean_export_strips_metadata_and_editing_marks(tmp_path, setup):
    master, _, t = setup
    out = render_docx(t, master, tmp_path / "out.docx")

    # Plant a tracked insertion, a tracked deletion, a comment mark and a watermark.
    doc = Document(str(out))
    para = next(x for x in doc.paragraphs if x.text.startswith("Triaged"))
    p = para._p
    rpr_template = para.runs[0]._r.rPr
    ins, dele = OxmlElement("w:ins"), OxmlElement("w:del")
    for el, tag in ((ins, "w:t"), (dele, "w:delText")):
        el.set(qn("w:id"), "1")
        el.set(qn("w:author"), "Someone")
        r = OxmlElement("w:r")
        r.append(etree.fromstring(etree.tostring(rpr_template)))  # same formatting as the bullet
        t_el = OxmlElement(tag)
        t_el.text = "tracked"
        r.append(t_el)
        el.append(r)
        p.append(el)
    mark = OxmlElement("w:commentRangeStart")
    mark.set(qn("w:id"), "0")
    p.append(mark)
    hp = doc.sections[0].header.paragraphs[0]._p
    r = OxmlElement("w:r")
    pict = OxmlElement("w:pict")
    shape = etree.SubElement(pict, "{urn:schemas-microsoft-com:vml}shape")
    shape.set("id", "PowerPlusWaterMarkObject1")
    r.append(pict)
    hp.append(r)
    doc.save(str(out))

    clean_docx(out, "Alex Rivera Resume")
    report = AuditReport()
    audit_docx(out, master.layout, "Alex Rivera Resume", report)
    checks = {c.check: c for c in report.checks}
    for name in ("docx_core_properties", "docx_company_blank", "docx_no_comments",
                 "docx_no_tracked_changes", "docx_no_watermark", "layout_locked"):
        assert checks[name].passed, (name, checks[name].detail)
    cp = Document(str(out)).core_properties
    assert cp.author == "" and cp.last_modified_by == "" and cp.comments == "" and cp.revision == 1
    body_xml = Document(str(out)).element.xml
    assert "w:del " not in body_xml and "Someone" not in body_xml


@pytest.mark.libreoffice
def test_export_makes_matching_pdf_with_clean_metadata(tmp_path, setup):
    master, settings, t = setup
    res = export(t, master, settings, tmp_path / "run")
    assert res.pdf.exists() and res.pages == 1
    meta = read_pdf_metadata(res.pdf)
    assert meta.get("/Title") == "Alex Rivera Resume"
    assert not meta.get("/Author") and not meta.get("/Producer") and "XMP" not in meta
    assert t.audit_report.passed, [(c.check, c.detail) for c in t.audit_report.checks if not c.passed]


@pytest.mark.libreoffice
def test_long_resume_is_trimmed_to_two_pages_without_touching_layout(tmp_path, lexicon):
    fake = default_resume()
    for n in range(3):
        fake.roles.append(FakeRole(
            f"Analyst {n + 1}", f"Company {n + 1}", "Remote", f"Jan 201{n} - Dec 201{n}",
            [f"Reviewed access logs for team {n} and filed weekly findings for the security lead",
             f"Kept the asset inventory for site {n} current and closed stale accounts every month",
             f"Wrote runbook {n} covering phishing triage steps for new staff on the help desk",
             f"Ran tabletop exercise {n} with the operations team and logged follow-up actions"]))
    path = build(tmp_path / "long.docx", fake, extra_projects=13)
    master = import_docx(path, lexicon).master
    settings = load_settings()
    t = tailored(master, settings)
    layout_before = t.layout.model_copy(deep=True)

    res = export(t, master, settings, tmp_path / "run")

    print(f"renders={res.renders} dropped={len(res.dropped)}")
    assert res.pages <= 2
    assert res.dropped, "the long resume should have needed trimming"
    assert res.renders > 1
    assert t.layout == layout_before == master.layout
    checks = {c.check: c for c in t.audit_report.checks}
    assert checks["layout_locked"].passed and checks["page_count"].passed
    # Floors: every role keeps at least min_bullets_per_role bullets.
    for role in master.roles:
        kept = [b for b in t.bullets if b.parent_id == role.source_id and b.source_id not in t.dropped_ids]
        assert len(kept) >= min(settings.min_bullets_per_role, len(role.bullets))
    # What was dropped scored no higher than anything kept in the same role.
    for role in master.roles:
        items = [b for b in t.bullets if b.parent_id == role.source_id]
        gone = [b.score for b in items if b.source_id in t.dropped_ids]
        kept = [b.score for b in items if b.source_id not in t.dropped_ids]
        if gone and kept:
            assert max(gone) <= min(kept)

"""The docx template: reference copy, round trip of the master, bold runs, fonts."""

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from tailor import ROOT
from tailor.config import load_settings
from tailor.importer.docx_import import import_docx
from tailor.models import Span
from tailor.render.docx_render import _from_spans, render_docx, segments, untailored
from tailor.render.fonts import FontError, check_fonts, docx_fonts
from tailor.render.pdf import docx_to_pdf
from tailor.template.build import ensure_template
from tailor.template.normalize import normalize_docx, text_width_twips
from tailor.validate.lexicon import Lexicon
from tests.fixtures.build_docx import build, default_resume


@pytest.fixture(scope="module")
def lexicon():
    return Lexicon.load(ROOT / "config" / "tech_lexicon.txt")


def _stacked_tab_docx(path):
    """A header line pushed right with default tabs and spaces, the way many resumes do it."""
    doc = Document()
    doc.add_paragraph("Experience")
    p = doc.add_paragraph()
    p.add_run("Network Analyst").bold = True
    for _ in range(6):
        p.add_run().add_tab()
    p.add_run("        ")
    p.add_run().add_tab()
    p.add_run("April 2024 - January 2025").italic = True
    doc.save(str(path))
    return path


def test_normalize_turns_stacked_tabs_into_one_right_tab(tmp_path):
    src = _stacked_tab_docx(tmp_path / "in.docx")
    report = normalize_docx(src, tmp_path / "out.docx")
    doc = Document(str(tmp_path / "out.docx"))
    p = doc.paragraphs[1]
    assert report.tab_lines == [1]
    assert p.text == "Network Analyst\tApril 2024 - January 2025"
    stops = p._p.findall(f"{qn('w:pPr')}/{qn('w:tabs')}/{qn('w:tab')}")
    assert [(s.get(qn("w:val")), int(s.get(qn("w:pos")))) for s in stops] == [("right", text_width_twips(doc))]
    # The runs keep their own formatting.
    assert p.runs[0].bold and p.runs[-1].italic


def test_normalize_fixes_stray_skill_text(tmp_path):
    fake = default_resume()
    fake.stray_prefix = "VirtualBox "
    src = build(tmp_path / "in.docx", fake)
    report = normalize_docx(src, tmp_path / "out.docx")
    texts = [p.text for p in Document(str(tmp_path / "out.docx")).paragraphs]
    assert any(t.startswith("Security:") and t.rstrip().endswith("VirtualBox") for t in texts), texts
    assert any(t.startswith("Development:") for t in texts)
    assert report.text_fixes


def test_untailored_render_reproduces_the_master(tmp_path, lexicon):
    src = build(tmp_path / "master.docx")
    tp = ensure_template(src, tmp_path / "tpl")
    master = import_docx(src, lexicon).master
    out = render_docx(untailored(master), master, tmp_path / "out.docx", template=tp)
    want = [p.text for p in Document(str(tp.reference)).paragraphs if p.text.strip()]
    got = [p.text for p in Document(str(out)).paragraphs if p.text.strip()]
    assert got == want
    # No leftovers from the template: tags or the empty runs docxtpl leaves around them.
    body = Document(str(out)).element.body
    assert "{%" not in "".join(t.text or "" for t in body.iter(qn("w:t")))
    assert all((r.find(qn("w:t")) is None) or r.find(qn("w:t")).text for r in body.iter(qn("w:r")))


def test_template_is_cached_by_docx_content(tmp_path):
    src = build(tmp_path / "master.docx")
    a = ensure_template(src, tmp_path / "tpl")
    b = ensure_template(src, tmp_path / "tpl")
    assert a.folder == b.folder
    fake = default_resume()
    fake.name = "Someone Else"
    build(src, fake)
    assert ensure_template(src, tmp_path / "tpl").folder != a.folder


def test_segments_bold_first_occurrence_only():
    segs = segments("Python and Python scripts", bold=["Python"])
    assert segs == [{"t": "Python", "b": True, "i": False}, {"t": " and Python scripts", "b": False, "i": False}]


def test_spans_follow_edited_text():
    spans = [Span(text="GPA", bold=True, italic=True), Span(text=": 3.67 |December 2026", italic=True)]
    out = _from_spans(spans, "GPA: 3.67 | December 2026", False, True)
    assert out[0] == {"t": "GPA", "b": True, "i": True}
    assert "".join(s["t"] for s in out) == "GPA: 3.67 | December 2026"
    assert all(s["i"] for s in out) and not out[1]["b"]


def test_docx_fonts_lists_text_and_bullet_fonts(tmp_path):
    src = build(tmp_path / "master.docx")
    assert "Calibri" in docx_fonts(src)


@pytest.mark.libreoffice
def test_missing_font_stops_with_its_name(tmp_path):
    soffice = load_settings().soffice()
    if not soffice:
        pytest.skip("LibreOffice not installed")
    doc = Document()
    run = doc.add_paragraph().add_run("Text in a font nobody has")
    rfonts = OxmlElement("w:rFonts")
    for attr in ("w:ascii", "w:hAnsi"):
        rfonts.set(qn(attr), "Nosuchfont Grotesk")
    run._r.get_or_add_rPr().append(rfonts)
    path = tmp_path / "f.docx"
    doc.save(str(path))
    pdf = docx_to_pdf(path, soffice)
    with pytest.raises(FontError) as e:
        check_fonts(path, pdf)
    assert "Nosuchfont Grotesk" in str(e.value) and "Install" in str(e.value)


def test_bold_keyword_never_breaks_an_italic_phrase():
    segs = segments("including Wireshark Packet Filtering.", bold=["Wireshark"],
                    italic=["Wireshark Packet Filtering"])
    assert not any(s["b"] for s in segs)
    assert {"t": "Wireshark Packet Filtering", "b": False, "i": True} in segs


def test_content_audit(tmp_path, lexicon):
    from tailor.models import AuditReport
    from tailor.render.clean import audit_content

    src = build(tmp_path / "master.docx")
    master = import_docx(src, lexicon).master
    t = untailored(master)
    out = render_docx(t, master, tmp_path / "ok.docx", template=ensure_template(src, tmp_path / "tpl"))
    good = AuditReport()
    audit_content(out, good)
    assert good.passed, good.checks

    t.bullets[0].final_text = "Triaged alerts — fast"
    bad_doc = render_docx(t, master, tmp_path / "bad.docx", template=ensure_template(src, tmp_path / "tpl"))
    bad = AuditReport()
    audit_content(bad_doc, bad)
    assert not next(c for c in bad.checks if c.check == "no_em_dashes").passed

"""Importer tests against a synthetic resume docx."""

import pytest

from tailor import ROOT
from tailor.importer.docx_import import carry_ids, import_docx
from tailor.validate.lexicon import Lexicon
from tailor.validate.lint import LintRules
from tests.fixtures.build_docx import FakeResume, build, default_resume


@pytest.fixture(scope="module")
def lexicon():
    return Lexicon.load(ROOT / "config" / "tech_lexicon.txt")


@pytest.fixture(scope="module")
def rules():
    return LintRules.load(ROOT / "config" / "lint.toml")


@pytest.fixture
def imported(tmp_path, lexicon, rules):
    return import_docx(build(tmp_path / "r.docx"), lexicon, rules)


def test_contact_comes_from_header(imported):
    c = imported.master.contact
    assert c.name == "Alex Rivera"
    assert c.email == "alex@example.com"
    assert c.location == "Springfield, Ohio"
    assert "https://github.com/example" in c.links


def test_sections_in_document_order(imported):
    assert imported.master.order.sections == [
        "education", "skills", "experience", "certifications", "projects"
    ]


def test_roles_and_bullets(imported):
    roles = imported.master.roles
    assert [r.title for r in roles] == ["Security Analyst", "IT Support Intern"]
    assert roles[0].company == "Northwind Labs"
    assert roles[0].location == "Columbus, Ohio"
    assert roles[0].dates == "June 2023 - Present"
    assert len(roles[0].bullets) == 3
    assert roles[0].bullets[0].text.startswith("Triaged 150+ weekly")


def test_source_ids_are_unique_and_readable(imported):
    m = imported.master
    ids = [b.source_id for b in m.all_bullets().values()] + [r.source_id for r in m.roles] + \
          [s.source_id for s in m.skills] + [p.source_id for p in m.projects]
    assert len(ids) == len(set(ids))
    assert m.roles[0].source_id == "role.northwind-labs.security-analyst"
    assert m.roles[0].bullets[1].source_id == "role.northwind-labs.security-analyst.b2"


def test_skills_have_categories_aliases_and_evidence(imported):
    m = imported.master
    assert m.order.skill_categories == ["Security", "Development", "Soft Skills"]
    assert m.order.pinned_last == ["Soft Skills"]
    by_name = {s.name: s for s in m.skills}
    py = by_name["Python (Automation, Flask)"]
    assert py.aliases == ["Python", "Automation", "Flask"]
    assert "role.northwind-labs.security-analyst.b2" in py.evidence
    assert by_name["Splunk"].evidence  # mentioned in a bullet
    assert by_name["Technical Documentation"].evidence == []


def test_education_certs_projects(imported):
    m = imported.master
    assert m.education[0].degree == "Bachelor of Science in Information Technology"
    assert m.education[0].right_text == "May 2023"
    assert m.education[0].institution == "Ohio Valley University"
    cert = m.certifications[0]
    assert (cert.name, cert.issuer, cert.date) == ("CompTIA Security+", "CompTIA", "Issued Jan 2024")
    proj = m.projects[0]
    assert proj.name == "Home SOC Lab | Wazuh, Sysmon"
    assert proj.link == "https://github.com/example/soc-lab"
    assert len(proj.bullets) == 2
    inline = m.projects[-1]
    assert inline.inline and inline.name == "Cyber Range Labs"


def test_layout_tokens_are_captured(imported):
    lay = imported.master.layout
    assert lay.margin_left == 36 and lay.page_width == 612
    assert lay.has_header and lay.header_sha
    heading = lay.style("section_heading")
    assert heading.alignment == "center"
    assert heading.run("main").bold and heading.run("main").size == 12.5
    bullet = lay.style("role_bullet")
    assert bullet.run("main").font == "Calibri" and bullet.run("main").size == 10
    assert bullet.space_before == 5 and bullet.first_space_before == 0
    assert bullet.space_after == 3 and bullet.last_space_after == 6
    title = lay.style("role_title")
    assert title.run("main").bold and title.run("meta").italic
    # "Not set" is the most common indent for headings, so none is recorded.
    assert heading.left_indent is None
    link = lay.style("project_header").run("meta")
    assert link.font == "Calibri"


def test_stray_text_and_bad_link_are_reported(tmp_path, lexicon):
    fake = default_resume()
    fake.stray_prefix = "f"
    fake.link_target = "LinkedIn"
    fake.link_label = "LinkedIn"
    result = import_docx(build(tmp_path / "r.docx", fake), lexicon)
    messages = " ".join(n.message for n in result.notes)
    assert 'Stray text "f"' in messages
    assert "not a web address" in messages


def test_moved_fragment_is_reported(tmp_path, lexicon):
    fake = default_resume()
    fake.stray_prefix = "VirtualBox "
    result = import_docx(build(tmp_path / "r.docx", fake), lexicon)
    assert any("VirtualBox" in n.message for n in result.notes)
    security = [s.name for s in result.master.skills if s.category == "Security"]
    assert "VirtualBox" in security


def test_reimport_keeps_ids_when_text_changes_slightly(tmp_path, lexicon, imported):
    fake = default_resume()
    fake.roles[0].bullets[1] = "Wrote Python scripts that pulled firewall logs into one daily report"
    fake.roles[0].bullets.insert(0, "Brand new bullet about phishing reviews")
    new = import_docx(build(tmp_path / "r2.docx", fake), lexicon).master
    merged = carry_ids(new, imported.master)
    texts = {b.text: sid for sid, b in merged.all_bullets().items()}
    old_id = imported.master.roles[0].bullets[1].source_id
    assert texts["Wrote Python scripts that pulled firewall logs into one daily report"] == old_id
    all_ids = list(merged.all_bullets())
    assert len(all_ids) == len(set(all_ids))


# ---------- Formatting, paragraph map and the summary ----------


def _formatted_resume(tmp_path):
    """The default resume with bold terms in a bullet, a bold skill and a pipe separator."""
    from docx import Document

    path = build(tmp_path / "r.docx")
    doc = Document(str(path))
    for p in doc.paragraphs:
        if p.text.startswith("Triaged"):
            for r in list(p.runs):
                r._r.getparent().remove(r._r)
            for text, bold in (("Triaged 150+ weekly SIEM alerts in ", False), ("Splunk", True),
                               (" and escalated confirmed incidents", False)):
                p.add_run(text).bold = bold
        if p.text.startswith("Development:"):
            for r in list(p.runs)[1:]:
                r._r.getparent().remove(r._r)
            for text, bold in ((" Python (Automation, Flask) | ", False), ("Bash", True), (", Git", False)):
                p.add_run(text).bold = bold
    doc.save(str(path))
    return path


def test_formatting_is_recorded(tmp_path, lexicon):
    m = import_docx(_formatted_resume(tmp_path), lexicon).master
    b = next(b for b in m.all_bullets().values() if b.text.startswith("Triaged"))
    assert b.bold == ["Splunk"] and b.italic == []
    skills = {s.name: s for s in m.skills}
    assert skills["Bash"].bold == ["Bash"] and skills["Bash"].sep == " | "
    assert skills["Git"].sep == ", " and skills["Git"].bold == []


def test_every_paragraph_is_placed(tmp_path, lexicon):
    from docx import Document

    path = build(tmp_path / "r.docx")
    result = import_docx(path, lexicon)
    body = [p for p in Document(str(path)).paragraphs if p.text.strip()]
    assert len(result.paragraphs) == len(body)
    kinds = [r.kind for r in result.paragraphs]
    assert kinds.count("role_title") == kinds.count("role_company") == len(result.master.roles)
    bullets = sum(len(r.bullets) for r in result.master.roles)
    assert kinds.count("role_bullet") == bullets
    # Bullets point at the role they belong to, in order.
    refs = [r for r in result.paragraphs if r.kind == "role_bullet"]
    assert [(r.item, r.sub) for r in refs] == [(i, j) for i, role in enumerate(result.master.roles)
                                               for j in range(len(role.bullets))]


def test_summary_lists_counts_ids_and_bullet_starts(imported):
    from tailor.importer.summary import summarize

    text = summarize(imported.master, paragraphs_total=10, paragraphs_mapped=10, notes=imported.notes)
    m = imported.master
    assert f"{len(m.roles)} roles" in text and "all accounted for" in text
    for r in m.roles:
        assert r.source_id in text and r.dates in text
        for b in r.bullets:
            assert b.source_id in text and " ".join(b.text.split()[:4]) in text


def test_refresh_formatting_keeps_text_and_ids(tmp_path, lexicon):
    from tailor.importer.summary import refresh_formatting

    old = import_docx(build(tmp_path / "plain.docx"), lexicon).master
    edited = old.model_copy(deep=True)
    edited.roles[0].bullets[1].text = "Hand-edited bullet text"
    new = import_docx(_formatted_resume(tmp_path), lexicon).master
    out, n = refresh_formatting(edited, new)
    assert n >= 2
    assert out.roles[0].bullets[1].text == "Hand-edited bullet text"
    assert [b.source_id for b in out.all_bullets().values()] == [b.source_id for b in edited.all_bullets().values()]
    assert out.roles[0].bullets[0].bold == ["Splunk"]

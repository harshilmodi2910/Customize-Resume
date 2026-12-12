"""Builds synthetic resume .docx files for tests. No real personal data.

The layout mirrors a common one-column resume: name and contact in the page
header, centered section headings, title and dates on one line, company and
location on the next, then bullets.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

FONT = "Calibri"


@dataclass
class FakeRole:
    title: str
    company: str
    location: str
    dates: str
    bullets: list[str]


@dataclass
class FakeResume:
    name: str = "Alex Rivera"
    contact: str = "Springfield, Ohio | +1 (555) 010-0199 | alex@example.com | "
    link_label: str = "GitHub"
    link_target: str = "https://github.com/example"
    roles: list[FakeRole] = field(default_factory=list)
    skills: list[tuple[str, str]] = field(default_factory=list)
    stray_prefix: str = ""  # stray text before the second skills label


def default_resume() -> FakeResume:
    return FakeResume(
        roles=[
            FakeRole("Security Analyst", "Northwind Labs", "Columbus, Ohio", "June 2023 - Present", [
                "Triaged 150+ weekly SIEM alerts in Splunk and escalated confirmed incidents",
                "Wrote Python scripts that pulled firewall logs into a daily report",
                "Ran monthly Nessus scans across 4 subnets and tracked fixes to closure",
            ]),
            FakeRole("IT Support Intern", "Contoso Print", "Dayton, Ohio", "May 2022 - May 2023", [
                "Set up 40 workstations and patched Windows endpoints each month",
                "Reset accounts and group memberships in Active Directory",
            ]),
        ],
        skills=[
            ("Security", "Splunk, Nessus, Wireshark, SIEM & Log Analysis (Splunk, Wazuh)"),
            ("Development", "Python (Automation, Flask), Bash, Git"),
            ("Soft Skills", "Technical Documentation, Incident Triage"),
        ],
    )


def _run(p, text, *, bold=False, italic=False, size=10.0):
    r = p.add_run(text)
    r.bold, r.italic = bold, italic
    r.font.name = FONT
    r.font.size = Pt(size)
    return r


def _hyperlink(p, text, url, *, bold=False):
    part = p.part
    r_id = part.relate_to(url, RT.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), r_id)
    r = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    fonts = OxmlElement("w:rFonts")
    fonts.set(qn("w:ascii"), FONT)
    fonts.set(qn("w:hAnsi"), FONT)
    rpr.append(fonts)
    if bold:
        rpr.append(OxmlElement("w:b"))
    sz = OxmlElement("w:sz")
    sz.set(qn("w:val"), "20")
    rpr.append(sz)
    r.append(rpr)
    t = OxmlElement("w:t")
    t.text = text
    r.append(t)
    link.append(r)
    p._p.append(link)


def _heading(doc, text):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(3)
    _run(p, text, bold=True, size=12.5)


def _two_sided(doc, left, right, *, left_bold=False, left_italic=False, right_italic=True,
               space_after=2.0, link=None):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(space_after)
    p.paragraph_format.tab_stops.add_tab_stop(Pt(540), WD_TAB_ALIGNMENT.RIGHT)
    _run(p, left, bold=left_bold, italic=left_italic)
    _run(p, "\t", italic=right_italic)
    if link:
        _hyperlink(p, right, link)
    else:
        _run(p, right, italic=right_italic)
    return p


def _bullet(doc, text, *, first=False, last=False):
    p = doc.add_paragraph(style="List Bullet")
    p.paragraph_format.space_before = Pt(0 if first else 5)
    p.paragraph_format.space_after = Pt(6 if last else 3)
    _run(p, text)
    return p


def build(path: Path, resume: FakeResume | None = None, *, extra_projects: int = 0) -> Path:
    resume = resume or default_resume()
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Pt(612), Pt(792)
    for side in ("top_margin", "bottom_margin", "left_margin", "right_margin"):
        setattr(sec, side, Pt(36))

    # Name and contact in the page header.
    header = sec.header
    hp = header.paragraphs[0]
    hp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _run(hp, resume.name, bold=True, size=16)
    cp = header.add_paragraph()
    cp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _run(cp, resume.contact)
    _hyperlink(cp, resume.link_label, resume.link_target)

    _heading(doc, "Education")
    _two_sided(doc, "Bachelor of Science in Information Technology", "May 2023", left_bold=True)
    _two_sided(doc, "Ohio Valley University", "Athens, Ohio", left_italic=True, space_after=6)

    _heading(doc, "Skills")
    for i, (label, items) in enumerate(resume.skills):
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(5)
        if i == 1 and resume.stray_prefix:
            _run(p, resume.stray_prefix)
        _run(p, f"{label}:", bold=True)
        _run(p, f" {items}")

    _heading(doc, "Professional Experience")
    for role in resume.roles:
        _two_sided(doc, role.title, role.dates, left_bold=True)
        _two_sided(doc, role.company, role.location, left_italic=True, space_after=3)
        for k, b in enumerate(role.bullets):
            _bullet(doc, b, first=k == 0, last=k == len(role.bullets) - 1)

    _heading(doc, "Certifications")
    p = doc.add_paragraph(style="List Bullet")
    _run(p, "CompTIA Security+", bold=True)
    _run(p, " | CompTIA - ")
    _run(p, "Issued Jan 2024", italic=True)

    _heading(doc, "Projects")
    projects = [
        ("Home SOC Lab | Wazuh, Sysmon", "https://github.com/example/soc-lab", [
            "Built a VirtualBox lab that sent Sysmon logs from a Windows 11 host to Wazuh",
            "Simulated 6 MITRE ATT&CK techniques and wrote detections for 4 of them",
        ]),
    ]
    for n in range(extra_projects):
        projects.append((f"Tool {n + 1} | Python", f"https://github.com/example/tool{n + 1}", [
            f"Wrote a Python command line tool number {n + 1} that parses SSH logs for failed logins",
            f"Added {n + 3} unit tests and ran them in GitHub Actions on every push",
        ]))
    for name, url, bullets in projects:
        _two_sided(doc, name, "GitHub Link", left_bold=True, right_italic=False, space_after=3, link=url)
        for k, b in enumerate(bullets):
            _bullet(doc, b, first=k == 0, last=k == len(bullets) - 1)
    p = doc.add_paragraph()
    _run(p, "Cyber Range Labs:", bold=True)
    _run(p, " Completed SQL injection and packet filtering exercises.")

    doc.core_properties.author = "Fixture Author"
    doc.core_properties.last_modified_by = "Fixture Editor"
    doc.core_properties.comments = "internal note"
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return path

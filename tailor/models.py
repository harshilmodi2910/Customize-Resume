"""All data shapes used by the app.

master_resume.json is the single source of truth. Every piece of content in it
has a stable source_id, and everything downstream points back to those ids.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


# ---------- Layout (read from the master docx, then locked) ----------


class TextStyle(BaseModel):
    """How one kind of paragraph looks. Sizes are in points."""

    model_config = ConfigDict(frozen=True)

    font: str | None = None
    size: float | None = None
    bold: bool = False
    italic: bool = False
    all_caps: bool = False
    color: str | None = None  # hex like "1F2937", None means automatic
    space_before: float = 0.0
    space_after: float = 0.0
    line_spacing: float | None = None  # multiple, e.g. 1.0
    left_indent: float = 0.0
    first_line_indent: float = 0.0
    alignment: Literal["left", "center", "right", "justify"] = "left"
    style_name: str | None = None  # paragraph style in the source docx
    border_bottom: bool = False  # rule under section headings


class LayoutTokens(BaseModel):
    """Visual rules captured from the master docx. Never edited to make a resume fit."""

    model_config = ConfigDict(frozen=True)

    page_width: float = 612.0  # points (US Letter)
    page_height: float = 792.0
    margin_top: float = 36.0
    margin_bottom: float = 36.0
    margin_left: float = 36.0
    margin_right: float = 36.0
    default_font: str = "Calibri"
    default_size: float = 10.5
    name: TextStyle = TextStyle()
    contact: TextStyle = TextStyle()
    section_heading: TextStyle = TextStyle()
    role_header: TextStyle = TextStyle()
    role_meta: TextStyle = TextStyle()  # dates, location
    bullet: TextStyle = TextStyle()
    body: TextStyle = TextStyle()  # summary, skills lines, plain text
    bullet_glyph: str = "•"
    bullet_num_id: int | None = None  # numbering definition reused from the source docx
    date_tab_stop: float | None = None  # right tab for dates, in points
    has_header: bool = False
    has_footer: bool = False
    source_docx: str | None = None  # style base for rendering


# ---------- Master resume ----------


class Contact(BaseModel):
    name: str
    email: str | None = None
    phone: str | None = None
    location: str | None = None
    links: list[str] = []


class Bullet(BaseModel):
    source_id: str
    text: str


class Role(BaseModel):
    source_id: str
    title: str
    company: str
    location: str | None = None
    start: str | None = None
    end: str | None = None
    bullets: list[Bullet] = []


class Project(BaseModel):
    source_id: str
    name: str
    subtitle: str | None = None  # tech line or link shown next to the name
    date: str | None = None
    bullets: list[Bullet] = []


class Education(BaseModel):
    source_id: str
    institution: str
    degree: str
    location: str | None = None
    date: str | None = None
    details: list[Bullet] = []


class Certification(BaseModel):
    source_id: str
    name: str
    issuer: str | None = None
    date: str | None = None


class Skill(BaseModel):
    source_id: str
    name: str
    category: str = "Skills"
    aliases: list[str] = []
    # source_ids of bullets, roles, projects or certs that prove this skill.
    evidence: list[str] = []


class SectionOrder(BaseModel):
    """Order of sections as they appear in the master docx."""

    sections: list[
        Literal["summary", "skills", "experience", "projects", "education", "certifications"]
    ] = ["summary", "skills", "experience", "projects", "education", "certifications"]
    # Heading text exactly as written in the master, keyed by section.
    headings: dict[str, str] = {}


class MasterResume(BaseModel):
    contact: Contact
    summary: Bullet | None = None
    roles: list[Role] = []
    projects: list[Project] = []
    education: list[Education] = []
    certifications: list[Certification] = []
    skills: list[Skill] = []
    order: SectionOrder = SectionOrder()
    layout: LayoutTokens = LayoutTokens()

    def all_bullets(self) -> dict[str, Bullet]:
        """Every rewritable line keyed by source_id."""
        out: dict[str, Bullet] = {}
        if self.summary:
            out[self.summary.source_id] = self.summary
        for role in self.roles:
            for b in role.bullets:
                out[b.source_id] = b
        for proj in self.projects:
            for b in proj.bullets:
                out[b.source_id] = b
        for edu in self.education:
            for b in edu.details:
                out[b.source_id] = b
        return out

    def all_ids(self) -> set[str]:
        ids = set(self.all_bullets())
        ids |= {r.source_id for r in self.roles}
        ids |= {p.source_id for p in self.projects}
        ids |= {e.source_id for e in self.education}
        ids |= {c.source_id for c in self.certifications}
        ids |= {s.source_id for s in self.skills}
        return ids


# ---------- Job description ----------


Term = str  # short string; lengths are capped in JobRequirements


class JobRequirements(BaseModel):
    """Structured requirements pulled from a JD. Holds no free text from the JD."""

    skills: list[Term] = Field(default_factory=list, max_length=60)
    tools: list[Term] = Field(default_factory=list, max_length=60)
    frameworks: list[Term] = Field(default_factory=list, max_length=30)
    certifications: list[Term] = Field(default_factory=list, max_length=20)
    keywords: list[Term] = Field(default_factory=list, max_length=40)
    seniority: Literal["intern", "junior", "mid", "senior", "lead", "manager", "unknown"] = "unknown"
    industry: str = Field(default="unknown", max_length=40)

    def all_terms(self) -> list[str]:
        seen: dict[str, str] = {}
        for t in self.skills + self.tools + self.frameworks + self.certifications + self.keywords:
            seen.setdefault(t.lower(), t)
        return list(seen.values())


# ---------- Validation and audit ----------


class Severity(str, Enum):
    error = "error"  # blocks the rewrite; triggers retry or fallback
    warning = "warning"  # shown to the user, does not block


class Issue(BaseModel):
    bullet_id: str | None = None
    code: str  # e.g. new_number, new_term, em_dash, buzzword, repeated_verb
    message: str
    severity: Severity = Severity.error


class AuditCheck(BaseModel):
    check: str
    passed: bool
    detail: str = ""


class AuditReport(BaseModel):
    checks: list[AuditCheck] = []

    def add(self, check: str, passed: bool, detail: str = "") -> None:
        self.checks.append(AuditCheck(check=check, passed=passed, detail=detail))

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks)


# ---------- Tailored output ----------


class Decision(str, Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class MissingSkill(BaseModel):
    term: str
    kind: Literal["skill", "tool", "framework", "certification", "keyword"] = "skill"
    suggested_by: Literal["jd", "industry"] = "jd"
    decision: Decision = Decision.pending


class BulletStatus(str, Enum):
    original = "original"  # master text, unchanged
    rewritten = "rewritten"  # model rephrase that passed every check
    edited = "edited"  # edited by hand in Review
    fallback = "fallback"  # rewrite failed checks twice, original kept


class TailoredBullet(BaseModel):
    source_id: str
    parent_id: str  # role, project or education source_id ("summary" for the summary)
    original_text: str
    final_text: str
    status: BulletStatus = BulletStatus.original
    score: float = 0.0
    bold_terms: list[str] = []
    issues: list[Issue] = []


class FitResult(BaseModel):
    score: float = 0.0  # 0 to 100
    matched: list[str] = []
    missing: list[str] = []
    coverage: float = 0.0  # share of JD terms found in the master, 0 to 1


class TailoredResume(BaseModel):
    run_id: str
    created_at: datetime
    company: str = ""
    role_title: str = ""
    industry: str = ""
    jd_hash: str
    master_hash: str
    prompt_version: str
    model: str
    requirements: JobRequirements
    fit: FitResult
    missing_skills_review: list[MissingSkill] = []
    # Selected content in output order; every entry keeps its source_id.
    role_ids: list[str] = []
    project_ids: list[str] = []
    education_ids: list[str] = []
    certification_ids: list[str] = []
    skill_ids: list[str] = []  # master skills, in output order
    approved_skills: list[str] = []  # approved missing items shown in skills
    bullets: list[TailoredBullet] = []
    layout: LayoutTokens
    audit_report: AuditReport = AuditReport()
    page_count: int | None = None
    dropped_ids: list[str] = []  # removed by the fit loop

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


class RunStyle(BaseModel):
    """Character formatting, fully resolved (no inheritance left). Sizes in points."""

    model_config = ConfigDict(frozen=True)

    font: str = "Calibri"
    size: float = 10.0
    bold: bool = False
    italic: bool = False
    all_caps: bool = False
    underline: bool = False
    color: str | None = None  # hex like "1F2937"; None means automatic
    char_style: str | None = None  # e.g. "Hyperlink"


class ParaStyle(BaseModel):
    """Paragraph formatting for one kind of line. Lengths in points."""

    model_config = ConfigDict(frozen=True)

    alignment: Literal["left", "center", "right", "justify"] = "left"
    space_before: float = 0.0
    space_after: float = 0.0
    # Spacing on the first and last line of a group (first bullet of a role, and so on).
    first_space_before: float | None = None
    last_space_after: float | None = None
    line_rule: Literal["multiple", "at_least", "exact"] | None = None
    line_value: float | None = None  # a multiple, or points for at_least and exact
    # Word's "don't add space between paragraphs of the same style".
    contextual_spacing: bool = False
    before_auto: bool = False  # Word "Auto" spacing before
    after_auto: bool = False
    left_indent: float | None = None
    hanging_indent: float | None = None
    style_name: str | None = None  # paragraph style in the source docx
    num_id: int | None = None  # numbering (bullet) definition in the source docx
    # Run formats by role in the line: "main" text, bold "label", right-side "meta".
    runs: dict[str, RunStyle] = {}

    def run(self, key: str) -> RunStyle:
        return self.runs.get(key) or self.runs.get("main") or RunStyle()


# Kinds of line the renderer knows how to write.
LineKind = Literal[
    "section_heading",
    "summary",
    "skill_line",
    "role_title",
    "role_company",
    "role_bullet",
    "project_header",
    "project_bullet",
    "project_inline",
    "edu_degree",
    "edu_school",
    "edu_detail",
    "cert_line",
]


class LayoutTokens(BaseModel):
    """Visual rules captured from the master docx. Never edited to make a resume fit."""

    model_config = ConfigDict(frozen=True)

    page_width: float = 612.0  # points (US Letter)
    page_height: float = 792.0
    margin_top: float = 36.0
    margin_bottom: float = 36.0
    margin_left: float = 36.0
    margin_right: float = 36.0
    styles: dict[str, ParaStyle] = {}
    bullet_glyph: str = "•"
    has_header: bool = False
    has_footer: bool = False
    # sha256 of the header and footer XML in the source docx. Export checks that the
    # output carries the same header and footer and nothing else.
    header_sha: str | None = None
    footer_sha: str | None = None
    source_docx: str | None = None  # style base for rendering

    @property
    def text_width(self) -> float:
        return self.page_width - self.margin_left - self.margin_right

    def style(self, kind: str) -> ParaStyle:
        return self.styles.get(kind) or ParaStyle()


# ---------- Master resume ----------


class Contact(BaseModel):
    name: str
    email: str | None = None
    phone: str | None = None
    location: str | None = None
    links: list[str] = []


class Span(BaseModel):
    """A piece of text with its own bold or italic, used to keep header lines exact."""

    text: str
    bold: bool = False
    italic: bool = False


class Bullet(BaseModel):
    source_id: str
    text: str
    # Substrings that are bold or italic in the master docx. The untailored render
    # uses them so the output matches the original run for run.
    bold: list[str] = []
    italic: list[str] = []


class Role(BaseModel):
    source_id: str
    title: str
    company: str
    location: str | None = None
    dates: str | None = None  # as written, e.g. "April 2024 - January 2025"
    bullets: list[Bullet] = []


class Project(BaseModel):
    source_id: str
    name: str  # the whole left side of the header line, as written
    name_spans: list[Span] = []  # formatting of name; used while its text still matches
    right_text: str | None = None  # e.g. "GitHub Link" or a date
    link: str | None = None  # URL behind right_text
    inline: bool = False  # name and one line of text share a paragraph
    bullets: list[Bullet] = []


class Education(BaseModel):
    source_id: str
    institution: str
    degree: str
    location: str | None = None
    right_text: str | None = None  # e.g. "GPA: 3.67 | December 2026"
    right_spans: list[Span] = []  # formatting of right_text; used while its text still matches
    details: list[Bullet] = []


class Certification(BaseModel):
    source_id: str
    name: str
    issuer: str | None = None
    date: str | None = None  # as written, e.g. "Issued Sep 2026"


class Skill(BaseModel):
    source_id: str
    name: str
    category: str = "Skills"
    aliases: list[str] = []
    # source_ids of bullets, roles, projects or certs that prove this skill.
    evidence: list[str] = []
    bold: list[str] = []  # bold substrings of name, as in the master docx
    sep: str = ", "  # separator written before this item when it follows its master neighbour


SectionKey = Literal["summary", "skills", "experience", "projects", "education", "certifications"]


class SectionOrder(BaseModel):
    """Order of sections as they appear in the master docx."""

    sections: list[SectionKey] = [
        "summary", "education", "skills", "experience", "certifications", "projects"
    ]
    # Heading text exactly as written in the master, keyed by section.
    headings: dict[str, str] = {}
    # Skill categories in master order, e.g. "Cloud Security & Infrastructure".
    skill_categories: list[str] = []
    # Categories shown last regardless of relevance (soft skills, languages).
    pinned_last: list[str] = []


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
    # Skills line an approved item is listed under. Set when approved; editable.
    category: str | None = None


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
    skill_category_order: list[str] = []  # skills lines, in output order
    bullets: list[TailoredBullet] = []
    layout: LayoutTokens
    audit_report: AuditReport = AuditReport()
    page_count: int | None = None
    dropped_ids: list[str] = []  # removed by the fit loop

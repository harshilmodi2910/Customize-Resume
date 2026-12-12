"""Runs the pipeline steps in order and builds the TailoredResume.

analyze()  JD -> requirements, fit, missing-skills list, first ordering
decide()   apply your approve/reject choices from the Fit screen
rewrite()  reorder with approvals, rephrase bullets, validate, bold
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone

from tailor.config import Settings
from tailor.llm.base import CachedLLM
from tailor.models import (
    AuditReport,
    BulletStatus,
    Decision,
    MasterResume,
    MissingSkill,
    TailoredResume,
)
from tailor.pipeline import extract, rewrite as rw
from tailor.pipeline.match import Matcher, fit
from tailor.pipeline.missing import missing_skills
from tailor.pipeline.select import orphan_issues, select


def master_hash(master: MasterResume) -> str:
    return hashlib.sha256(master.model_dump_json().encode("utf-8")).hexdigest()


def _apply_selection(t: TailoredResume, master: MasterResume, matcher: Matcher) -> list[str]:
    sel = select(master, matcher, t.missing_skills_review)
    t.role_ids, t.project_ids = sel.role_ids, sel.project_ids
    t.education_ids, t.certification_ids = sel.education_ids, sel.certification_ids
    t.skill_ids, t.skill_category_order = sel.skill_ids, sel.skill_category_order
    t.bullets = sel.bullets
    return sel.ranked_terms


class JDError(ValueError):
    """The text given as a job description has nothing to tailor to."""


def analyze(master: MasterResume, jd: str, llm: CachedLLM, settings: Settings, *,
            company: str = "", role_title: str = "", industry: str = "") -> TailoredResume:
    req, hidden_chars = extract.extract_requirements(llm, jd)
    if not req.all_terms():
        raise JDError("No skills, tools, certifications or keywords were found in that text, so there is "
                      "nothing to tailor to. Check that you pasted the whole job posting, not just a link "
                      "or the company blurb.")
    matcher = Matcher.from_requirements(req, settings.lexicon())
    fit_result = fit(master, matcher)
    chosen_industry = industry or req.industry
    reviews = missing_skills(master, matcher, fit_result, chosen_industry, settings.frameworks())

    t = TailoredResume(
        run_id=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6],
        created_at=datetime.now(timezone.utc),
        company=company, role_title=role_title, industry=chosen_industry,
        jd_hash=extract.jd_hash(jd), master_hash=master_hash(master),
        prompt_version=f"{extract.PROMPT_VERSION}+{rw.PROMPT_VERSION}",
        model=llm.model, requirements=req, fit=fit_result,
        missing_skills_review=reviews, layout=master.layout,
    )
    _apply_selection(t, master, matcher)
    t.audit_report = AuditReport()
    t.audit_report.add("jd_hidden_text_removed", True,
                       f"{hidden_chars} characters of hidden markup removed" if hidden_chars else "none found")
    t.audit_report.add("jd_isolated", True, "The JD was sent only to the extraction step.")
    return t


def decide(t: TailoredResume, decisions: dict[str, Decision | str], categories: dict[str, str] | None = None) -> None:
    """Record approve/reject choices. Unknown terms are ignored, never added."""
    categories = categories or {}
    for item in t.missing_skills_review:
        if item.term in decisions:
            item.decision = Decision(decisions[item.term])
            if item.decision != Decision.approved:
                item.category = None
        if item.term in categories and item.decision == Decision.approved:
            item.category = categories[item.term]


def approved_items(t: TailoredResume) -> list[MissingSkill]:
    return [i for i in t.missing_skills_review if i.decision == Decision.approved]


def rewrite(t: TailoredResume, master: MasterResume, llm: CachedLLM, settings: Settings,
            *, allow_approved_in_bullets: bool = False) -> rw.RewriteOutcome:
    lexicon, rules = settings.lexicon(), settings.lint_rules()
    matcher = Matcher.from_requirements(t.requirements, lexicon)
    ranked = _apply_selection(t, master, matcher)
    approved = [i.term for i in approved_items(t)]

    outcome = rw.rewrite_bullets(
        t.bullets, llm, matcher, lexicon, rules,
        approved_for_bullets=approved if allow_approved_in_bullets else [],
        bold_terms=ranked,
    )
    t.bullets = outcome.bullets

    a = t.audit_report
    a.checks = [c for c in a.checks if c.check.startswith("jd_")]
    rewritten = sum(b.status == BulletStatus.rewritten for b in t.bullets)
    a.add("rewrite_ids_match", not outcome.id_mismatch,
          "Model returned exactly the ids it was given." if not outcome.id_mismatch
          else "Model returned different ids; unmatched bullets kept their original text.")
    a.add("facts_and_lint", True,
          f"{rewritten} rewritten and passed every check; {len(outcome.retried)} needed a retry; "
          f"{len(outcome.fell_back)} kept their original text.")
    extra = [i.term for i in approved_items(t) if i.kind != "certification"]
    orphans = orphan_issues(master, t.skill_ids, t.missing_skills_review, extra)
    a.add("no_orphan_skills", not orphans, "; ".join(i.message for i in orphans) or
          "Every skill is from the master resume or approved by you.")
    over = [b.source_id for b in t.bullets if len(b.bold_terms) > rules.max_bold_per_bullet]
    a.add("bold_rules", not over, f"At most {rules.max_bold_per_bullet} approved terms bold per bullet.")
    if outcome.errors:
        a.add("llm_errors", False, " | ".join(outcome.errors))
    return outcome

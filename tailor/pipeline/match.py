"""Step 2: score master content against the JD requirements. Plain code, no LLM."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from tailor.models import FitResult, JobRequirements, MasterResume, Skill
from tailor.validate.lexicon import Lexicon, find_spans

# How much each kind of requirement counts toward the fit score.
KIND_WEIGHTS = {"skills": 1.0, "tools": 1.0, "frameworks": 1.0, "certifications": 1.0, "keywords": 0.5}
RECENCY_BOOST = 0.3  # added to the newest role's bullets, shrinking for older roles


def _loose(text: str) -> str:
    return re.sub(r"[\s\-/]+", " ", text.lower()).strip()


@dataclass
class Requirement:
    term: str
    kind: str
    weight: float
    canonical: str | None


@dataclass
class Matcher:
    lexicon: Lexicon
    requirements: list[Requirement] = field(default_factory=list)

    @classmethod
    def from_requirements(cls, req: JobRequirements, lexicon: Lexicon) -> "Matcher":
        m = cls(lexicon)
        seen: set[str] = set()
        for kind, weight in KIND_WEIGHTS.items():
            for term in getattr(req, kind):
                canon = lexicon.canonical(term)
                key = canon or _loose(term)
                if key in seen:
                    continue
                seen.add(key)
                m.requirements.append(Requirement(term, kind, weight, canon))
        return m

    # -- single checks --
    def in_text(self, r: Requirement, text: str, found: dict | None = None) -> bool:
        if r.canonical:
            found = found if found is not None else self.lexicon.find(text)
            if r.canonical in found:
                return True
        return bool(find_spans(text, r.term))

    def skill_names(self, skill: Skill) -> list[str]:
        return [skill.name] + skill.aliases

    def matches_skill(self, r: Requirement, skill: Skill) -> bool:
        for name in self.skill_names(skill):
            if _loose(name) == _loose(r.term):
                return True
            if self.in_text(r, name):
                return True
        return False

    # -- scores --
    def text_hits(self, text: str) -> list[Requirement]:
        found = self.lexicon.find(text)
        return [r for r in self.requirements if self.in_text(r, text, found)]

    def text_score(self, text: str) -> float:
        return sum(r.weight for r in self.text_hits(text))

    def skill_score(self, skill: Skill) -> float:
        return sum(r.weight for r in self.requirements if self.matches_skill(r, skill))


def score_bullets(master: MasterResume, matcher: Matcher) -> dict[str, float]:
    """Relevance score for every bullet, keyed by source_id."""
    scores: dict[str, float] = {}
    n = max(1, len(master.roles))
    for i, role in enumerate(master.roles):  # master lists newest first
        boost = RECENCY_BOOST * (1 - i / n)
        for b in role.bullets:
            scores[b.source_id] = matcher.text_score(b.text) + boost
    for proj in master.projects:
        header = matcher.text_score(proj.name)
        for b in proj.bullets:
            scores[b.source_id] = matcher.text_score(b.text) + 0.5 * header
    for edu in master.education:
        for d in edu.details:
            scores[d.source_id] = matcher.text_score(d.text)
    if master.summary:
        scores[master.summary.source_id] = matcher.text_score(master.summary.text)
    return scores


def score_projects(master: MasterResume, bullet_scores: dict[str, float], matcher: Matcher) -> dict[str, float]:
    out = {}
    for p in master.projects:
        own = matcher.text_score(p.name)
        best = max((bullet_scores.get(b.source_id, 0.0) for b in p.bullets), default=0.0)
        total = sum(bullet_scores.get(b.source_id, 0.0) for b in p.bullets)
        out[p.source_id] = own + best + 0.25 * total
    return out


def score_skills(master: MasterResume, matcher: Matcher) -> dict[str, float]:
    return {s.source_id: matcher.skill_score(s) + 0.05 * len(s.evidence) for s in master.skills}


def master_text_blocks(master: MasterResume) -> list[str]:
    """Every piece of master text a requirement could be found in."""
    blocks = [b.text for b in master.all_bullets().values()]
    blocks += [p.name for p in master.projects]
    blocks += [f"{c.name} {c.issuer or ''}" for c in master.certifications]
    blocks += [f"{e.degree} {e.institution}" for e in master.education]
    blocks += [r.title for r in master.roles]
    blocks += master.order.skill_categories  # your own labels, such as "Security Operations"
    return blocks


def fit(master: MasterResume, matcher: Matcher) -> FitResult:
    """Fit score: weighted share of JD requirements the master resume covers."""
    blocks = master_text_blocks(master)
    matched, missing = [], []
    got = total = 0.0
    for r in matcher.requirements:
        total += r.weight
        hit = any(matcher.matches_skill(r, s) for s in master.skills) or any(
            matcher.in_text(r, b) for b in blocks
        )
        if hit:
            got += r.weight
            matched.append(r.term)
        else:
            missing.append(r.term)
    n = len(matcher.requirements)
    return FitResult(
        score=round(100 * got / total, 1) if total else 0.0,
        matched=matched,
        missing=missing,
        coverage=round(len(matched) / n, 3) if n else 0.0,
    )

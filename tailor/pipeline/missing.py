"""Step 3: list what the JD asks for that the master resume lacks.

Nothing here is ever added to a resume on its own. Every item starts as
"pending" and only items you approve on the Fit screen can appear in output.
"""

from __future__ import annotations

import re

from tailor.models import Decision, FitResult, MasterResume, MissingSkill
from tailor.pipeline.match import Matcher, master_text_blocks
from tailor.validate.lexicon import find_spans

# Words a JD or the user might use for an industry, mapped to frameworks.toml keys.
INDUSTRY_ALIASES = {
    "finance": ["finance", "financial", "fintech", "bank", "banking", "payments", "insurance", "trading"],
    "healthcare": ["health", "healthcare", "hospital", "medical", "pharma", "biotech", "clinical"],
    "government": ["government", "federal", "public sector", "defense", "dod", "agency"],
    "technology": ["technology", "tech", "saas", "software", "cloud", "internet"],
    "retail": ["retail", "ecommerce", "e commerce", "commerce"],
    "energy": ["energy", "utilities", "utility", "oil", "gas", "power"],
    "education": ["education", "university", "school", "edtech"],
}


def industry_key(industry: str | None, frameworks: dict[str, list[str]]) -> str | None:
    if not industry:
        return None
    low = re.sub(r"[^a-z ]", " ", industry.lower())
    if low.strip() in frameworks:
        return low.strip()
    for key, words in INDUSTRY_ALIASES.items():
        if key in frameworks and any(re.search(rf"\b{w}\b", low) for w in words):
            return key
    return None


def _in_master(term: str, master: MasterResume, matcher: Matcher, blocks: list[str]) -> bool:
    canon = matcher.lexicon.canonical(term)
    for s in master.skills:
        for name in [s.name] + s.aliases:
            if name.lower() == term.lower() or find_spans(name, term):
                return True
            if canon and canon in matcher.lexicon.find(name):
                return True
    for b in blocks:
        if find_spans(b, term) or (canon and canon in matcher.lexicon.find(b)):
            return True
    return False


def missing_skills(
    master: MasterResume,
    matcher: Matcher,
    fit_result: FitResult,
    industry: str | None,
    frameworks: dict[str, list[str]],
) -> list[MissingSkill]:
    kind_of = {r.term: r.kind for r in matcher.requirements}
    items: list[MissingSkill] = []
    seen: set[str] = set()
    for term in fit_result.missing:
        kind = kind_of.get(term, "skills")[:-1]  # "tools" -> "tool"
        items.append(MissingSkill(term=term, kind=kind, suggested_by="jd", decision=Decision.pending))
        seen.add(term.lower())

    key = industry_key(industry, frameworks)
    if key:
        blocks = master_text_blocks(master)
        for fw in frameworks.get(key, []):
            if fw.lower() in seen or _in_master(fw, master, matcher, blocks):
                continue
            seen.add(fw.lower())
            items.append(MissingSkill(term=fw, kind="framework", suggested_by="industry",
                                      decision=Decision.pending))
    return items

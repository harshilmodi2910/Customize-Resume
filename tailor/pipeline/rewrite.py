"""Step 5 and 6: constrained rephrasing, checked by the validator.

The model receives bullet ids, the bullet text, and the JD terms that are
already in each bullet. It never sees the JD. It must return the same ids.
Each rewrite is checked in code; failures get one retry with the reasons, and
anything still failing falls back to the original text.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from tailor.llm.base import CachedLLM, LLMError
from tailor.models import BulletStatus, Issue, Severity, TailoredBullet
from tailor.pipeline.match import Matcher
from tailor.validate.bold import check_bold, choose_bold
from tailor.validate.facts import check_facts
from tailor.validate.lexicon import Lexicon
from tailor.validate.lint import LintRules, first_verb, lint_bullet, lint_variety

PROMPT_VERSION = "rewrite-v1"

SYSTEM_TEMPLATE = """You rephrase resume bullets. You never add information.

You get a JSON list of bullets, each with an "id", its "text", and "focus_terms"
(words already in that bullet that matter for the job). Return every bullet with
the same "id" and a rephrased "text".

Hard rules:
- Keep every fact exactly: every number, percentage, date, tool, product, and
  certification in the text must stay, with the same value.
- Add nothing: no new numbers, tools, skills, names, team sizes, or results.
- Do not merge, split, drop, or invent bullets. Return exactly the ids you got.
- Move focus_terms toward the start of the bullet where it reads naturally.
- Start each bullet with a strong past-tense action verb. Do not start two bullets
  with the same verb. Avoid these verbs, already used elsewhere: {used_verbs}.
- Vary sentence shape; do not end several bullets with ", resulting in ...".
- Keep the length within 10 percent of the original.
- No em dashes or en dashes. Use commas or semicolons.
- Never use: {banned}.

Return JSON only: {{"bullets": [{{"id": "...", "text": "..."}}]}}"""

RETRY_NOTE = """Some rewrites broke the rules. Fix only these bullets and return them in the
same JSON format. The problems are listed with each one."""


@dataclass
class RewriteOutcome:
    bullets: list[TailoredBullet]
    llm_calls: int = 0
    retried: list[str] = field(default_factory=list)
    fell_back: list[str] = field(default_factory=list)
    id_mismatch: bool = False
    errors: list[str] = field(default_factory=list)


def _system(rules: LintRules, used_verbs: list[str]) -> str:
    banned = sorted(set(rules.banned_phrases + rules.buzzwords))
    return SYSTEM_TEMPLATE.format(used_verbs=", ".join(used_verbs) or "none", banned=", ".join(banned))


def _ask(llm: CachedLLM, system: str, payload: dict) -> dict[str, str]:
    raw = llm.ask_json("rewrite", PROMPT_VERSION, [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ])
    items = raw.get("bullets") if isinstance(raw, dict) else raw
    out: dict[str, str] = {}
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict) and isinstance(it.get("id"), str) and isinstance(it.get("text"), str):
                out[it["id"]] = " ".join(it["text"].split())
    return out


def validate_rewrite(original: str, rewrite: str, approved: list[str], lexicon: Lexicon,
                     rules: LintRules, bullet_id: str) -> list[Issue]:
    return check_facts(original, rewrite, approved, lexicon, bullet_id) + lint_bullet(rewrite, rules, bullet_id)


def rewrite_bullets(
    bullets: list[TailoredBullet],
    llm: CachedLLM,
    matcher: Matcher,
    lexicon: Lexicon,
    rules: LintRules,
    *,
    approved_for_bullets: list[str],
    bold_terms: list[str],
    rewrite_ids: set[str] | None = None,
) -> RewriteOutcome:
    """Rewrite the bullets whose ids are in rewrite_ids (default: role and project bullets)."""
    calls_before = llm.calls
    work = [b.model_copy(deep=True) for b in bullets]
    targets = [b for b in work if (rewrite_ids is None and b.parent_id != "summary"
                                   and not b.parent_id.startswith("edu."))
               or (rewrite_ids is not None and b.source_id in rewrite_ids)]
    outcome = RewriteOutcome(bullets=work)
    if not targets:
        return outcome
    by_id = {b.source_id: b for b in targets}

    payload = {"bullets": [
        {"id": b.source_id, "text": b.original_text,
         "focus_terms": [r.term for r in matcher.text_hits(b.original_text)]}
        for b in targets
    ]}
    others = [first_verb(b.original_text) for b in work if b.source_id not in by_id]
    system = _system(rules, sorted({v for v in others if v}))

    try:
        candidates = _ask(llm, system, payload)
    except LLMError as e:
        outcome.errors.append(str(e))
        candidates = {}

    if set(candidates) != set(by_id):
        outcome.id_mismatch = True

    def check_all(cands: dict[str, str]) -> dict[str, list[Issue]]:
        problems: dict[str, list[Issue]] = {}
        for sid, b in by_id.items():
            text = cands.get(sid)
            if text is None:
                problems[sid] = [Issue(bullet_id=sid, code="missing_id",
                                       message="The model did not return this bullet.")]
                continue
            errs = [i for i in validate_rewrite(b.original_text, text, approved_for_bullets,
                                                lexicon, rules, sid) if i.severity == Severity.error]
            if errs:
                problems[sid] = errs
        # Verb variety across the whole resume, using the text each bullet would have.
        groups: dict[str, list[tuple[str, str]]] = {}
        for b in work:
            text = cands.get(b.source_id, b.original_text) if b.source_id not in problems else b.original_text
            groups.setdefault(b.parent_id, []).append((b.source_id, text))
        for issue in lint_variety(groups, rules):
            if issue.bullet_id in by_id and issue.bullet_id not in problems and issue.severity == Severity.error:
                problems.setdefault(issue.bullet_id, []).append(issue)
        return problems

    problems = check_all(candidates)

    if problems and candidates:
        outcome.retried = sorted(problems)
        retry_payload = {"bullets": [
            {"id": sid, "text": by_id[sid].original_text,
             "focus_terms": [r.term for r in matcher.text_hits(by_id[sid].original_text)],
             "problems_with_your_last_version": [i.message for i in problems[sid]],
             "your_last_version": candidates.get(sid)}
            for sid in outcome.retried
        ]}
        try:
            fixed = _ask(llm, system + "\n\n" + RETRY_NOTE, retry_payload)
        except LLMError as e:
            outcome.errors.append(str(e))
            fixed = {}
        merged = {**candidates, **{k: v for k, v in fixed.items() if k in problems}}
        problems = check_all(merged)
        candidates = merged

    for sid, b in by_id.items():
        if sid in problems or sid not in candidates:
            b.final_text = b.original_text
            b.status = BulletStatus.fallback
            b.issues = [i.model_copy(update={"severity": Severity.warning}) for i in problems.get(sid, [])]
            outcome.fell_back.append(sid)
        elif candidates[sid] == b.original_text:
            b.status = BulletStatus.original
        else:
            b.final_text = candidates[sid]
            b.status = BulletStatus.rewritten

    apply_bold(work, bold_terms, lexicon, rules)
    outcome.llm_calls = llm.calls - calls_before
    return outcome


def apply_bold(bullets: list[TailoredBullet], ranked_terms: list[str], lexicon: Lexicon, rules: LintRules) -> None:
    for b in bullets:
        if b.parent_id == "summary":
            b.bold_terms = []
            continue
        b.bold_terms = choose_bold(b.final_text, ranked_terms, rules.max_bold_per_bullet, lexicon)
        # Belt and braces: the chooser only picks allowed terms, but check anyway.
        bad = check_bold(b.final_text, b.bold_terms, ranked_terms, rules.max_bold_per_bullet, lexicon, b.source_id)
        if bad:
            b.bold_terms = []
            b.issues.extend(i.model_copy(update={"severity": Severity.warning}) for i in bad)


def recheck_edit(b: TailoredBullet, new_text: str, approved: list[str], lexicon: Lexicon,
                 rules: LintRules) -> TailoredBullet:
    """A hand edit from the Review screen. It is kept, with any issues shown as warnings."""
    out = b.model_copy(deep=True)
    out.final_text = " ".join(new_text.split())
    out.status = BulletStatus.edited if out.final_text != b.original_text else BulletStatus.original
    issues = validate_rewrite(b.original_text, out.final_text, approved, lexicon, rules, b.source_id)
    out.issues = [i.model_copy(update={"severity": Severity.warning}) for i in issues]
    return out

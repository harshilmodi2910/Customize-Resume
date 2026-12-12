"""Which words in a bullet are bold.

Only approved or master skill names may be bold, and at most a few per bullet.
"""

from __future__ import annotations

from tailor.models import Issue
from tailor.validate.lexicon import Lexicon, find_spans


def _names_for(term: str, lexicon: Lexicon) -> list[str]:
    canon = lexicon.canonical(term)
    return lexicon.terms[canon] if canon else [term]


def choose_bold(text: str, ranked_terms: list[str], max_n: int, lexicon: Lexicon) -> list[str]:
    """Pick up to max_n terms to bold, most relevant first.

    Returns the text exactly as it appears in the bullet so the renderer can
    find it again.
    """
    chosen: list[str] = []
    taken: list[tuple[int, int]] = []
    for term in ranked_terms:
        if len(chosen) >= max_n:
            break
        for name in _names_for(term, lexicon):
            spans = [s for s in find_spans(text, name)
                     if not any(a < s[1] and s[0] < b for a, b in taken)]
            if spans:
                start, end = spans[0]
                chosen.append(text[start:end])
                taken.append((start, end))
                break
    return chosen


def check_bold(
    text: str,
    bold_terms: list[str],
    allowed: list[str],
    max_n: int,
    lexicon: Lexicon,
    bullet_id: str | None = None,
) -> list[Issue]:
    issues: list[Issue] = []
    allowed_names = {n.lower() for a in allowed for n in _names_for(a, lexicon)}
    for term in bold_terms:
        if term.lower() not in allowed_names:
            issues.append(Issue(bullet_id=bullet_id, code="bold_not_allowed",
                                message=f'"{term}" is bold but is not an approved skill.'))
        elif not find_spans(text, term):
            issues.append(Issue(bullet_id=bullet_id, code="bold_missing",
                                message=f'"{term}" is marked bold but is not in the text.'))
    if len(bold_terms) > max_n:
        issues.append(Issue(bullet_id=bullet_id, code="bold_too_many",
                            message=f"{len(bold_terms)} bold terms; the limit is {max_n}."))
    return issues

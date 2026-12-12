"""Fact check for rewritten bullets.

A rewrite may rephrase a bullet but may not add facts. Any number, percentage,
date, tool, certification, skill or product name in the rewrite must already be
in the source bullet or in the list of items the user approved.
"""

from __future__ import annotations

import re

from tailor.models import Issue
from tailor.validate.lexicon import Lexicon

_NUMBER_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
    "seven": "7", "eight": "8", "nine": "9", "ten": "10", "eleven": "11",
    "twelve": "12", "thirteen": "13", "fourteen": "14", "fifteen": "15",
    "sixteen": "16", "seventeen": "17", "eighteen": "18", "nineteen": "19",
    "twenty": "20", "thirty": "30", "forty": "40", "fifty": "50", "sixty": "60",
    "seventy": "70", "eighty": "80", "ninety": "90", "hundred": "100",
    "dozen": "12", "single": "1",
}
# Words that state a multiple. "Doubled throughput" is a metric too.
_MULTIPLIER_WORDS = {
    "double": "2x", "doubled": "2x", "doubling": "2x", "twice": "2x",
    "triple": "3x", "tripled": "3x", "tripling": "3x", "quadrupled": "4x",
    "half": "0.5x", "halved": "0.5x", "halving": "0.5x",
}
_SCALE_WORDS = {"thousand": "k", "million": "m", "billion": "b", "percent": "%"}

_NUM_RE = re.compile(
    r"(?<![\w.])([$€£])?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?"
    r"(?:\s?(%|percent\b|k\b|m\b|b\b|x\b|thousand\b|million\b|billion\b|\+))?",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"[A-Za-z]+")
_MONTHS = (
    "January|February|March|April|May|June|July|August|September|October|November|December|"
    "Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec"
)
# Month names only count when capitalized, so the verb "may" is not a date.
_MONTH_RE = re.compile(rf"\b({_MONTHS})\b\.?")
_QUARTER_RE = re.compile(r"\b([QH][1-4])\b")
_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9+#&.]*")


def _norm_number(currency: str | None, whole: str, frac: str | None, suffix: str | None) -> str:
    value = whole.replace(",", "") + (frac or "")
    s = (suffix or "").lower()
    s = _SCALE_WORDS.get(s, s)
    return f"{currency or ''}{value}{s}"


def extract_numbers(text: str) -> set[str]:
    nums = {_norm_number(*m.groups()) for m in _NUM_RE.finditer(text)}
    for w in _WORD_RE.findall(text):
        low = w.lower()
        if low in _NUMBER_WORDS:
            nums.add(_NUMBER_WORDS[low])
        elif low in _MULTIPLIER_WORDS:
            nums.add(_MULTIPLIER_WORDS[low])
    # A trailing "x" with digits (3x) and a multiplier word mean the same thing.
    return nums


def _is_year(n: str) -> bool:
    return n.isdigit() and len(n) == 4 and n[:2] in ("19", "20")


def extract_dates(text: str) -> set[str]:
    dates = {m.group(1)[:3].lower() for m in _MONTH_RE.finditer(text)}
    dates |= {m.group(1).upper() for m in _QUARTER_RE.finditer(text)}
    return dates


def _approved_words(approved: list[str]) -> set[str]:
    words: set[str] = set()
    for a in approved:
        words |= {w.lower() for w in _TOKEN_RE.findall(a)}
    return words


def _covered(span: tuple[int, int], spans: list[tuple[int, int]]) -> bool:
    return any(s <= span[0] and span[1] <= e for s, e in spans)


def check_facts(
    source: str,
    rewrite: str,
    approved: list[str],
    lexicon: Lexicon,
    bullet_id: str | None = None,
) -> list[Issue]:
    """Return one issue per fact the rewrite adds. Empty list means it passes."""
    issues: list[Issue] = []
    lex = lexicon.extended(approved)

    # Numbers and dates.
    src_nums = extract_numbers(source)
    approved_nums: set[str] = set()
    for a in approved:
        approved_nums |= extract_numbers(a)
    for n in sorted(extract_numbers(rewrite) - src_nums - approved_nums):
        code = "new_date" if _is_year(n) else "new_number"
        issues.append(Issue(bullet_id=bullet_id, code=code,
                            message=f'Adds "{n}", which is not in the source bullet.'))
    for d in sorted(extract_dates(rewrite) - extract_dates(source)):
        issues.append(Issue(bullet_id=bullet_id, code="new_date",
                            message=f'Adds the date "{d}", which is not in the source bullet.'))

    # Known tools, skills and certifications.
    allowed = set(lex.find(source))
    for a in approved:
        allowed.add(lex.canonical(a) or a)
    rewrite_terms = lex.find(rewrite)
    for term in sorted(set(rewrite_terms) - allowed):
        issues.append(Issue(bullet_id=bullet_id, code="new_term",
                            message=f'Adds "{term}", which is not in the source bullet '
                                    f"or your approved list."))

    # Capitalized names the lexicon does not know, such as a product name.
    known_spans = [s for spans in rewrite_terms.values() for s in spans]
    src_words = {w.lower() for w in _TOKEN_RE.findall(source)}
    ok_words = src_words | _approved_words(approved)
    flagged: set[str] = set()
    for i, m in enumerate(_TOKEN_RE.finditer(rewrite)):
        if i == 0:
            continue  # the first word is capitalized anyway
        offset = m.start()
        for part_m in re.finditer(r"[^-/]+", m.group(0).rstrip(".")):
            part = part_m.group(0)
            span = (offset + part_m.start(), offset + part_m.end())
            if part[0].isdigit() or _MONTH_RE.fullmatch(part) or _QUARTER_RE.fullmatch(part):
                continue  # numbers and dates are checked above
            looks_like_name = part[0].isupper() or any(c.isupper() for c in part[1:])
            if not looks_like_name or part.lower() in ok_words:
                continue
            if _covered(span, known_spans):
                continue  # already reported as a known term
            if part.lower() not in flagged:
                flagged.add(part.lower())
                issues.append(Issue(bullet_id=bullet_id, code="new_term",
                                    message=f'Adds the name "{part}", which is not in the '
                                            f"source bullet or your approved list."))
    return issues

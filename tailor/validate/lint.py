"""Writing lint for bullets. The rules live in config/lint.toml so they can be edited."""

from __future__ import annotations

import re
import tomllib
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from tailor.models import Issue, Severity

# Clause endings that make bullets read as if stamped from one template.
_TAIL_TEMPLATES = {
    "resulting in": re.compile(r",\s*resulting in\b", re.I),
    "leading to": re.compile(r",\s*leading to\b", re.I),
    "which": re.compile(r",\s*which\b", re.I),
    "comma-ing": re.compile(r",\s*(improving|reducing|increasing|enabling|cutting|saving)\b", re.I),
}
_ARTICLES = {"the", "a", "an"}


@dataclass
class LintRules:
    banned_chars: list[str] = field(default_factory=list)
    banned_phrases: list[str] = field(default_factory=list)
    buzzwords: list[str] = field(default_factory=list)
    max_same_verb_per_role: int = 1
    max_same_verb_total: int = 2
    max_same_opening_share: float = 0.5
    max_bold_per_bullet: int = 2

    @classmethod
    def load(cls, path: Path) -> "LintRules":
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        variety = data.get("variety", {})
        return cls(
            banned_chars=data.get("banned_chars", []),
            banned_phrases=data.get("banned_phrases", []),
            buzzwords=data.get("buzzwords", []),
            max_same_verb_per_role=variety.get("max_same_verb_per_role", 1),
            max_same_verb_total=variety.get("max_same_verb_total", 2),
            max_same_opening_share=variety.get("max_same_opening_share", 0.5),
            max_bold_per_bullet=data.get("bold", {}).get("max_per_bullet", 2),
        )


def _phrase_re(phrase: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![\w-]){re.escape(phrase)}(?![\w-])", re.IGNORECASE)


def lint_bullet(text: str, rules: LintRules, bullet_id: str | None = None) -> list[Issue]:
    issues: list[Issue] = []
    for ch in rules.banned_chars:
        if ch in text:
            name = unicodedata.name(ch, repr(ch)).lower()
            issues.append(Issue(bullet_id=bullet_id, code="banned_char",
                                message=f"Contains a banned character ({name})."))
    for phrase in rules.banned_phrases:
        if _phrase_re(phrase).search(text):
            issues.append(Issue(bullet_id=bullet_id, code="banned_phrase",
                                message=f'Uses "{phrase}".'))
    for word in rules.buzzwords:
        if _phrase_re(word).search(text):
            issues.append(Issue(bullet_id=bullet_id, code="buzzword",
                                message=f'Uses the buzzword "{word}".'))
    return issues


def first_verb(text: str) -> str:
    m = re.match(r"\W*([A-Za-z][A-Za-z'-]*)", text)
    return m.group(1).lower() if m else ""


def _opening_shape(text: str) -> tuple[str, str] | None:
    """A rough sentence shape: article or not after the verb, plus the clause template.

    Returns None for bullets with no recognizable template, since plain
    "verb + object" bullets are normal and should not be flagged.
    """
    tail = next((name for name, rx in _TAIL_TEMPLATES.items() if rx.search(text)), None)
    if tail is None:
        return None
    words = text.split()
    second = words[1].lower() if len(words) > 1 else ""
    return ("article" if second in _ARTICLES else "other", tail)


def lint_variety(
    groups: dict[str, list[tuple[str, str]]], rules: LintRules
) -> list[Issue]:
    """Check verb variety and sentence patterns.

    groups maps a role or project id to its (bullet_id, text) pairs in output order.
    The first use of a verb is fine; later repeats are flagged so a retry only
    needs to touch those bullets.
    """
    issues: list[Issue] = []
    total: Counter[str] = Counter()
    for parent_id, bullets in groups.items():
        in_role: Counter[str] = Counter()
        for bullet_id, text in bullets:
            verb = first_verb(text)
            if not verb:
                continue
            in_role[verb] += 1
            total[verb] += 1
            if in_role[verb] > rules.max_same_verb_per_role:
                issues.append(Issue(bullet_id=bullet_id, code="repeated_verb",
                                    message=f'Starts with "{verb}" like another bullet in this section.'))
            elif total[verb] > rules.max_same_verb_total:
                issues.append(Issue(bullet_id=bullet_id, code="overused_verb",
                                    message=f'"{verb}" already starts {rules.max_same_verb_total} bullets.'))

        if len(bullets) >= 3:
            shapes = Counter(s for _, t in bullets if (s := _opening_shape(t)))
            if shapes:
                shape, count = shapes.most_common(1)[0]
                if count / len(bullets) > rules.max_same_opening_share:
                    issues.append(Issue(
                        bullet_id=None, code="same_pattern", severity=Severity.warning,
                        message=f'{count} of {len(bullets)} bullets in {parent_id} follow the '
                                f'same "..., {shape[1]} ..." pattern.'))
    return issues

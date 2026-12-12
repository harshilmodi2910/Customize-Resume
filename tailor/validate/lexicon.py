"""Known tools, skills and certifications, with aliases.

The lexicon lets the validator spot a named technology in a sentence and treat
aliases (K8s and Kubernetes) as the same thing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

# Words that are also ordinary English. They only count when the case matches,
# so "go live" is not the Go language and "rest of" is not REST.
_ENGLISH_LOOKALIKES = {
    "go", "r", "express", "spring", "swift", "rust", "ruby", "excel", "lambda",
    "oracle", "rest", "git", "ad", "scrum", "agile", "kanban", "elk", "dbt",
}

# Characters that may sit next to a term without ending it, such as the "+" in C++.
_WORD_CHARS = r"A-Za-z0-9+#"


def _case_sensitive(term: str) -> bool:
    return len(term) <= 3 or term.lower() in _ENGLISH_LOOKALIKES


@lru_cache(maxsize=4096)
def term_regex(term: str) -> re.Pattern[str]:
    """Regex that finds a term as a whole word (or whole symbol run)."""
    body = re.escape(term).replace(r"\ ", r"[\s-]?")
    flags = 0 if _case_sensitive(term) else re.IGNORECASE
    return re.compile(rf"(?<![{_WORD_CHARS}]){body}(?![{_WORD_CHARS}])", flags)


def find_spans(text: str, term: str) -> list[tuple[int, int]]:
    return [m.span() for m in term_regex(term).finditer(text)]


@dataclass
class Lexicon:
    # canonical name -> list of names that mean it (canonical included)
    terms: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> "Lexicon":
        lex = cls()
        for raw in Path(path).read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            name, _, rest = line.partition("=")
            aliases = [a.strip() for a in rest.split("|") if a.strip()]
            lex.add(name.strip(), aliases)
        return lex

    def add(self, name: str, aliases: list[str] | tuple[str, ...] = ()) -> None:
        names = self.terms.setdefault(name, [name])
        for a in aliases:
            if a not in names:
                names.append(a)

    def extended(self, extra: list[str]) -> "Lexicon":
        """Copy with extra terms (master skills, approved items) added."""
        lex = Lexicon({k: list(v) for k, v in self.terms.items()})
        for t in extra:
            if self.canonical(t) is None:
                lex.add(t)
        return lex

    def canonical(self, term: str) -> str | None:
        low = term.strip().lower()
        for name, names in self.terms.items():
            if any(n.lower() == low for n in names):
                return name
        return None

    def find(self, text: str) -> dict[str, list[tuple[int, int]]]:
        """Canonical terms present in text, with the spans where they occur."""
        found: dict[str, list[tuple[int, int]]] = {}
        for name, names in self.terms.items():
            spans: list[tuple[int, int]] = []
            for n in names:
                spans.extend(find_spans(text, n))
            if spans:
                found[name] = sorted(spans)
        return found

"""Turns a resume .docx into a draft master_resume.json plus locked layout tokens.

The result is a draft: the importer reports anything odd it found (stray
characters, broken links, lint warnings) so you can fix it before use.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from pathlib import Path

from docx import Document
from docx.text.paragraph import Paragraph

from tailor.docx_util import Piece, is_list_paragraph, piece_at, pieces, split_left_right
from tailor.importer.layout import Sample, SampleBook, build_layout
from tailor.models import (
    Bullet,
    Certification,
    Contact,
    Education,
    MasterResume,
    Project,
    Role,
    SectionOrder,
    Skill,
    Span,
)
from tailor.validate.lexicon import Lexicon, find_spans
from tailor.validate.lint import LintRules, lint_bullet

SECTION_NAMES = {
    "summary": ["summary", "professional summary", "profile", "objective", "about"],
    "education": ["education", "academic background"],
    "skills": ["skills", "technical skills", "core competencies", "skills & tools"],
    "experience": [
        "experience", "professional experience", "work experience", "employment",
        "employment history", "relevant experience",
    ],
    "certifications": ["certifications", "certificates", "licenses & certifications"],
    "projects": ["projects", "academic projects", "selected projects", "personal projects"],
}
_HEADING_LOOKUP = {name: key for key, names in SECTION_NAMES.items() for name in names}
PINNED_LAST_HINTS = ("soft skill", "language", "interest")


@dataclass
class ImportNote:
    where: str
    message: str


@dataclass
class ParaRef:
    """Where one body paragraph of the docx went in the master.

    index: position in doc.paragraphs. kind: the line kind (role_title,
    role_bullet, heading, ...). item: index of the role, project, education
    entry, cert or skills line within its list. sub: index of a bullet within
    its parent, else 0. section: the section key the paragraph sits in.
    """

    index: int
    kind: str
    section: str | None
    item: int = 0
    sub: int = 0


@dataclass
class ImportResult:
    master: MasterResume
    notes: list[ImportNote] = field(default_factory=list)
    paragraphs: list[ParaRef] = field(default_factory=list)


def slug(text: str, max_len: int = 32) -> str:
    """Lowercase id fragment, cut at a word boundary so ids stay readable."""
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if len(s) > max_len:
        cut = s[: max_len + 1].rfind("-")
        s = s[: cut if cut > 0 else max_len]
    return s.strip("-") or "x"


class _Ids:
    def __init__(self):
        self.used: set[str] = set()

    def make(self, base: str) -> str:
        sid, n = base, 2
        while sid in self.used:
            sid, n = f"{base}-{n}", n + 1
        self.used.add(sid)
        return sid


def _section_of(p: Paragraph) -> str | None:
    text = re.sub(r"\s+", " ", p.text).strip().rstrip(":").lower()
    return _HEADING_LOOKUP.get(text)


def _roles_for(p: Paragraph, left: str, right: str | None) -> dict[str, Piece]:
    ps = [pc for pc in pieces(p) if pc.text.strip()]
    roles: dict[str, Piece] = {}
    if not ps:
        return roles
    text = p.text
    lpos = text.find(left) if left else -1
    if lpos >= 0 and (pc := piece_at(pieces(p), lpos)):
        roles["main"] = pc
    else:
        roles["main"] = ps[0]
    if right:
        rpos = text.rfind(right[:8])
        if rpos >= 0 and (pc := piece_at(pieces(p), rpos)):
            roles["meta"] = pc
    return roles


def _spans(p: Paragraph, start: int, end: int) -> list[Span]:
    """Formatted spans covering text[start:end], merged when formatting repeats."""
    out: list[Span] = []
    for pc in pieces(p):
        a, b = max(start, pc.start), min(end, pc.start + len(pc.text))
        if a >= b:
            continue
        chunk = pc.text[a - pc.start : b - pc.start]
        bold, italic = bool(pc.run.bold), bool(pc.run.italic)
        if out and out[-1].bold == bold and out[-1].italic == italic:
            out[-1].text += chunk
        else:
            out.append(Span(text=chunk, bold=bold, italic=italic))
    # Collapse runs of whitespace the way split_left_right does.
    for s in out:
        s.text = re.sub(r"\s+", " ", s.text)
    if out:
        out[0].text = out[0].text.lstrip()
        out[-1].text = out[-1].text.rstrip()
    return [s for s in out if s.text]


def _split_items(text: str) -> list[tuple[str, int, int, str]]:
    """Split a skills line on commas and pipes that are not inside parentheses.

    Returns (item, start and end offset of the item in text, separator written before it).
    """
    out: list[tuple[str, int, int, str]] = []
    depth, start, sep = 0, 0, ", "

    def flush(end: int, next_sep: str) -> None:
        nonlocal sep
        chunk = text[start:end]
        if chunk.strip():
            lead = len(chunk) - len(chunk.lstrip())
            tail = len(chunk) - len(chunk.rstrip())
            out.append((re.sub(r"\s+", " ", chunk).strip(), start + lead, end - tail, sep))
        sep = next_sep

    for k, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif ch in ",|" and depth == 0:
            flush(k, ", " if ch == "," else " | ")
            start = k + 1
    flush(len(text), ", ")
    return out


def _marked(p: Paragraph, start: int, end: int) -> tuple[list[str], list[str]]:
    """Bold and italic substrings of p.text[start:end], whitespace collapsed."""
    text = p.text
    bold = [False] * len(text)
    ital = [False] * len(text)
    for pc in pieces(p):
        for k in range(pc.start, min(pc.start + len(pc.text), len(text))):
            bold[k], ital[k] = bool(pc.run.bold), bool(pc.run.italic)

    def runs(flags: list[bool]) -> list[str]:
        out, k = [], start
        while k < end:
            if not flags[k]:
                k += 1
                continue
            j = k
            while j < end and flags[j]:
                j += 1
            seg = re.sub(r"\s+", " ", text[k:j]).strip()
            if seg and seg not in out:
                out.append(seg)
            k = j
        return out

    return runs(bold), runs(ital)


def _bullet(p: Paragraph, sid: str, start: int = 0) -> Bullet:
    raw = p.text
    bold, italic = _marked(p, start, len(raw))
    return Bullet(source_id=sid, text=re.sub(r"\s+", " ", raw[start:]).strip(), bold=bold, italic=italic)


def _skill_aliases(item: str) -> list[str]:
    """'AWS (EC2, S3)' gives ['AWS', 'EC2', 'S3']. Bare items give []."""
    m = re.match(r"^(.*?)\s*\((.*)\)\s*$", item)
    if not m:
        return []
    head, inner = m.group(1).strip(), m.group(2)
    parts = [head] + [x.strip() for x in re.split(r",|/", inner)]
    return [re.sub(r"\s*-\s*academic$", "", x, flags=re.I) for x in parts if x]


def _label_split(p: Paragraph) -> tuple[str, str, str, Piece | None, Piece | None, int]:
    """Find a bold 'Label:' in a line.

    Returns (text before the label, label without colon, text after, label piece,
    first piece after the label, offset of the text after the colon).
    """
    ps = pieces(p)
    text = p.text
    for i, pc in enumerate(ps):
        if pc.run.bold and ":" in pc.text:
            # The label may span several bold runs before this one.
            j = i
            while j > 0 and ps[j - 1].run.bold and ps[j - 1].text.strip():
                j -= 1
            colon = pc.start + pc.text.index(":")
            label_start = ps[j].start
            before = text[:label_start]
            label = text[label_start:colon].strip()
            after = text[colon + 1 :].strip()
            rest_piece = next((q for q in ps[i + 1 :] if q.text.strip()), None)
            return before, label, after, ps[j], rest_piece, colon + 1
    return "", "", text.strip(), None, None, 0


def import_docx(path: str | Path, lexicon: Lexicon, lint_rules: LintRules | None = None) -> ImportResult:
    path = Path(path)
    doc = Document(str(path))
    notes: list[ImportNote] = []
    ids = _Ids()
    book = SampleBook()

    # ----- Contact, from the header if the name lives there, else the first lines -----
    contact, body_start = _read_contact(doc, notes)

    order = SectionOrder(sections=[], headings={})
    roles: list[Role] = []
    projects: list[Project] = []
    education: list[Education] = []
    certs: list[Certification] = []
    # (label, [(item, bold substrings, separator before it)])
    skill_lines: list[tuple[str, list[tuple[str, list[str], str]]]] = []
    refs: list[ParaRef] = []
    summary: Bullet | None = None

    section: str | None = None
    group: list[Sample] = []  # consecutive bullets, to mark first and last

    def close_group():
        if group:
            group[0].first_in_group = True
            group[-1].last_in_group = True
            group.clear()

    paragraphs = doc.paragraphs[body_start:]
    for idx, p in enumerate(paragraphs):
        raw = p.text
        if not raw.strip():
            continue
        where = f"paragraph {body_start + idx + 1}"
        pindex = body_start + idx

        def ref(kind: str, item: int = 0, sub: int = 0) -> None:
            refs.append(ParaRef(pindex, kind, section, item, sub))

        key = _section_of(p)
        if key:
            close_group()
            section = key
            ref("heading")
            order.sections.append(key)
            order.headings[key] = re.sub(r"\s+", " ", raw).strip()
            book.add("section_heading", Sample(p, {"main": pieces(p)[0] if pieces(p) else None}))
            continue
        if section is None:
            notes.append(ImportNote(where, f'Text before the first section was skipped: "{raw.strip()[:60]}"'))
            continue

        listed = is_list_paragraph(p)

        if section == "summary":
            text = re.sub(r"\s+", " ", raw).strip()
            if summary is None:
                summary = _bullet(p, ids.make("summary"))
            else:
                extra = _bullet(p, "x")
                summary.text += " " + extra.text
                summary.bold += extra.bold
                summary.italic += extra.italic
            ref("summary")
            book.add("summary", Sample(p, _roles_for(p, text, None)))

        elif section == "skills":
            close_group()
            before, label, after, label_pc, rest_pc, after_at = _label_split(p)
            before = before.strip()
            if before:
                if len(before) <= 2:
                    notes.append(ImportNote(where, f'Stray text "{before}" before "{label}:" was dropped.'))
                elif skill_lines:
                    # Moved items are written plain, like the rest of the line above.
                    skill_lines[-1][1].extend((it, [], sep) for it, _, _, sep in _split_items(before))
                    notes.append(ImportNote(where, f'"{before}" sat at the start of the "{label}" line; '
                                                   f"it was moved to the end of the line above. Check for "
                                                   f"a stray paragraph break in your docx."))
            if not label:
                label = "Skills"
                notes.append(ImportNote(where, "Skills line has no bold label; filed under \"Skills\"."))
            raw_after = raw[after_at:]
            items = []
            for it, a, b, sep in _split_items(raw_after):
                bold, _ = _marked(p, after_at + a, after_at + b)
                items.append((it, bold, sep))
            skill_lines.append((label, items))
            ref("skill_line", len(skill_lines) - 1)
            roles_map = {}
            if label_pc:
                roles_map["label"] = label_pc
            if rest_pc:
                roles_map["main"] = rest_pc
            book.add("skill_line", Sample(p, roles_map))

        elif section == "experience":
            if listed:
                if not roles:
                    notes.append(ImportNote(where, "Bullet before any role was skipped."))
                    continue
                role = roles[-1]
                b = _bullet(p, ids.make(f"{role.source_id}.b{len(role.bullets) + 1}"))
                text = b.text
                ref("role_bullet", len(roles) - 1, len(role.bullets))
                role.bullets.append(b)
                s = Sample(p, _roles_for(p, text, None))
                group.append(s)
                book.add("role_bullet", s)
            else:
                close_group()
                left, right = split_left_right(raw)
                if roles and not roles[-1].company:
                    roles[-1].company = left
                    roles[-1].location = right
                    ref("role_company", len(roles) - 1)
                    book.add("role_company", Sample(p, _roles_for(p, left, right)))
                else:
                    roles.append(Role(source_id="", title=left, company="", dates=right))
                    ref("role_title", len(roles) - 1)
                    book.add("role_title", Sample(p, _roles_for(p, left, right)))

        elif section == "education":
            if listed:
                if education:
                    e = education[-1]
                    b = _bullet(p, ids.make(f"{e.source_id or 'edu'}.d{len(e.details) + 1}"))
                    ref("edu_detail", len(education) - 1, len(e.details))
                    e.details.append(b)
                    book.add("edu_detail", Sample(p, _roles_for(p, b.text, None)))
                continue
            left, right = split_left_right(raw)
            if education and not education[-1].institution:
                education[-1].institution = left
                education[-1].location = right
                ref("edu_school", len(education) - 1)
                book.add("edu_school", Sample(p, _roles_for(p, left, right)))
            else:
                spans: list[Span] = []
                if right:
                    gap = re.search(r"\t+|\s{3,}", raw)
                    if gap:
                        spans = _spans(p, gap.end(), len(raw))
                education.append(Education(source_id="", institution="", degree=left, right_text=right,
                                           right_spans=spans))
                ref("edu_degree", len(education) - 1)
                book.add("edu_degree", Sample(p, _roles_for(p, left, right)))

        elif section == "certifications":
            close_group()
            text = re.sub(r"\s+", " ", raw).strip()
            ps = [pc for pc in pieces(p) if pc.text.strip()]
            bold_text = ""
            for pc in ps:
                if not pc.run.bold:
                    break
                bold_text += pc.text
            name = bold_text.strip() or text.split("|")[0].strip()
            rest = text[len(name):].strip().lstrip("|").strip() if text.startswith(name) else ""
            issuer, date = rest, None
            m = re.match(r"^(.*?)\s+-\s+(.*)$", rest)
            if m:
                issuer, date = m.group(1).strip(), m.group(2).strip()
            certs.append(Certification(source_id=ids.make(f"cert.{slug(name)}"), name=name,
                                       issuer=issuer or None, date=date))
            ref("cert_line", len(certs) - 1)
            roles_map: dict[str, Piece] = {}
            if ps:
                roles_map["label"] = ps[0]
                plain = next((pc for pc in ps if not pc.run.bold and not pc.run.italic and pc.text.strip()), None)
                ital = next((pc for pc in ps if pc.run.italic and pc.text.strip()), None)
                if plain:
                    roles_map["main"] = plain
                if ital:
                    roles_map["meta"] = ital
            book.add("cert_line", Sample(p, roles_map))

        elif section == "projects":
            if listed:
                if not projects:
                    notes.append(ImportNote(where, "Bullet before any project was skipped."))
                    continue
                proj = projects[-1]
                b = _bullet(p, ids.make(f"{proj.source_id}.b{len(proj.bullets) + 1}"))
                text = b.text
                ref("project_bullet", len(projects) - 1, len(proj.bullets))
                proj.bullets.append(b)
                s = Sample(p, _roles_for(p, text, None))
                group.append(s)
                book.add("project_bullet", s)
                continue
            close_group()
            before, label, after, label_pc, rest_pc, after_at = _label_split(p)
            if label and after and not before.strip() and not split_left_right(raw)[1]:
                # "Name: one line of description" in a single paragraph.
                pid = ids.make(f"proj.{slug(label)}")
                projects.append(Project(source_id=pid, name=label, inline=True,
                                        bullets=[_bullet(p, ids.make(f"{pid}.b1"), after_at)]))
                ref("project_inline", len(projects) - 1)
                roles_map = {"label": label_pc} if label_pc else {}
                if rest_pc:
                    roles_map["main"] = rest_pc
                book.add("project_inline", Sample(p, roles_map))
                continue
            left, right = split_left_right(raw)
            ps = pieces(p)
            link = next((pc.link for pc in ps if pc.link), None)
            lstart = raw.find(left)
            pid = ids.make(f"proj.{slug(re.split(r' [|-] ', left)[0])}")
            projects.append(Project(
                source_id=pid, name=left, right_text=right, link=link,
                name_spans=_spans(p, lstart, lstart + len(left)) if lstart >= 0 else [],
            ))
            ref("project_header", len(projects) - 1)
            book.add("project_header", Sample(p, _roles_for(p, left, right)))

    close_group()

    # ----- Stable ids for roles and education, now that names are known -----
    for role in roles:
        role.source_id = ids.make(f"role.{slug(role.company, 16)}.{slug(role.title, 24)}")
        for k, b in enumerate(role.bullets, 1):
            ids.used.discard(b.source_id)
            b.source_id = ids.make(f"{role.source_id}.b{k}")
        if not role.company:
            notes.append(ImportNote(role.title, "Role has no company line."))
    for e in education:
        e.source_id = ids.make(f"edu.{slug(e.institution or e.degree)}")
        for k, d in enumerate(e.details, 1):
            ids.used.discard(d.source_id)
            d.source_id = ids.make(f"{e.source_id}.d{k}")

    # ----- Skills, with evidence from bullets and certifications -----
    skills: list[Skill] = []
    evidence_text: dict[str, str] = {}
    for role in roles:
        for b in role.bullets:
            evidence_text[b.source_id] = b.text
    for proj in projects:
        evidence_text[proj.source_id] = proj.name
        for b in proj.bullets:
            evidence_text[b.source_id] = b.text
    for c in certs:
        evidence_text[c.source_id] = c.name
    for category, items in skill_lines:
        for item, item_bold, sep in items:
            aliases = _skill_aliases(item)
            names = [item] + aliases
            canon = {lexicon.canonical(n) for n in names} - {None}
            evidence = []
            for sid, text in evidence_text.items():
                hit = any(find_spans(text, n) for n in names)
                if not hit:
                    hit = any(c in lexicon.find(text) for c in canon)
                if hit:
                    evidence.append(sid)
            skills.append(Skill(source_id=ids.make(f"skill.{slug(item)}"), name=item,
                                category=category, aliases=aliases, evidence=evidence,
                                bold=item_bold, sep=sep))
    order.skill_categories = [c for c, _ in skill_lines]
    order.pinned_last = [c for c in order.skill_categories if any(h in c.lower() for h in PINNED_LAST_HINTS)]

    layout = build_layout(doc, book, str(path))
    master = MasterResume(
        contact=contact, summary=summary, roles=roles, projects=projects,
        education=education, certifications=certs, skills=skills, order=order, layout=layout,
    )

    # ----- Lint the master text; warnings only, nothing is changed -----
    if lint_rules:
        for sid, b in master.all_bullets().items():
            for issue in lint_bullet(b.text, lint_rules, sid):
                notes.append(ImportNote(sid, f"Lint: {issue.message} (warning only; master text is never edited)"))
    return ImportResult(master=master, notes=notes, paragraphs=refs)


_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PHONE_RE = re.compile(r"\+?\d[\d\s().-]{7,}\d")


def _read_contact(doc, notes: list[ImportNote]) -> tuple[Contact, int]:
    """Name and contact line, from the page header or the first body lines."""
    sec = doc.sections[0]
    header_paras = [] if sec.header.is_linked_to_previous else [p for p in sec.header.paragraphs if p.text.strip()]
    body_start = 0
    if header_paras:
        lines = header_paras
    else:
        lines = []
        for i, p in enumerate(doc.paragraphs):
            if _section_of(p):
                body_start = i
                break
            if p.text.strip():
                lines.append(p)
    if not lines:
        notes.append(ImportNote("contact", "No name or contact line found."))
        return Contact(name=""), body_start

    name = re.sub(r"\s+", " ", lines[0].text).strip()
    contact = Contact(name=name)
    rest = " | ".join(re.sub(r"\s+", " ", p.text).strip() for p in lines[1:])
    for part in [x.strip() for x in rest.split("|") if x.strip()]:
        if _EMAIL_RE.fullmatch(part):
            contact.email = part
        elif _PHONE_RE.fullmatch(part):
            contact.phone = part
        elif "." in part or part.lower() in ("linkedin", "github", "portfolio", "website"):
            contact.links.append(part)
        elif contact.location is None:
            contact.location = part
        else:
            contact.links.append(part)
    seen: set[str] = set()
    for p in lines[1:]:
        for pc in pieces(p):
            if not pc.link or pc.link in seen or pc.link.startswith("mailto:"):
                continue
            seen.add(pc.link)
            if re.match(r"^https?://", pc.link):
                # Show the real address in the master, not just the link label.
                label = pc.text.strip()
                if label in contact.links and label != pc.link:
                    contact.links[contact.links.index(label)] = pc.link
                elif pc.link not in contact.links:
                    contact.links.append(pc.link)
            else:
                notes.append(ImportNote("header", f'The "{pc.text.strip() or pc.link}" link in the header '
                                                  f'points to "{pc.link}", which is not a web address. '
                                                  f"Fix it in your docx; the header is copied as is."))
    return contact, body_start


# ---------- Re-import: keep ids stable ----------


def carry_ids(new: MasterResume, old: MasterResume) -> MasterResume:
    """Give re-imported items the source_ids they had before, matched by text.

    Ids must never change once tailored runs point at them. An item keeps its old
    id when its text is the same or close (ratio 0.75 or more).
    """

    def best(text: str, candidates: dict[str, str], taken: set[str]) -> str | None:
        top, top_score = None, 0.75
        for sid, old_text in candidates.items():
            if sid in taken:
                continue
            score = difflib.SequenceMatcher(None, text.lower(), old_text.lower()).ratio()
            if score > top_score:
                top, top_score = sid, score
        return top

    taken: set[str] = set()
    old_bullets = {sid: b.text for sid, b in old.all_bullets().items()}
    data = new.model_copy(deep=True)
    for role in data.roles:
        prev = best(f"{role.title} {role.company}", {r.source_id: f"{r.title} {r.company}" for r in old.roles}, taken)
        if prev:
            role.source_id = prev
            taken.add(prev)
    for proj in data.projects:
        prev = best(proj.name, {p.source_id: p.name for p in old.projects}, taken)
        if prev:
            proj.source_id = prev
            taken.add(prev)
    for sid, b in list(data.all_bullets().items()):
        prev = best(b.text, old_bullets, taken)
        if prev:
            b.source_id = prev
            taken.add(prev)
    for sk in data.skills:
        prev = best(sk.name, {s.source_id: s.name for s in old.skills}, taken)
        if prev:
            sk.source_id = prev
            taken.add(prev)
    for c in data.certifications:
        prev = best(c.name, {x.source_id: x.name for x in old.certifications}, taken)
        if prev:
            c.source_id = prev
            taken.add(prev)
    return data

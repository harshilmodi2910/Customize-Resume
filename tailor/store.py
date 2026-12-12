"""Files on disk: the master resume and saved runs. Everything lives under data/.

data/master/master_resume.json         the master (single source of truth)
data/master/master_resume.draft.json   the latest import, waiting for review
data/runs/<company>/<run_id>/          one tailored run:
    tailored.json   the TailoredResume
    master.json     the master as it was when the run started
    jd.txt          the job description you pasted
    *.docx, *.pdf   exports
"""

from __future__ import annotations

import re
from pathlib import Path

from tailor.importer.docx_import import slug
from tailor.models import MasterResume, TailoredResume

RUN_ID_RE = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")


class StoreError(RuntimeError):
    pass


class Store:
    def __init__(self, master_json: Path, runs_dir: Path):
        self.master_json = Path(master_json)
        self.draft_json = self.master_json.with_name("master_resume.draft.json")
        self.runs_dir = Path(runs_dir)

    # ----- master -----
    def has_master(self) -> bool:
        return self.master_json.exists()

    def has_draft(self) -> bool:
        return self.draft_json.exists()

    def load_master(self) -> MasterResume:
        if not self.master_json.exists():
            raise StoreError("No master resume yet. Import your .docx and save the draft first.")
        return MasterResume.model_validate_json(self.master_json.read_text(encoding="utf-8"))

    def load_draft(self) -> MasterResume:
        if not self.draft_json.exists():
            raise StoreError("No draft. Import your .docx first.")
        return MasterResume.model_validate_json(self.draft_json.read_text(encoding="utf-8"))

    def save_draft(self, master: MasterResume) -> None:
        self.draft_json.parent.mkdir(parents=True, exist_ok=True)
        self.draft_json.write_text(master.model_dump_json(indent=2), encoding="utf-8")

    def save_master(self, master: MasterResume, *, from_import: bool = False) -> list[str]:
        """Save the master. Layout tokens stay locked unless this save comes from an import.

        Returns warnings to show the user.
        """
        if self.master_json.exists() and not from_import:
            master = master.model_copy(update={"layout": self.load_master().layout})
        problems = validate_master(master)
        if problems:
            raise StoreError("; ".join(problems))
        self.master_json.parent.mkdir(parents=True, exist_ok=True)
        self.master_json.write_text(master.model_dump_json(indent=2), encoding="utf-8")
        return master_warnings(master)

    # ----- runs -----
    def run_dir(self, t: TailoredResume) -> Path:
        return self.runs_dir / slug(t.company or "no-company", 40) / t.run_id

    def find_run(self, run_id: str) -> Path:
        if not RUN_ID_RE.match(run_id):
            raise StoreError("Bad run id.")
        hits = list(self.runs_dir.glob(f"*/{run_id}"))
        if not hits:
            raise StoreError(f"Run {run_id} not found.")
        return hits[0]

    def save_run(self, t: TailoredResume, master: MasterResume | None = None, jd: str | None = None) -> Path:
        d = self.run_dir(t)
        d.mkdir(parents=True, exist_ok=True)
        (d / "tailored.json").write_text(t.model_dump_json(indent=2), encoding="utf-8")
        if master is not None:
            (d / "master.json").write_text(master.model_dump_json(indent=2), encoding="utf-8")
        if jd is not None:
            (d / "jd.txt").write_text(jd, encoding="utf-8")
        return d

    def load_run(self, run_id: str) -> tuple[TailoredResume, MasterResume, Path]:
        d = self.find_run(run_id)
        t = TailoredResume.model_validate_json((d / "tailored.json").read_text(encoding="utf-8"))
        m = MasterResume.model_validate_json((d / "master.json").read_text(encoding="utf-8"))
        return t, m, d

    def delete_run(self, run_id: str) -> None:
        import shutil

        shutil.rmtree(self.find_run(run_id))

    def list_runs(self) -> list[dict]:
        out = []
        for path in self.runs_dir.glob("*/*/tailored.json"):
            try:
                t = TailoredResume.model_validate_json(path.read_text(encoding="utf-8"))
            except ValueError:
                continue
            files = {p.suffix.lstrip(".") for p in path.parent.iterdir() if p.suffix in (".docx", ".pdf")}
            out.append({
                "run_id": t.run_id, "company": t.company, "role_title": t.role_title,
                "created_at": t.created_at.isoformat(), "fit": t.fit.score,
                "pages": t.page_count, "exported": sorted(files),
            })
        out.sort(key=lambda r: r["created_at"], reverse=True)
        return out


def validate_master(m: MasterResume) -> list[str]:
    problems = []
    # Walk the lists directly; all_bullets() is a dict and would hide duplicates.
    bullet_ids = [b.source_id for r in m.roles for b in r.bullets] \
        + [b.source_id for p in m.projects for b in p.bullets] \
        + [d.source_id for e in m.education for d in e.details] \
        + ([m.summary.source_id] if m.summary else [])
    ids = bullet_ids + [r.source_id for r in m.roles] + [p.source_id for p in m.projects] \
        + [e.source_id for e in m.education] + [c.source_id for c in m.certifications] + [s.source_id for s in m.skills]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        problems.append(f"Duplicate source_ids: {', '.join(dupes)}")
    if any(not i for i in ids):
        problems.append("Every item needs a source_id.")
    if not m.contact.name.strip():
        problems.append("Name is empty.")
    empty = [sid for sid, b in m.all_bullets().items() if not b.text.strip()]
    if empty:
        problems.append(f"Empty bullets: {', '.join(empty)}")
    known = m.all_ids()
    for s in m.skills:
        bad = [e for e in s.evidence if e not in known]
        if bad:
            problems.append(f'Skill "{s.name}" points at unknown ids: {", ".join(bad)}')
    return problems


def master_warnings(m: MasterResume) -> list[str]:
    no_evidence = [s.name for s in m.skills if not s.evidence]
    warnings = []
    if no_evidence:
        warnings.append(f"{len(no_evidence)} skills have no bullet that shows them in use. "
                        f"They can still be listed, but they will not boost relevance.")
    return warnings


def new_source_id(m: MasterResume, base: str) -> str:
    """A fresh id that does not collide with any existing one."""
    known, n = m.all_ids(), 1
    while f"{base}{n}" in known:
        n += 1
    return f"{base}{n}"

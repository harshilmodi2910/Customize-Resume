"""Steps 7 to 8: render, convert, count pages, trim to fit, clean, and audit.

If the PDF is over the page limit, the lowest-relevance content is dropped and
the document is rendered again. Layout tokens are never touched.

Drop order, lowest score first, within these floors:
- every role keeps at least min_bullets_per_role bullets
- the newest role is never shortened below its floor and no role is removed
- a project loses bullets down to one, and then the whole project can go
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from tailor.config import Settings
from tailor.models import MasterResume, TailoredResume
from tailor.render.clean import audit_content, audit_docx, clean_docx
from tailor.render.docx_render import RenderError, render_docx
from tailor.render.fonts import check_fonts, docx_fonts
from tailor.render.pdf import PdfError, clean_pdf_metadata, docx_to_pdf_many, page_count
from tailor.template.build import TemplateError, ensure_template


def export_basename(master: MasterResume, t: TailoredResume) -> str:
    """Download name like Harshil_Modi_Resume_CompanyName (no extension)."""
    import re

    name = re.sub(r"[^A-Za-z0-9]+", "_", master.contact.name).strip("_") or "Resume"
    company = re.sub(r"[^A-Za-z0-9]+", "_", t.company).strip("_")
    return f"{name}_Resume" + (f"_{company}" if company else "")


@dataclass
class ExportResult:
    docx: Path
    pdf: Path | None
    pages: int | None
    dropped: list[str] = field(default_factory=list)
    renders: int = 0


def _drop_candidates(t: TailoredResume, master: MasterResume, settings: Settings) -> list[tuple[float, list[str]]]:
    """Things that may be dropped next, as (score, ids). Lowest score goes first."""
    dropped = set(t.dropped_ids)
    live = [b for b in t.bullets if b.source_id not in dropped]
    by_parent: dict[str, list] = {}
    for b in live:
        by_parent.setdefault(b.parent_id, []).append(b)

    out: list[tuple[float, list[str]]] = []
    floor = settings.min_bullets_per_role
    for role in master.roles:
        items = by_parent.get(role.source_id, [])
        if len(items) > floor:
            worst = min(items, key=lambda b: b.score)
            out.append((worst.score, [worst.source_id]))
    for pid in t.project_ids:
        if pid in dropped:
            continue
        items = by_parent.get(pid, [])
        if len(items) > 1:
            worst = min(items, key=lambda b: b.score)
            out.append((worst.score, [worst.source_id]))
        else:
            score = max((b.score for b in items), default=0.0)
            # Removing a whole project costs more than one bullet, so it ranks a bit higher.
            out.append((score + 0.25, [pid] + [b.source_id for b in items]))
    for eid in t.education_ids:
        for b in by_parent.get(eid, []):
            out.append((b.score, [b.source_id]))
    out.sort(key=lambda x: x[0])
    return out


def drop_sequence(t: TailoredResume, master: MasterResume, settings: Settings) -> list[list[str]]:
    """The full order in which content would be dropped, worked out without rendering."""
    saved = list(t.dropped_ids)
    seq: list[list[str]] = []
    try:
        while True:
            cands = _drop_candidates(t, master, settings)
            if not cands:
                break
            ids = cands[0][1]
            seq.append(ids)
            t.dropped_ids = t.dropped_ids + ids
    finally:
        t.dropped_ids = saved
    return seq


def export(t: TailoredResume, master: MasterResume, settings: Settings, out_dir: Path,
           *, basename: str = "resume", make_pdf: bool = True) -> ExportResult:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    docx_path = out_dir / f"{basename}.docx"
    title = settings.export_title.format(name=master.contact.name).strip()
    soffice = settings.soffice() if make_pdf else None
    report = t.audit_report
    report.checks = [c for c in report.checks if not c.check.startswith(
        ("docx_", "pdf_", "page_", "layout_", "header_", "fonts_", "no_empty", "no_em", "headings_"))]
    base = list(t.dropped_ids)  # anything dropped by hand stays dropped
    res = ExportResult(docx=docx_path, pdf=None, pages=None)
    sequence = drop_sequence(t, master, settings)
    src = master.layout.source_docx or str(settings.master_docx)
    try:
        template = ensure_template(Path(src))
    except TemplateError as e:
        raise RenderError(str(e)) from e
    fonts_checked = False
    probes: dict[int, tuple[int | None, Path, Path | None]] = {}

    def probe(ks: list[int]) -> None:
        """Render each k (first k drops applied) and convert them in one LibreOffice start."""
        todo = [k for k in dict.fromkeys(ks) if k not in probes]
        paths = []
        for k in todo:
            t.dropped_ids = base + [i for group in sequence[:k] for i in group]
            path = out_dir / f".probe-{k}-{basename}.docx"
            render_docx(t, master, path, template=template)
            clean_docx(path, title)  # clean before converting, so the PDF matches the download
            res.renders += 1
            paths.append(path)
        if not soffice:
            probes.update({k: (None, p, None) for k, p in zip(todo, paths)})
            return
        try:
            pdfs = docx_to_pdf_many(paths, soffice)
        except PdfError as e:
            report.add("pdf_created", False, str(e))
            probes.update({k: (None, p, None) for k, p in zip(todo, paths)})
            return
        nonlocal fonts_checked
        if not fonts_checked:
            check_fonts(paths[0], pdfs[0])  # raises FontError naming the font to install
            fonts_checked = True
        for k, p, f in zip(todo, paths, pdfs):
            probes[k] = (page_count(f), p, f)

    def fits(k: int) -> bool:
        pages = probes[k][0]
        return pages is None or pages <= settings.max_pages

    # Find the fewest drops that fit. Usually 0 does. Otherwise try 1, 2, 4, ... in one
    # batch, then narrow the gap with a few evenly spaced points per batch.
    probe([0])
    best, n = 0, len(sequence)
    if not fits(0) and n:
        ladder = sorted({min(2 ** i, n) for i in range(n.bit_length() + 1)})
        probe(ladder)
        hi = next((k for k in ladder if fits(k)), n)
        lo = max([0] + [k for k in ladder if k < hi])
        while hi - lo > 1:
            step = max(1, (hi - lo) // 4)
            points = list(range(lo + step, hi, step))[:3]
            probe(points)
            lo = max([lo] + [k for k in points if not fits(k)])
            hi = min([hi] + [k for k in points if fits(k)])
        best = hi

    t.dropped_ids = base + [i for group in sequence[:best] for i in group]
    res.dropped = list(t.dropped_ids)
    pages, path, pdf = probes[best]
    path.replace(docx_path)
    final_pdf = docx_path.with_suffix(".pdf")
    if pdf is not None:
        pdf.replace(final_pdf)
    for k, (_, p, f) in probes.items():
        if k != best:
            p.unlink(missing_ok=True)
            if f is not None:
                f.unlink(missing_ok=True)
    audit_docx(docx_path, t.layout, title, report, template=template.template)
    audit_content(docx_path, report)

    if soffice and pdf is not None:
        res.pdf, res.pages = final_pdf, pages
        meta = clean_pdf_metadata(final_pdf, title)
        pdf = final_pdf
        leaks = {k: v for k, v in meta.items() if k not in ("/Title",) and v}
        report.add("pdf_metadata", not leaks and meta.get("/Title") == title,
                   f'title is "{title}"; author, creator and producer are blank'
                   if not leaks else f"still set: {leaks}")
        report.add("fonts_embedded", True,
                   f"PDF embeds the resume's own fonts: {', '.join(sorted(docx_fonts(docx_path)))}")
        report.add("page_count", res.pages <= settings.max_pages,
                   f"{res.pages} page(s); {len(t.dropped_ids)} item(s) dropped to fit"
                   if res.pages <= settings.max_pages else
                   f"{res.pages} pages even after trimming everything allowed")
    elif not soffice:
        report.add("pdf_created", False, "No PDF was made: LibreOffice was not found."
                   if make_pdf else "No PDF was requested.")
    t.page_count = res.pages
    return res

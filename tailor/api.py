"""FastAPI app: JSON API under /api and the web UI at /.

Runs locally only (the CLI binds to 127.0.0.1). The LLM is created per request
through app.state.llm_factory, so tests can swap in a fake.
"""

from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path
from typing import Callable, Literal

from fastapi import Body, FastAPI, File, HTTPException, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.types import Scope
from pydantic import BaseModel, Field

from tailor import ROOT
from tailor.config import Settings, load_settings
from tailor.importer.docx_import import carry_ids, import_docx
from tailor.llm.base import CachedLLM, LLMError
from tailor.models import BulletStatus, Decision, MasterResume
from tailor.pipeline import run as pipeline
from tailor.pipeline.run import JDError
from tailor.pipeline.match import Matcher
from tailor.pipeline.rewrite import apply_bold, recheck_edit
from tailor.pipeline.select import select
from tailor.render.docx_render import RenderError
from tailor.render.fit import export, export_basename
from tailor.render.fonts import FontError
from tailor.render.pdf import PdfError, page_image
from tailor.template.build import TemplateError
from tailor.store import Store, StoreError

log = logging.getLogger("tailor")


class NoCacheStaticFiles(StaticFiles):
    """Static files the browser must revalidate on every load.

    Without this the browser caches the UI's CSS and JS modules heuristically and
    keeps showing an old UI after an update. The ETag still makes repeat loads cheap.
    """

    async def get_response(self, path: str, scope: Scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


class NewRun(BaseModel):
    jd: str = Field(min_length=40, max_length=60_000)
    company: str = Field(default="", max_length=120)
    role_title: str = Field(default="", max_length=120)
    industry: str = Field(default="", max_length=40)


class Decisions(BaseModel):
    decisions: dict[str, Literal["pending", "approved", "rejected"]] = {}
    categories: dict[str, str] = {}


class BulletAction(BaseModel):
    action: Literal["accept", "revert", "edit"]
    text: str | None = Field(default=None, max_length=1000)


def _default_llm_factory(settings: Settings) -> CachedLLM:
    from tailor.llm.openrouter import make_provider

    return CachedLLM(make_provider(settings), settings.cache_dir)


def _diff_masters(old: MasterResume | None, new: MasterResume) -> dict:
    """What a re-import would change, by source_id."""
    if old is None:
        return {"added": sorted(new.all_ids()), "removed": [], "changed": []}
    ob, nb = old.all_bullets(), new.all_bullets()
    return {
        "added": sorted(new.all_ids() - old.all_ids()),
        "removed": sorted(old.all_ids() - new.all_ids()),
        "changed": sorted(sid for sid in ob.keys() & nb.keys() if ob[sid].text != nb[sid].text),
    }


def create_app(settings: Settings | None = None,
               llm_factory: Callable[[Settings], CachedLLM] | None = None) -> FastAPI:
    settings = settings or load_settings()
    app = FastAPI(title="Resume Tailor", docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.state.settings = settings
    app.state.llm_factory = llm_factory or _default_llm_factory
    store = Store(settings.master_json, settings.runs_dir)

    def llm() -> CachedLLM:
        try:
            return app.state.llm_factory(settings)
        except LLMError as e:
            raise HTTPException(400, str(e)) from e

    def load(run_id: str):
        try:
            return store.load_run(run_id)
        except StoreError as e:
            raise HTTPException(404, str(e)) from e

    @app.exception_handler(StoreError)
    async def _store_error(_, exc: StoreError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(LLMError)
    async def _llm_error(_, exc: LLMError):
        return JSONResponse({"detail": str(exc)}, status_code=502)

    @app.exception_handler(JDError)
    async def _jd_error(_, exc: JDError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(RenderError)
    async def _render_error(_, exc: RenderError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(TemplateError)
    async def _template_error(_, exc: TemplateError):
        return JSONResponse({"detail": f"Could not build the template from your .docx: {exc}"}, status_code=400)

    @app.exception_handler(FontError)
    async def _font_error(_, exc: FontError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(PdfError)
    async def _pdf_error(_, exc: PdfError):
        return JSONResponse({"detail": "LibreOffice could not turn the resume into a PDF. Close any "
                                       "LibreOffice windows that show an error and try again. If it keeps "
                                       f"failing, reinstall LibreOffice. Details: {exc}"}, status_code=500)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_, exc: RequestValidationError):
        msgs = []
        for err in exc.errors():
            field = str(err.get("loc", ["", ""])[-1])
            if field == "jd":
                msgs.append("The job description is too short or too long. Paste the whole posting "
                            "(at least a few sentences, at most 60,000 characters).")
            else:
                msgs.append(f"{field.replace('_', ' ').capitalize()}: {err.get('msg', 'invalid value')}.")
        return JSONResponse({"detail": " ".join(dict.fromkeys(msgs))}, status_code=422)

    @app.exception_handler(Exception)
    async def _unexpected(_, exc: Exception):
        log.exception("Unexpected error")
        return JSONResponse({"detail": f"Something went wrong on the server ({type(exc).__name__}: {exc}). "
                                       f"The full error is in the terminal running the app."}, status_code=500)

    # ----- status and config -----
    @app.get("/api/status")
    def status():
        return {
            "master": store.has_master(), "draft": store.has_draft(),
            "master_docx": str(settings.master_docx.relative_to(ROOT)) if settings.master_docx.is_relative_to(ROOT)
            else settings.master_docx.name,
            "master_docx_found": settings.master_docx.exists(),
            "libreoffice": bool(settings.soffice()), "api_key": bool(settings.api_key),
            "model": settings.model, "max_pages": settings.max_pages,
        }

    @app.get("/api/industries")
    def industries():
        return sorted(settings.frameworks())

    # ----- master -----
    @app.get("/api/master")
    def get_master():
        if store.has_master():
            return {"master": store.load_master(), "is_draft": False}
        if store.has_draft():
            return {"master": store.load_draft(), "is_draft": True}
        raise HTTPException(404, "No master resume yet. Import your .docx first.")

    @app.put("/api/master")
    def put_master(master: MasterResume):
        from_import = not store.has_master()  # first save of a draft brings its layout
        warnings = store.save_master(master, from_import=from_import)
        return {"saved": True, "warnings": warnings}

    @app.post("/api/master/import")
    def import_master(file: UploadFile | None = File(default=None)):
        src = settings.master_docx
        if file is not None:
            name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(file.filename or "resume.docx").name)
            if not name.lower().endswith(".docx"):
                raise HTTPException(400, "Upload a .docx file.")
            src = settings.master_docx.parent / name
            src.parent.mkdir(parents=True, exist_ok=True)
            with open(src, "wb") as fh:
                shutil.copyfileobj(file.file, fh)
        if not src.exists():
            raise HTTPException(404, f"{src.name} not found. Put it in data/master/ or upload it.")
        try:
            result = import_docx(src, settings.lexicon(), settings.lint_rules())
        except Exception as e:  # a corrupt or non-Word file
            raise HTTPException(400, f"Could not read {src.name} as a Word document ({type(e).__name__}). "
                                     f"Save it again from Word as .docx and retry.") from e
        old = store.load_master() if store.has_master() else None
        draft = carry_ids(result.master, old) if old else result.master
        store.save_draft(draft)
        from docx import Document

        from tailor.importer.summary import summarize

        total = sum(1 for p in Document(str(src)).paragraphs if p.text.strip())
        summary = summarize(draft, paragraphs_total=total, paragraphs_mapped=len(result.paragraphs))
        return {"draft": draft, "notes": [n.__dict__ for n in result.notes], "diff": _diff_masters(old, draft),
                "summary": summary}

    @app.post("/api/master/accept-draft")
    def accept_draft():
        draft = store.load_draft()
        warnings = store.save_master(draft, from_import=True)
        store.draft_json.unlink(missing_ok=True)
        return {"saved": True, "warnings": warnings}

    # ----- runs -----
    @app.get("/api/runs")
    def list_runs():
        return store.list_runs()

    @app.post("/api/runs")
    def new_run(body: NewRun):
        master = store.load_master()
        t = pipeline.analyze(master, body.jd, llm(), settings, company=body.company.strip(),
                             role_title=body.role_title.strip(), industry=body.industry.strip())
        store.save_run(t, master, body.jd)
        return t

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str):
        t, m, d = load(run_id)
        files = sorted(p.name for p in d.iterdir() if p.suffix in (".docx", ".pdf"))
        names = {r.source_id: f"{r.title}, {r.company}" for r in m.roles}
        names |= {p.source_id: p.name for p in m.projects}
        names |= {e.source_id: e.degree for e in m.education}
        names["summary"] = "Summary"
        return {"run": t, "files": files, "parents": names,
                "skills": {s.source_id: {"name": s.name, "category": s.category} for s in m.skills}}

    @app.delete("/api/runs/{run_id}")
    def delete_run(run_id: str):
        load(run_id)
        store.delete_run(run_id)
        return {"deleted": run_id}

    @app.post("/api/runs/{run_id}/decisions")
    def decisions(run_id: str, body: Decisions):
        t, m, _ = load(run_id)
        pipeline.decide(t, body.decisions, body.categories)
        # Re-order now so the Fit screen can show where approved items will go.
        matcher = Matcher.from_requirements(t.requirements, settings.lexicon())
        select(m, matcher, t.missing_skills_review)
        store.save_run(t)
        return t

    @app.post("/api/runs/{run_id}/rewrite")
    def rewrite(run_id: str):
        t, m, _ = load(run_id)
        pipeline.rewrite(t, m, llm(), settings)
        t.dropped_ids = []
        store.save_run(t)
        return t

    @app.patch("/api/runs/{run_id}/bullets/{source_id}")
    def bullet(run_id: str, source_id: str, body: BulletAction):
        t, m, _ = load(run_id)
        idx = next((i for i, b in enumerate(t.bullets) if b.source_id == source_id), None)
        if idx is None:
            raise HTTPException(404, "No such bullet in this run.")
        b = t.bullets[idx]
        approved = [i.term for i in t.missing_skills_review if i.decision == Decision.approved]
        lexicon, rules = settings.lexicon(), settings.lint_rules()
        if body.action == "revert":
            b = b.model_copy(update={"final_text": b.original_text, "status": BulletStatus.original, "issues": []})
        elif body.action == "edit":
            if not body.text or not body.text.strip():
                raise HTTPException(400, "Edited text is empty.")
            b = recheck_edit(b, body.text, approved, lexicon, rules)
        matcher = Matcher.from_requirements(t.requirements, lexicon)
        ranked = select(m, matcher, t.missing_skills_review).ranked_terms
        apply_bold([b], ranked, lexicon, rules)
        t.bullets[idx] = b
        store.save_run(t)
        return b

    @app.post("/api/runs/{run_id}/export")
    def do_export(run_id: str):
        t, m, d = load(run_id)
        base = export_basename(m, t)
        for old in list(d.glob("*.docx")) + list(d.glob("*.pdf")):
            old.unlink()
        t.dropped_ids = []
        res = export(t, m, settings, d, basename=base)
        store.save_run(t)
        return {"run": t, "files": sorted(p.name for p in d.iterdir() if p.suffix in (".docx", ".pdf")),
                "pages": res.pages, "dropped": res.dropped}

    @app.get("/api/runs/{run_id}/files/{kind}")
    def download(run_id: str, kind: Literal["docx", "pdf", "json"], inline: bool = False):
        t, _, d = load(run_id)
        if kind == "json":
            path = d / "tailored.json"
            return FileResponse(path, media_type="application/json",
                                filename=f"tailored_{t.run_id}.json")
        files = sorted(d.glob(f"*.{kind}"))
        if not files:
            raise HTTPException(404, f"No {kind} yet. Export first.")
        media = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                 "pdf": "application/pdf"}[kind]
        disposition = "inline" if inline else "attachment"
        return FileResponse(files[0], media_type=media, filename=files[0].name,
                            content_disposition_type=disposition)

    @app.get("/api/runs/{run_id}/preview/{page}.png")
    def preview(run_id: str, page: int):
        """A page of the exported PDF as an image, so the preview works in every browser."""
        _, _, d = load(run_id)
        pdfs = sorted(d.glob("*.pdf"))
        if not pdfs:
            raise HTTPException(404, "No PDF yet. Export first.")
        try:
            img = page_image(pdfs[0], page, d / f".preview-{page}.png")
        except IndexError as e:
            raise HTTPException(404, str(e)) from e
        return FileResponse(img, media_type="image/png", headers={"Cache-Control": "no-store"})

    # ----- UI -----
    ui_dir = ROOT / "ui"
    if ui_dir.exists():
        app.mount("/ui", NoCacheStaticFiles(directory=ui_dir, html=True), name="ui")

        @app.get("/", include_in_schema=False)
        def root():
            return RedirectResponse("/ui/")

    return app


app = create_app()

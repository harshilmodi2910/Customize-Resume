"""Command line: tailor serve | import | summary | check-llm | doctor | golden."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from tailor.config import load_settings


def cmd_import(args) -> int:
    from docx import Document

    from tailor.importer.docx_import import carry_ids, import_docx
    from tailor.importer.summary import refresh_formatting, summarize
    from tailor.models import MasterResume

    s = load_settings()
    src = Path(args.docx) if args.docx else s.master_docx
    result = import_docx(src, s.lexicon(), s.lint_rules())
    master = result.master
    old = None
    if s.master_json.exists():
        old = MasterResume.model_validate_json(s.master_json.read_text(encoding="utf-8"))
        master = carry_ids(master, old)
        print(f"Kept ids from {s.master_json.name} where the text matched.")

    total = sum(1 for p in Document(str(src)).paragraphs if p.text.strip())
    print()
    print(summarize(master, paragraphs_total=total, paragraphs_mapped=len(result.paragraphs), notes=result.notes))
    print()

    if args.refresh_master:
        if old is None:
            print(f"No {s.master_json.name} yet; nothing to refresh. Save the draft first.")
            return 1
        refreshed, n = refresh_formatting(old, master)
        backup = s.master_json.with_suffix(".json.bak")
        backup.write_text(s.master_json.read_text(encoding="utf-8"), encoding="utf-8")
        s.master_json.write_text(refreshed.model_dump_json(indent=2), encoding="utf-8")
        print(f"Updated formatting on {n} item(s) in {s.master_json.name}; text and ids unchanged. "
              f"Backup: {backup.name}")
        return 0

    out = s.master_json.with_name("master_resume.draft.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(master.model_dump_json(indent=2), encoding="utf-8")
    print(f"Wrote {out}")
    print(f"When it looks right, rename it to {s.master_json.name} (or save it from the Master screen).")
    return 0


def cmd_summary(args) -> int:
    from tailor.importer.summary import summarize
    from tailor.models import MasterResume

    s = load_settings()
    path = Path(args.json) if args.json else s.master_json
    if not path.exists():
        print(f"{path} not found. Run `tailor import` first.")
        return 1
    print(summarize(MasterResume.model_validate_json(path.read_text(encoding="utf-8"))))
    return 0


def cmd_golden(args) -> int:
    from tailor.models import MasterResume
    from tailor.render.golden import GoldenError, report, run_golden

    s = load_settings()
    soffice = s.soffice()
    if not soffice:
        print("LibreOffice was not found. Install it from https://www.libreoffice.org/download/.")
        return 1
    if not s.master_json.exists():
        print(f"{s.master_json} not found. Run `tailor import` and save the draft first.")
        return 1
    master = MasterResume.model_validate_json(s.master_json.read_text(encoding="utf-8"))
    out = Path(args.out) if args.out else s.master_json.parent.parent / "golden"
    try:
        result = run_golden(master, s.master_docx, out, soffice)
    except GoldenError as e:
        print(e)
        return 1
    print(report(result))
    return 0 if result.passed else 1


def cmd_run(args) -> int:
    """Whole pipeline for one JD, without the UI. Missing skills are left unapproved."""
    from tailor.pipeline import run as pipeline
    from tailor.llm.base import CachedLLM
    from tailor.llm.openrouter import make_provider
    from tailor.render.fit import export, export_basename
    from tailor.store import Store

    s = load_settings()
    store = Store(s.master_json, s.runs_dir)
    master = store.load_master()
    jd = Path(args.jd).read_text(encoding="utf-8")
    llm = CachedLLM(make_provider(s), s.cache_dir)
    t = pipeline.analyze(master, jd, llm, s, company=args.company, role_title=args.role)
    store.save_run(t, master, jd)
    print(f"Run {t.run_id}: fit {t.fit.score:.0f}/100, {len(t.missing_skills_review)} missing skills "
          f"left unapproved")
    pipeline.rewrite(t, master, llm, s)
    t.dropped_ids = []
    _, m, d = store.load_run(t.run_id)
    res = export(t, m, s, d, basename=export_basename(m, t))
    store.save_run(t)
    print(f"{res.pages} page(s), {len(res.dropped)} item(s) dropped to fit")
    for c in t.audit_report.checks:
        print(f"  [{'ok' if c.passed else 'FAIL'}] {c.check}: {c.detail}")
    print(res.pdf or res.docx)
    return 0 if t.audit_report.passed else 1


def cmd_serve(args) -> int:
    import socket
    import threading
    import time
    import webbrowser

    import uvicorn

    url = f"http://{args.host}:{args.port}/"
    with socket.socket() as sock:
        in_use = sock.connect_ex((args.host, args.port)) == 0
    if in_use:
        print(f"Something is already running on {url}. If it is Resume Tailor, it is opening now.")
        if args.open:
            webbrowser.open(url)
        return 0

    if args.open:
        def open_when_ready() -> None:
            for _ in range(100):
                with socket.socket() as sock:
                    if sock.connect_ex((args.host, args.port)) == 0:
                        webbrowser.open(url)
                        return
                time.sleep(0.2)

        threading.Thread(target=open_when_ready, daemon=True).start()
    print(f"Resume Tailor is running at {url}  (Ctrl+C to stop)")
    uvicorn.run("tailor.api:app", host=args.host, port=args.port, reload=False, log_level="warning")
    return 0


def cmd_doctor(args) -> int:
    from tailor.doctor import report, run_checks

    s = load_settings()
    print("Checking what the app needs:")
    text, ok = report(run_checks(s, fonts=not args.no_fonts))
    print(text)
    if not ok:
        print("Fix the FAIL items above, then run this again.")
    return 0 if ok else 1


def cmd_check_llm(args) -> int:
    from tailor.llm.openrouter import check_connection

    s = load_settings()
    return check_connection(s, list_free=args.list_free)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="tailor")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_imp = sub.add_parser("import", help="parse the master .docx into a draft master_resume.json")
    p_imp.add_argument("docx", nargs="?", help="path to the .docx (default: paths.master_docx)")
    p_imp.add_argument("--refresh-master", action="store_true",
                       help="copy bold/italic and separators into master_resume.json; keep its text and ids")
    p_imp.set_defaults(func=cmd_import)

    p_sum = sub.add_parser("summary", help="print a readable summary of master_resume.json")
    p_sum.add_argument("json", nargs="?", help="path to a master json (default: paths.master_json)")
    p_sum.set_defaults(func=cmd_summary)

    p_gold = sub.add_parser("golden", help="render the master untailored and compare it with the original")
    p_gold.add_argument("--out", help="folder for PDFs and side-by-side images (default: data/golden)")
    p_gold.set_defaults(func=cmd_golden)

    p_run = sub.add_parser("run", help="tailor the master to one JD and export it, without the UI")
    p_run.add_argument("jd", help="path to a .txt file with the job description")
    p_run.add_argument("--company", default="", help="company name, used in the file name")
    p_run.add_argument("--role", default="", help="role title")
    p_run.set_defaults(func=cmd_run)

    p_srv = sub.add_parser("serve", help="run the web app")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.add_argument("--open", action="store_true", help="open the app in the browser once it is up")
    p_srv.set_defaults(func=cmd_serve)

    p_doc = sub.add_parser("doctor", help="check LibreOffice, fonts, the API key and the master resume")
    p_doc.add_argument("--no-fonts", action="store_true", help="skip the font check (it converts your resume once)")
    p_doc.set_defaults(func=cmd_doctor)

    p_chk = sub.add_parser("check-llm", help="check the API key and model")
    p_chk.add_argument("--list-free", action="store_true", help="list free models you can use")
    p_chk.set_defaults(func=cmd_check_llm)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

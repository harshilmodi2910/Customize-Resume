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


def cmd_serve(args) -> int:
    import uvicorn

    uvicorn.run("tailor.api:app", host=args.host, port=args.port, reload=False)
    return 0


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

    p_srv = sub.add_parser("serve", help="run the web app")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.set_defaults(func=cmd_serve)

    p_chk = sub.add_parser("check-llm", help="check the API key and model")
    p_chk.add_argument("--list-free", action="store_true", help="list free models you can use")
    p_chk.set_defaults(func=cmd_check_llm)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

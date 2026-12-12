"""Command line: tailor serve | import | check-llm."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from tailor.config import load_settings


def cmd_import(args) -> int:
    from tailor.importer.docx_import import carry_ids, import_docx
    from tailor.models import MasterResume

    s = load_settings()
    src = Path(args.docx) if args.docx else s.master_docx
    result = import_docx(src, s.lexicon(), s.lint_rules())
    master = result.master
    if s.master_json.exists():
        old = MasterResume.model_validate_json(s.master_json.read_text(encoding="utf-8"))
        master = carry_ids(master, old)
        print(f"Kept ids from {s.master_json.name} where the text matched.")

    out = s.master_json.with_name("master_resume.draft.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(master.model_dump_json(indent=2), encoding="utf-8")
    m = master
    print(f"Wrote {out}")
    print(f"  {len(m.roles)} roles, {sum(len(r.bullets) for r in m.roles)} role bullets, "
          f"{len(m.projects)} projects, {len(m.education)} education, "
          f"{len(m.certifications)} certifications, {len(m.skills)} skills")
    if result.notes:
        print("Check these before using the draft:")
        for n in result.notes:
            print(f"  - [{n.where}] {n.message}")
    print(f"When it looks right, rename it to {s.master_json.name} (or save it from the Master screen).")
    return 0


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
    p_imp.set_defaults(func=cmd_import)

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

"""Checks everything the app needs before it starts, and says how to fix what is missing."""

from __future__ import annotations

import platform
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from tailor.config import Settings


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    fatal: bool = True  # the app cannot do its job without it


def _libreoffice_hint() -> str:
    system = platform.system()
    if system == "Windows":
        return "Install it with `winget install TheDocumentFoundation.LibreOffice` or from https://www.libreoffice.org/download/."
    if system == "Darwin":
        return "Install it with `brew install --cask libreoffice` or from https://www.libreoffice.org/download/."
    return "Install it with your package manager, e.g. `sudo apt install libreoffice-writer`."


def run_checks(s: Settings, *, fonts: bool = True) -> list[Check]:
    checks: list[Check] = []

    soffice = s.soffice()
    checks.append(Check("LibreOffice", bool(soffice),
                        soffice or f"Not found. PDF export needs it. {_libreoffice_hint()} "
                                   f"Or set render.soffice_path in config/settings.toml."))

    env = s.config_dir.parent / ".env"
    if s.api_key:
        checks.append(Check("OpenRouter API key", True, "OPENROUTER_API_KEY is set (not shown)."))
    else:
        where = "in .env" if env.exists() else "in a .env file (copy .env.example to .env)"
        checks.append(Check("OpenRouter API key", False,
                            f"OPENROUTER_API_KEY is empty. Put your key {where}; get one at "
                            f"https://openrouter.ai/keys. The app opens without it, but cannot analyze "
                            f"or rewrite.", fatal=False))

    if s.master_docx.exists():
        checks.append(Check("Master resume", True, str(s.master_docx.name)))
    else:
        checks.append(Check("Master resume", False,
                            f"{s.master_docx} not found. Put your .docx there (or upload it in the app).",
                            fatal=False))

    if fonts and soffice and s.master_docx.exists():
        checks.append(_font_check(s, soffice))

    try:
        from tailor.render.golden import find_pdftoppm

        p = find_pdftoppm()
    except Exception:  # Pillow is a dev dependency
        p = shutil.which("pdftoppm")
    checks.append(Check("pdftoppm (Poppler)", bool(p),
                        p or "Not found. Only needed for `tailor golden` and the golden test.", fatal=False))
    return checks


def _font_check(s: Settings, soffice: str) -> Check:
    """Convert the reference copy of the master and see that its own fonts were used."""
    from tailor.render.fonts import docx_fonts, missing_fonts, missing_fonts_message
    from tailor.render.pdf import PdfError, docx_to_pdf
    from tailor.template.build import TemplateError, ensure_template

    try:
        tp = ensure_template(s.master_docx)
    except TemplateError as e:
        return Check("Fonts", False, f"Could not read the master .docx: {e}")
    with tempfile.TemporaryDirectory(prefix="tailor-fonts-") as tmp:
        docx = Path(tmp) / "reference.docx"
        shutil.copyfile(tp.reference, docx)
        try:
            pdf = docx_to_pdf(docx, soffice)
        except (PdfError, subprocess.SubprocessError) as e:
            return Check("Fonts", False, f"LibreOffice could not convert the resume: {e}")
        missing = missing_fonts(docx, pdf)
        used = ", ".join(sorted(docx_fonts(docx)))
    if missing:
        return Check("Fonts", False, missing_fonts_message(missing))
    return Check("Fonts", True, f"LibreOffice has every font your resume uses: {used}.")


def report(checks: list[Check]) -> tuple[str, bool]:
    lines = []
    ok = True
    for c in checks:
        mark = "ok  " if c.ok else ("FAIL" if c.fatal else "warn")
        lines.append(f"  [{mark}] {c.name}: {c.detail}")
        if not c.ok and c.fatal:
            ok = False
    return "\n".join(lines), ok

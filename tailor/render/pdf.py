"""Converts the .docx to PDF with LibreOffice, then reads and cleans it with pypdf."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from pypdf import PdfReader, PdfWriter


class PdfError(RuntimeError):
    pass


def docx_to_pdf_many(docxs: list[Path], soffice: str, timeout: int = 300) -> list[Path]:
    """Convert several files in one LibreOffice start, which is most of the cost.

    A throwaway profile keeps this away from any LibreOffice window you have open.
    All files must be in the same folder.
    """
    docxs = [Path(d).resolve() for d in docxs]
    if not docxs:
        return []
    outdir = docxs[0].parent
    profile = Path(tempfile.mkdtemp(prefix="tailor-lo-"))
    try:
        cmd = [
            soffice, "--headless", "--norestore", "--nolockcheck",
            f"-env:UserInstallation={profile.as_uri()}",
            "--convert-to", "pdf", "--outdir", str(outdir), *map(str, docxs),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        pdfs = [d.with_suffix(".pdf") for d in docxs]
        missing = [p.name for p in pdfs if not p.exists()]
        if result.returncode != 0 or missing:
            raise PdfError(f"LibreOffice failed ({result.returncode}) for {missing}: "
                           f"{result.stderr.strip()[:300]}")
        return pdfs
    except subprocess.TimeoutExpired as e:
        raise PdfError("LibreOffice took too long to convert the document.") from e
    finally:
        shutil.rmtree(profile, ignore_errors=True)


def docx_to_pdf(docx: Path, soffice: str, timeout: int = 180) -> Path:
    return docx_to_pdf_many([docx], soffice, timeout)[0]


def page_count(pdf: Path) -> int:
    return len(PdfReader(str(pdf)).pages)


def pdf_fonts(pdf: Path) -> set[str]:
    """Base font names used in the PDF, without the subset prefix (ABCDEF+Calibri -> Calibri)."""
    names: set[str] = set()
    for page in PdfReader(str(pdf)).pages:
        res = page.get("/Resources") or {}
        fonts = res.get("/Font") or {}
        for ref in fonts.values():
            base = str(ref.get_object().get("/BaseFont", ""))
            if base:
                names.add(base.lstrip("/").split("+")[-1])
    return names


def clean_pdf_metadata(pdf: Path, title: str) -> dict[str, str]:
    """Replace the PDF's metadata with a title only. Returns what was written."""
    reader = PdfReader(str(pdf))
    writer = PdfWriter(clone_from=reader)
    meta = {"/Title": title, "/Author": "", "/Subject": "", "/Keywords": "",
            "/Creator": "", "/Producer": ""}
    writer.metadata = None
    writer.add_metadata(meta)
    # Drop XMP metadata, which can repeat author and tool names.
    root = writer._root_object
    if "/Metadata" in root:
        del root["/Metadata"]
    tmp = pdf.with_suffix(".tmp.pdf")
    with open(tmp, "wb") as fh:
        writer.write(fh)
    tmp.replace(pdf)
    return read_pdf_metadata(pdf)


def read_pdf_metadata(pdf: Path) -> dict[str, str]:
    reader = PdfReader(str(pdf))
    info = reader.metadata or {}
    out = {str(k): str(v) for k, v in info.items()}
    if "/Metadata" in reader.trailer["/Root"]:
        out["XMP"] = "present"
    return out


def page_image(pdf: Path, page: int, out: Path, scale: float = 2.0) -> Path:
    """PNG of one page of the PDF itself (not a re-render of the docx), cached next to it."""
    import pypdfium2 as pdfium

    if out.exists() and out.stat().st_mtime >= pdf.stat().st_mtime:
        return out
    doc = pdfium.PdfDocument(str(pdf))
    try:
        if not 1 <= page <= len(doc):
            raise IndexError(f"The PDF has {len(doc)} page(s); there is no page {page}.")
        bitmap = doc[page - 1].render(scale=scale)
        bitmap.to_pil().save(out)
    finally:
        doc.close()
    return out


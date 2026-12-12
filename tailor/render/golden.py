"""Golden check: does the untailored render look exactly like the master resume?

The master's reference copy (see tailor/template/normalize.py) and the master
rendered through the template with no tailoring are both converted to PDF by
LibreOffice, rasterized at 150 dpi with pdftoppm, and compared page by page:
page count, extracted text (whitespace ignored) and the share of pixels that
differ. Side-by-side images (reference | render | differences in red) are
written so a person can look at them too.
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader

from tailor.models import MasterResume
from tailor.render.docx_render import render_docx, untailored
from tailor.render.fonts import check_fonts
from tailor.render.pdf import docx_to_pdf_many
from tailor.template.build import ensure_template

DPI = 150
# A pixel counts as different when its grey level moves by more than this (0-255),
# which ignores anti-aliasing noise.
PIXEL_TOLERANCE = 48
# Largest share of differing pixels allowed on any page.
MAX_PAGE_DIFF = 0.002


class GoldenError(RuntimeError):
    pass


def find_pdftoppm() -> str | None:
    found = shutil.which("pdftoppm")
    if found:
        return found
    candidates: list[str] = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates += glob.glob(os.path.join(local, "Microsoft", "WinGet", "Packages", "*Poppler*",
                                             "*", "Library", "bin", "pdftoppm.exe"))
        candidates += glob.glob(os.path.join(local, "Microsoft", "WinGet", "Links", "pdftoppm.exe"))
    candidates += glob.glob(r"C:\Program Files\poppler*\Library\bin\pdftoppm.exe")
    candidates += glob.glob(r"C:\Program Files\poppler*\bin\pdftoppm.exe")
    candidates += ["/opt/homebrew/bin/pdftoppm", "/usr/local/bin/pdftoppm", "/usr/bin/pdftoppm"]
    return next((c for c in candidates if os.path.exists(c)), None)


def rasterize(pdf: Path, prefix: Path, pdftoppm: str, dpi: int = DPI) -> list[Path]:
    for old in prefix.parent.glob(prefix.name + "-*.png"):
        old.unlink()
    subprocess.run([pdftoppm, "-r", str(dpi), "-png", str(pdf), str(prefix)], check=True,
                   capture_output=True, timeout=120)
    pages = sorted(prefix.parent.glob(prefix.name + "-*.png"),
                   key=lambda p: int(re.search(r"-(\d+)\.png$", p.name).group(1)))
    return pages


def pdf_text(pdf: Path) -> list[str]:
    return [page.extract_text() or "" for page in PdfReader(str(pdf)).pages]


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


@dataclass
class PageDiff:
    page: int
    ratio: float  # share of pixels that differ
    box: tuple[int, int, int, int] | None  # bounding box of the differences
    image: Path | None = None  # side-by-side picture


@dataclass
class GoldenResult:
    reference_pdf: Path
    rendered_pdf: Path
    reference_pages: int
    rendered_pages: int
    text_match: bool
    text_diff: list[str] = field(default_factory=list)
    pages: list[PageDiff] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return (self.reference_pages == self.rendered_pages and self.text_match
                and all(p.ratio <= MAX_PAGE_DIFF for p in self.pages))


def compare_images(a_path: Path, b_path: Path, out: Path | None) -> tuple[float, tuple | None]:
    from PIL import Image, ImageChops, ImageOps

    a = Image.open(a_path).convert("L")
    b = Image.open(b_path).convert("L")
    if a.size != b.size:
        b = b.resize(a.size)
    mask = ImageChops.difference(a, b).point(lambda v: 255 if v > PIXEL_TOLERANCE else 0)
    hist = mask.histogram()
    ratio = hist[255] / (a.size[0] * a.size[1])
    if out is not None:
        w, h = a.size
        overlay = ImageOps.colorize(b, black="#9ca3af", white="white").convert("RGB")
        overlay.paste((220, 38, 38), mask=mask)
        sheet = Image.new("RGB", (w * 3 + 40, h), "white")
        sheet.paste(a.convert("RGB"), (0, 0))
        sheet.paste(b.convert("RGB"), (w + 20, 0))
        sheet.paste(overlay, (2 * w + 40, 0))
        sheet.save(out)
    return ratio, mask.getbbox()


def _text_diff(a: str, b: str) -> list[str]:
    import difflib

    al = [x for x in a.splitlines() if x.strip()]
    bl = [x for x in b.splitlines() if x.strip()]
    if _squash(a) == _squash(b):
        return []
    return [d for d in difflib.unified_diff(al, bl, "reference", "rendered", lineterm="", n=0)
            if not d.startswith(("---", "+++", "@@"))][:20]


def run_golden(master: MasterResume, master_docx: Path, out_dir: Path, soffice: str,
               pdftoppm: str | None = None) -> GoldenResult:
    pdftoppm = pdftoppm or find_pdftoppm()
    if not pdftoppm:
        raise GoldenError("pdftoppm was not found. Install Poppler (Windows: `winget install "
                          "oschwartz10612.Poppler`, macOS: `brew install poppler`, Linux: "
                          "`apt install poppler-utils`).")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tp = ensure_template(Path(master_docx))
    ref_docx = out_dir / "reference.docx"
    shutil.copyfile(tp.reference, ref_docx)
    ren_docx = render_docx(untailored(master), master, out_dir / "rendered.docx", template=tp)
    ref_pdf, ren_pdf = docx_to_pdf_many([ref_docx, ren_docx], soffice)
    check_fonts(ref_docx, ref_pdf)
    check_fonts(ren_docx, ren_pdf)

    ref_text, ren_text = pdf_text(ref_pdf), pdf_text(ren_pdf)
    ref_png = rasterize(ref_pdf, out_dir / "reference", pdftoppm)
    ren_png = rasterize(ren_pdf, out_dir / "rendered", pdftoppm)
    result = GoldenResult(
        reference_pdf=ref_pdf, rendered_pdf=ren_pdf,
        reference_pages=len(ref_png), rendered_pages=len(ren_png),
        text_match=_squash("".join(ref_text)) == _squash("".join(ren_text)),
        text_diff=_text_diff("\n".join(ref_text), "\n".join(ren_text)),
    )
    for k, (a, b) in enumerate(zip(ref_png, ren_png), 1):
        side = out_dir / f"side-by-side-{k}.png"
        ratio, box = compare_images(a, b, side)
        result.pages.append(PageDiff(page=k, ratio=ratio, box=box, image=side))
    return result


def report(result: GoldenResult) -> str:
    lines = [f"Pages: reference {result.reference_pages}, rendered {result.rendered_pages}",
             f"Text: {'same' if result.text_match else 'DIFFERENT'}"]
    lines += [f"  {d}" for d in result.text_diff]
    for p in result.pages:
        verdict = "ok" if p.ratio <= MAX_PAGE_DIFF else "TOO DIFFERENT"
        lines.append(f"Page {p.page}: {p.ratio:.4%} of pixels differ ({verdict})"
                     + (f", around {p.box}" if p.box else "") + (f"  -> {p.image}" if p.image else ""))
    lines.append("PASS" if result.passed else "FAIL")
    return "\n".join(lines)

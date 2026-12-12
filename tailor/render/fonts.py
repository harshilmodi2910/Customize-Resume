"""Makes sure LibreOffice used the resume's own fonts.

LibreOffice silently swaps a missing font for a look-alike, which changes line
breaks and page count. After converting, the fonts the .docx asks for (on runs
with visible text, and the bullet glyph fonts) are compared with the fonts
embedded in the PDF. If one is missing, export stops and says which font to
install, instead of handing over a PDF that only looks close.
"""

from __future__ import annotations

import platform
import re
import zipfile
from pathlib import Path

from lxml import etree

from tailor.render.pdf import pdf_fonts

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS = {"w": W, "a": A}


class FontError(RuntimeError):
    def __init__(self, missing: list[str]):
        self.missing = missing
        super().__init__(missing_fonts_message(missing))


def install_hint() -> str:
    system = platform.system()
    if system == "Windows":
        return ("On Windows, right-click the font's .ttf files and choose \"Install for all users\" "
                "(Calibri and Cambria come with Microsoft Office). Then close every LibreOffice window "
                "and export again.")
    if system == "Darwin":
        return ("On macOS, open the .ttf files and click Install Font, or copy them into ~/Library/Fonts "
                "(Calibri comes with Microsoft Office for Mac). Then quit LibreOffice and export again.")
    return ("On Linux, copy the .ttf files into ~/.local/share/fonts and run `fc-cache -f`. "
            "Then export again.")


def missing_fonts_message(missing: list[str]) -> str:
    names = ", ".join(f'"{m}"' for m in missing)
    return (f"Your resume uses the font {names}, but LibreOffice could not find it and would have "
            f"swapped in a different font, so the PDF would not match your resume. Install the font "
            f"and try again. {install_hint()}")


def _theme_fonts(z: zipfile.ZipFile) -> dict[str, str]:
    fonts = {"minor": "Calibri", "major": "Calibri Light"}
    for name in z.namelist():
        if name.startswith("word/theme/") and name.endswith(".xml"):
            root = etree.fromstring(z.read(name))
            for key in ("minor", "major"):
                found = root.xpath(f"//a:{key}Font/a:latin/@typeface", namespaces=NS)
                if found:
                    fonts[key] = found[0]
    return fonts


def _font_of(rfonts, theme: dict[str, str]) -> str | None:
    if rfonts is None:
        return None
    for attr in ("ascii", "hAnsi"):
        v = rfonts.get(f"{{{W}}}{attr}")
        if v:
            return v
    t = rfonts.get(f"{{{W}}}asciiTheme") or rfonts.get(f"{{{W}}}hAnsiTheme")
    if t:
        return theme["major" if t.startswith("major") else "minor"]
    return None


def docx_fonts(docx: Path) -> set[str]:
    """Fonts that draw visible text or bullets in a .docx."""
    used: set[str] = set()
    with zipfile.ZipFile(docx) as z:
        names = set(z.namelist())
        theme = _theme_fonts(z)
        styles = etree.fromstring(z.read("word/styles.xml")) if "word/styles.xml" in names else None
        default = None
        para_style_font: dict[str, str | None] = {}
        char_style_font: dict[str, str | None] = {}
        if styles is not None:
            default = _font_of((styles.xpath("//w:docDefaults/w:rPrDefault/w:rPr/w:rFonts", namespaces=NS)
                                or [None])[0], theme)
            for st in styles.xpath("//w:style", namespaces=NS):
                sid = st.get(f"{{{W}}}styleId")
                f = _font_of((st.xpath("./w:rPr/w:rFonts", namespaces=NS) or [None])[0], theme)
                (char_style_font if st.get(f"{{{W}}}type") == "character" else para_style_font)[sid] = f
        default = default or theme["minor"]

        num_ids: set[str] = set()
        stories = [n for n in names if re.match(r"word/(document|header\d*|footer\d*)\.xml$", n)]
        for name in stories:
            root = etree.fromstring(z.read(name))
            for p in root.iter(f"{{{W}}}p"):
                nid = p.xpath("./w:pPr/w:numPr/w:numId/@w:val", namespaces=NS)
                if nid:
                    num_ids.add(nid[0])
                pstyle = (p.xpath("./w:pPr/w:pStyle/@w:val", namespaces=NS) or [None])[0]
                for r in p.iter(f"{{{W}}}r"):
                    text = "".join(r.xpath("./w:t/text()", namespaces=NS))
                    if not text.strip():
                        continue
                    f = _font_of((r.xpath("./w:rPr/w:rFonts", namespaces=NS) or [None])[0], theme)
                    if f is None:
                        cstyle = (r.xpath("./w:rPr/w:rStyle/@w:val", namespaces=NS) or [None])[0]
                        f = char_style_font.get(cstyle) or para_style_font.get(pstyle) or default
                    used.add(f)

        if num_ids and "word/numbering.xml" in names:
            num = etree.fromstring(z.read("word/numbering.xml"))
            for nid in num_ids:
                abs_id = num.xpath(f"//w:num[@w:numId='{nid}']/w:abstractNumId/@w:val", namespaces=NS)
                if not abs_id:
                    continue
                lvl = num.xpath(f"//w:abstractNum[@w:abstractNumId='{abs_id[0]}']/w:lvl[@w:ilvl='0']",
                                namespaces=NS)
                if not lvl or lvl[0].xpath("./w:numFmt/@w:val", namespaces=NS) != ["bullet"]:
                    continue
                f = _font_of((lvl[0].xpath("./w:rPr/w:rFonts", namespaces=NS) or [None])[0], theme)
                if f:
                    used.add(f)
    return used


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def missing_fonts(docx: Path, pdf: Path) -> list[str]:
    """Fonts the .docx uses that are not embedded in the PDF LibreOffice made from it."""
    embedded = [_norm(f) for f in pdf_fonts(pdf)]
    out = []
    for font in sorted(docx_fonts(docx)):
        want = _norm(font)
        if not any(e.startswith(want) for e in embedded):
            out.append(font)
    return out


def check_fonts(docx: Path, pdf: Path) -> None:
    missing = missing_fonts(docx, pdf)
    if missing:
        raise FontError(missing)

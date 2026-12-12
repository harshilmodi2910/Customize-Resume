"""Golden test: the master rendered with no tailoring must look exactly like the original.

Both the reference copy of the master docx and the untailored render are converted
by LibreOffice, rasterized at 150 dpi with pdftoppm, and compared: same page count,
same text, and at most MAX_PAGE_DIFF of pixels different on any page.

The first test uses the synthetic resume and runs anywhere LibreOffice and Poppler
are installed. The second uses your own resume from data/ and is skipped when it
is not there (data/ is never committed).
"""

import pytest

from tailor.config import load_settings
from tailor.importer.docx_import import import_docx
from tailor.models import MasterResume
from tailor.render.golden import MAX_PAGE_DIFF, find_pdftoppm, report, run_golden
from tailor.validate.lexicon import Lexicon
from tests.fixtures.build_docx import build

pytestmark = pytest.mark.libreoffice


@pytest.fixture(scope="module")
def tools():
    soffice = load_settings().soffice()
    pdftoppm = find_pdftoppm()
    if not soffice or not pdftoppm:
        pytest.skip("needs LibreOffice and pdftoppm (Poppler)")
    return soffice, pdftoppm


def _assert_golden(result):
    assert result.reference_pages == result.rendered_pages, report(result)
    assert result.text_match, report(result)
    for page in result.pages:
        assert page.ratio <= MAX_PAGE_DIFF, report(result)


def test_golden_synthetic_resume(tmp_path, tools):
    soffice, pdftoppm = tools
    docx = build(tmp_path / "master" / "Master.docx")
    master = import_docx(docx, Lexicon()).master
    result = run_golden(master, docx, tmp_path / "golden", soffice, pdftoppm)
    _assert_golden(result)
    assert all(p.ratio == 0 for p in result.pages), report(result)


def test_golden_real_resume(tmp_path, tools):
    soffice, pdftoppm = tools
    settings = load_settings()
    if not settings.master_docx.exists() or not settings.master_json.exists():
        pytest.skip("no master resume in data/master")
    master = MasterResume.model_validate_json(settings.master_json.read_text(encoding="utf-8"))
    result = run_golden(master, settings.master_docx, tmp_path / "golden", soffice, pdftoppm)
    _assert_golden(result)


def test_golden_detects_a_change(tmp_path, tools):
    """The check is not blind: a dropped bullet must fail it."""
    soffice, pdftoppm = tools
    docx = build(tmp_path / "master" / "Master.docx")
    master = import_docx(docx, Lexicon()).master
    master.roles[0].bullets[0].text = "A different first bullet that changes the page"
    result = run_golden(master, docx, tmp_path / "golden", soffice, pdftoppm)
    assert not result.passed

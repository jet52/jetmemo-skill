"""extract_text.py flags scanned pages whose text layer is missing words.

The PDFs are made here from invented text. The end-to-end tests need poppler
and tesseract and are skipped without them.
"""

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skill" / "scripts"))

import extract_text as et  # noqa: E402

BODY = [
    "The appraiser inspected the northern parcel during early spring",
    "and found standing water across several acres of planted wheat.",
    "Comparable properties nearby sold within eighteen months before",
    "that inspection, although none included drainage easements like",
    "those burdening this land. Accordingly, the report adjusts each",
    "comparable downward and explains every adjustment separately in",
    "the attached schedule, which the witness prepared personally.",
]
PARTIAL = "The appraiser inspected the northern parcel during early spring and found it."

needs_tools = pytest.mark.skipif(
    not all(shutil.which(t) for t in ("pdfimages", "pdftoppm", "tesseract", "pdftotext")),
    reason="poppler and tesseract required")


def _scan(path, layers):
    """One full-page image of BODY per entry, over the given invisible text."""
    fitz = pytest.importorskip("fitz")
    src = fitz.open()
    page = src.new_page()
    for i, line in enumerate(BODY):
        page.insert_text((60, 100 + 24 * i), line, fontsize=14)
    pix = page.get_pixmap(dpi=200)
    doc = fitz.open()
    for layer in layers:
        p = doc.new_page()
        p.insert_image(p.rect, pixmap=pix)
        for i, line in enumerate(layer):
            p.insert_text((60, 100 + 24 * i), line, fontsize=14, render_mode=3)
    doc.save(path)


def _words(lines):
    return et._OCR_WORD_RE.findall(" ".join(lines).lower())


def test_layer_lacks():
    words = _words(BODY)
    assert et.layer_lacks(PARTIAL, words)
    assert not et.layer_lacks("\n".join(BODY), words)
    # Split and hyphenated words are present, not missing.
    assert not et.layer_lacks("\n".join(BODY).replace("inspect", "in-\nspect"), words)
    # A few words OCR adds (a stamp, a signature block) are not a mismatch.
    assert not et.layer_lacks("\n".join(BODY), words + ["filed", "clerk", "stamped"])


def test_sample_takes_sparsest_and_spread():
    pages = [et.PageScore(i, "x", 8.0, 1000 - i, 0.0) for i in range(1, 101)]
    got = [p.page_num for p in et._ocr_sample(pages)]
    assert got[:3] == [100, 99, 98] and len(set(got)) == 5
    assert et._ocr_sample(pages[:1]) == pages[:1]
    assert et._ocr_sample([]) == []


@needs_tools
def test_incomplete_layer_is_flagged_and_complete_one_is_not(tmp_path):
    pdf = tmp_path / "scan.pdf"
    _scan(pdf, [BODY, [PARTIAL], BODY])
    assert et.process_pdf(pdf, verbose=False)
    meta = json.loads((tmp_path / "scan.extraction.json").read_text())
    assert meta["ocr_mismatch_pages"] == [2]
    assert meta["visual_read_pages"] == [2]
    assert meta["ocr_check"] == {"status": "run", "image_pages": 3, "checked": 3, "failed": 0}


@needs_tools
def test_a_failed_sample_page_widens_the_check(tmp_path):
    pdf = tmp_path / "scan.pdf"
    _scan(pdf, [[PARTIAL]] * 9)
    assert et.process_pdf(pdf, verbose=False)
    meta = json.loads((tmp_path / "scan.extraction.json").read_text())
    assert meta["ocr_mismatch_pages"] == list(range(1, 10))


def test_missing_tesseract_is_recorded(tmp_path, monkeypatch):
    real = shutil.which
    monkeypatch.setattr(et.shutil, "which", lambda t: None if t == "tesseract" else real(t))
    r = et.ExtractionResult("test", [et._score_page(1, "\n".join(BODY))])
    et.check_image_pages([(tmp_path / "a.pdf", r)])
    assert r.ocr_check["status"] == "not run" and "tesseract" in r.ocr_check["reason"]
    assert r.visual_read_pages == []

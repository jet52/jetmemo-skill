"""Page markers in extracted text, and their removal before citation scanning.

Run: python3 -m pytest tests/  (or python3 tests/test_page_markers.py)
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skill" / "scripts"))

from extract_text import PAGE_MARKER_RE, ExtractionResult, PageScore  # noqa: E402
from verify_citations import scan_citations, strip_page_markers  # noqa: E402


def _result(*texts):
    pages = [PageScore(i, t, 8.0, len(t), 0.0) for i, t in enumerate(texts, 1)]
    return ExtractionResult("test", pages)


def test_each_page_opens_with_its_marker():
    r = _result("first page\n", "second page\n")
    assert r.marked_text == "[[page 1]]\nfirst page\n\n[[page 2]]\nsecond page\n"


def test_stripping_markers_restores_full_text():
    r = _result("alpha\nbeta", "", "gamma\n\n12\n", "delta")
    assert strip_page_markers(r.marked_text) == r.full_text
    assert PAGE_MARKER_RE.sub("", r.marked_text) == r.full_text


def test_marker_like_text_inside_a_line_is_kept():
    s = "see [[page 4]] of the exhibit\n"
    assert strip_page_markers(s) == s


def test_cite_split_across_a_marked_page_break_still_scans():
    body = "The district court relied on State v. Example, 2025 ND"
    r = _result(body, "127, \u00b6 9, for the standard.\n")
    marked = [e["normalized"] for e in scan_citations(r.marked_text)]
    assert "2025 ND 127" in marked
    assert marked == [e["normalized"] for e in scan_citations(r.full_text)]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)

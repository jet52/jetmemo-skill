#!/usr/bin/env python3
"""
extract_text - Try multiple PDF text extractors in priority order.

Extracts per-page, scores each page individually, and picks the best
extractor based on text-bearing pages. Pages with little or no text
(scanned exhibits, images) are flagged for visual read.

Writes the best extraction to <file>.txt. Exits 0 if usable text was
extracted, 1 if all extractors produced poor output (needs visual read).

pdftotext pages that poppler's layout analysis shatters into one flow per
word (a scanned transcript under an OCR layer) are read in stored order with
``pdftotext -raw`` instead, via reading_order.py beside this script. Without
that, such a page keeps its words but loses its phrases, and a quotation
search against it fails. The pages so read are listed in the sidecar JSON
as ``reordered_pages``.

A scanned page can carry a text layer that holds only part of what the page
says, and no count of characters shows it. So after extraction, a few image
pages of each PDF are read again with tesseract; where OCR confidently reads
many words the text layer lacks, the page is flagged for visual read, and the
rest of that PDF's image pages are checked too (see "OCR check" below). It
needs ``pdfimages``, ``pdftoppm``, and ``tesseract``; without them the sidecar
says the check did not run. OCR text is used only to compare, never written.

Usage:
    python3 extract_text.py <file>.pdf [<file2>.pdf ...]
    python3 extract_text.py --list-extractors
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

def _load_reading_order():
    """reading_order.py, vendored beside this script, or None.

    Loaded by path as a fallback so it is found even under ``python3 -I``,
    which leaves the script's own directory off sys.path. Without it,
    extraction falls back to plain pdftotext order.
    """
    try:
        import reading_order as mod
        return mod
    except ImportError:
        pass
    path = Path(__file__).resolve().parent / "reading_order.py"
    if not path.is_file():
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location("reading_order", path)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception:  # pragma: no cover - a damaged copy
        return None
    return mod


reading_order = _load_reading_order()

__version__ = "1.6.0"

# --- Quality thresholds ---
GOOD_WPL = 5.0  # words/line: stop immediately
MARGINAL_WPL = 3.0  # words/line: keep looking but stash as candidate
GARBLED_RATIO_MAX = 0.05  # max fraction of garbled characters
# Per-page: minimum chars to consider a page "text-bearing" vs "sparse"
PAGE_MIN_CHARS = 50


# --- PDF introspection helpers ---


def _pdf_page_count(pdf_path: Path) -> int:
    """Return page count using pypdf. Returns 0 on failure."""
    try:
        import pypdf

        return len(pypdf.PdfReader(str(pdf_path)).pages)
    except Exception:
        return 0


def _is_image_pdf(pdf_path: Path) -> bool:
    """Check whether a PDF is image-based (no font resources on any page).

    Samples up to 5 pages. If none have /Font in their /Resources,
    the PDF is almost certainly scanned images with no extractable text.
    """
    try:
        import pypdf

        reader = pypdf.PdfReader(str(pdf_path))
        sample = reader.pages[: min(5, len(reader.pages))]
        for page in sample:
            resources = page.get("/Resources")
            if resources and "/Font" in resources:
                return False
        return True
    except Exception:
        return False


# marker timeout budget. On Apple Silicon, surya's table model is not
# MPS-compatible and falls back to CPU (~25-30s/page measured). We budget a
# fixed model-load overhead plus a generous per-page rate, capped so a
# pathologically large image PDF falls back to visual read instead of blocking
# for the better part of an hour.
MARKER_BASE_OVERHEAD = 60   # seconds: model load + setup
MARKER_PER_PAGE = 40        # seconds/page (measured ~25-30; +margin)
MARKER_TIMEOUT_CAP = 1800   # 30 min ceiling (~43 pages); beyond this, prefer visual read


def _marker_timeout(page_count: int) -> int:
    """Per-page timeout (seconds) for marker, scaled to measured CPU OCR speed."""
    if page_count <= 0:
        return 300  # unknown page count: conservative default
    return min(MARKER_BASE_OVERHEAD + MARKER_PER_PAGE * page_count, MARKER_TIMEOUT_CAP)


# --- Page markers ---

# One line per page in the written .txt. verify_citations.py strips these
# before scanning (a marker between "2025 ND" and "127" would otherwise defeat
# jetcite's page-break rejoin), so keep the two definitions in step.
PAGE_MARKER_RE = re.compile(r"^\[\[page \d+\]\]\n", re.MULTILINE)


def page_marker(page_num: int) -> str:
    return f"[[page {page_num}]]"


# --- Per-page quality ---


@dataclass
class PageScore:
    page_num: int  # 1-indexed
    text: str
    words_per_line: float
    char_count: int
    garbled_ratio: float

    @property
    def is_sparse(self) -> bool:
        """Page has too little text to evaluate — likely scanned/image."""
        return self.char_count < PAGE_MIN_CHARS

    @property
    def is_good(self) -> bool:
        return (
            not self.is_sparse
            and self.words_per_line >= GOOD_WPL
            and self.garbled_ratio <= GARBLED_RATIO_MAX
        )

    @property
    def is_marginal(self) -> bool:
        return (
            not self.is_sparse
            and self.words_per_line >= MARGINAL_WPL
            and self.garbled_ratio <= GARBLED_RATIO_MAX
        )


@dataclass
class ExtractionResult:
    extractor: str
    pages: list[PageScore]
    # 1-indexed pages read in stored order (see reading_order.py).
    reordered_pages: list[int] = field(default_factory=list)
    # 1-indexed pages where OCR reads many words the text layer lacks.
    ocr_mismatch_pages: list[int] = field(default_factory=list)
    # What the OCR check did; written to the sidecar as is.
    ocr_check: dict = field(default_factory=lambda: {"status": "not run"})

    @property
    def text_pages(self) -> list[PageScore]:
        """Pages with enough text to score."""
        return [p for p in self.pages if not p.is_sparse]

    @property
    def sparse_pages(self) -> list[PageScore]:
        """Pages with little/no text (scanned, images)."""
        return [p for p in self.pages if p.is_sparse]

    @property
    def good_pages(self) -> list[PageScore]:
        return [p for p in self.pages if p.is_good]

    @property
    def poor_pages(self) -> list[PageScore]:
        """Text-bearing pages that scored poorly."""
        return [p for p in self.text_pages if not p.is_good and not p.is_marginal]

    @property
    def full_text(self) -> str:
        return "\n".join(p.text for p in self.pages)

    @property
    def marked_text(self) -> str:
        """Full text with a ``[[page N]]`` line opening each page.

        N is the 1-indexed PDF page, which is the page a record pinpoint
        (``R45:12``) names. Without the markers a reader of the .txt cannot
        tell where a page starts and has to guess every page pinpoint.
        Removing each marker line (see ``PAGE_MARKER_RE``) gives back
        ``full_text`` exactly, so citation scanning is unaffected.
        """
        return "\n".join(
            f"{page_marker(p.page_num)}\n{p.text}" for p in self.pages
        )

    @property
    def total_chars(self) -> int:
        return sum(p.char_count for p in self.pages)

    @property
    def avg_wpl(self) -> float:
        """Average words/line across text-bearing pages only."""
        tp = self.text_pages
        if not tp:
            return 0.0
        return sum(p.words_per_line for p in tp) / len(tp)

    @property
    def is_good(self) -> bool:
        """Good if most text-bearing pages are good."""
        tp = self.text_pages
        if not tp:
            return False
        good_frac = len(self.good_pages) / len(tp)
        return good_frac >= 0.7

    @property
    def is_marginal(self) -> bool:
        tp = self.text_pages
        if not tp:
            return False
        marginal_or_better = [p for p in tp if p.is_marginal or p.is_good]
        return len(marginal_or_better) / len(tp) >= 0.5

    @property
    def score(self) -> float:
        """Higher is better. Used to compare extractors."""
        tp = self.text_pages
        if not tp:
            return 0.0
        return sum(p.words_per_line for p in tp if p.is_good or p.is_marginal) / len(tp)

    @property
    def visual_read_pages(self) -> list[int]:
        """1-indexed page numbers that need visual read."""
        pages = []
        for p in self.pages:
            if (p.is_sparse or not p.is_marginal
                    or p.page_num in self.ocr_mismatch_pages):
                pages.append(p.page_num)
        return pages

    def visual_read_ranges(self) -> str:
        """Compact string like '31-40, 45' for visual read pages."""
        nums = self.visual_read_pages
        if not nums:
            return ""
        ranges = []
        start = nums[0]
        prev = nums[0]
        for n in nums[1:]:
            if n == prev + 1:
                prev = n
            else:
                ranges.append(f"{start}" if start == prev else f"{start}-{prev}")
                start = n
                prev = n
        ranges.append(f"{start}" if start == prev else f"{start}-{prev}")
        return ", ".join(ranges)


# --- Scoring helpers ---


def _compute_garbled_ratio(text: str) -> float:
    """Fraction of characters that are likely garbled/non-printable."""
    if not text:
        return 1.0
    garbled = 0
    total = 0
    for ch in text:
        if ch in ("\n", "\r", "\t", " "):
            continue
        total += 1
        cat = unicodedata.category(ch)
        # Cc=control, Co=private use, Cn=unassigned, Cs=surrogate
        if cat.startswith(("Cc", "Co", "Cn", "Cs")):
            garbled += 1
        elif ch == "\ufffd":
            garbled += 1
    return garbled / total if total > 0 else 1.0


def _compute_words_per_line(text: str) -> float:
    """Average words per non-empty line."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return 0.0
    total_words = sum(len(ln.split()) for ln in lines)
    return total_words / len(lines)


def _score_page(page_num: int, text: str) -> PageScore:
    return PageScore(
        page_num=page_num,
        text=text,
        words_per_line=_compute_words_per_line(text),
        char_count=len(text),
        garbled_ratio=_compute_garbled_ratio(text),
    )


# --- Extractors ---
# Each returns a list of per-page text strings, or None if unavailable.


def _extract_pdftotext(pdf_path: Path) -> list[str] | None:
    """Poppler pdftotext CLI, one string per page."""
    return _pdftotext_ordered(pdf_path)[0]


def _pdftotext_ordered(pdf_path: Path) -> tuple[list[str] | None, list[int]]:
    """(pages, reordered): pdftotext text, with the pages poppler shatters
    read in stored order. ``reordered`` lists those pages, 1-indexed."""
    if reading_order is None or not shutil.which("pdftotext"):
        return _pdftotext_plain(pdf_path), []
    got = reading_order.read_pages(pdf_path, timeout=120)
    if got is None:
        return None, []
    pages, reordered = got
    return (pages or None), reordered


def _pdftotext_plain(pdf_path: Path) -> list[str] | None:
    """Poppler pdftotext CLI. Split pages on form feed characters."""
    pdftotext = shutil.which("pdftotext")
    if not pdftotext:
        return None
    try:
        result = subprocess.run(
            [pdftotext, str(pdf_path), "-"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode == 0 and result.stdout:
            # pdftotext inserts \f between pages
            pages = result.stdout.split("\f")
            # Remove trailing empty element from final \f
            if pages and not pages[-1].strip():
                pages = pages[:-1]
            return pages if pages else None
    except (subprocess.TimeoutExpired, OSError):
        pass
    return None


def _extract_pypdf(pdf_path: Path) -> list[str] | None:
    """pypdf pure-Python extraction."""
    try:
        import pypdf
    except ImportError:
        return None
    try:
        reader = pypdf.PdfReader(str(pdf_path))
        pages = []
        for page in reader.pages:
            text = page.extract_text() or ""
            pages.append(text)
        return pages if pages else None
    except Exception:
        return None


def _extract_pymupdf(pdf_path: Path) -> list[str] | None:
    """PyMuPDF (fitz) extraction."""
    try:
        import fitz
    except ImportError:
        return None
    try:
        doc = fitz.open(str(pdf_path))
        pages = []
        for page in doc:
            text = page.get_text() or ""
            pages.append(text)
        doc.close()
        return pages if pages else None
    except Exception:
        return None


def _extract_pdfplumber(pdf_path: Path) -> list[str] | None:
    """pdfplumber extraction (optional dependency)."""
    try:
        import pdfplumber
    except ImportError:
        return None
    try:
        pages = []
        with pdfplumber.open(str(pdf_path)) as pdf:
            for page in pdf.pages:
                text = page.extract_text() or ""
                pages.append(text)
        return pages if pages else None
    except Exception:
        return None


def _extract_marker(pdf_path: Path, verbose: bool = True) -> list[str] | None:
    """marker_single CLI (slow, ML-based). Returns whole doc as single page.

    When verbose, marker's progress (tqdm bars + logs, which it writes to
    stderr) streams to the console so a multi-minute OCR run isn't a silent
    black box. stdout is suppressed; the extracted text is read from the
    output file, not stdout.
    """
    marker_bin = shutil.which("marker_single")
    if not marker_bin:
        return None
    timeout = _marker_timeout(_pdf_page_count(pdf_path))
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            result = subprocess.run(
                [
                    marker_bin,
                    str(pdf_path),
                    "--output_format",
                    "markdown",
                    "--disable_image_extraction",
                    "--output_dir",
                    tmpdir,
                ],
                stdout=subprocess.DEVNULL,
                stderr=None if verbose else subprocess.DEVNULL,
                timeout=timeout,
            )
            if result.returncode != 0:
                return None
            out_dir = Path(tmpdir)
            md_files = list(out_dir.rglob("*.md"))
            if md_files:
                text = md_files[0].read_text(encoding="utf-8")
                # marker doesn't provide per-page splits, return as one block
                return [text] if text else None
    except subprocess.TimeoutExpired:
        print(f"    marker timed out after {timeout}s")
    except OSError:
        pass
    return None


# --- OCR check: does the text layer hold what the page shows? ---
#
# OCR of every image page is too slow (about 2-3 s a page, and most pages of
# an e-filed record are images), so each PDF is sampled: its sparsest image
# pages, where a partial layer is likeliest, and a couple from the rest. A
# mismatch in the sample means the whole layer is suspect, and every image
# page of that PDF is then checked. A bad page the sample misses, in a PDF
# whose sampled pages are fine, stays unflagged. So does handwriting, which
# tesseract cannot read with confidence.

OCR_IMAGE_MIN_SQIN = 20.0   # image area that makes a page an "image page"
OCR_SAMPLE_SPARSE = 3       # sparsest image pages sampled per PDF
OCR_SAMPLE_SPREAD = 2       # further image pages, evenly spaced
OCR_MAX_PAGES = 300         # per PDF, once a sample page fails
OCR_MIN_CONF = 80.0         # tesseract word confidence that counts
OCR_MISSING_MIN = 20        # words OCR reads that the layer lacks...
OCR_MISSING_FRAC = 0.30     # ...and their share of the words OCR reads
_OCR_WORD_RE = re.compile(r"[a-z]{4,}")


def _image_pages(pdf_path: Path) -> list[int]:
    """1-indexed pages carrying images of OCR_IMAGE_MIN_SQIN or more in all."""
    try:
        out = subprocess.run(["pdfimages", "-list", str(pdf_path)],
                             capture_output=True, text=True, errors="replace",
                             timeout=120).stdout
    except (subprocess.TimeoutExpired, OSError):
        return []
    area: dict[int, float] = {}
    for line in out.splitlines()[2:]:
        # page num type width height color comp bpc enc interp obj ID x-ppi y-ppi
        c = line.split()
        try:
            if c[2] == "smask":
                continue
            sqin = int(c[3]) / float(c[12]) * int(c[4]) / float(c[13])
        except (ValueError, IndexError, ZeroDivisionError):
            continue
        area[int(c[0])] = area.get(int(c[0]), 0.0) + sqin
    return sorted(p for p, a in area.items() if a >= OCR_IMAGE_MIN_SQIN)


def _ocr_words(pdf_path: Path, page_num: int) -> list[str] | None:
    """Words tesseract reads with confidence on one page; None on failure."""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(
                ["pdftoppm", "-r", "200", "-gray", "-png", "-singlefile",
                 "-f", str(page_num), "-l", str(page_num), str(pdf_path), f"{tmp}/p"],
                capture_output=True, timeout=60, check=True)
            tsv = subprocess.run(
                ["tesseract", f"{tmp}/p.png", "-", "--psm", "3", "tsv"],
                capture_output=True, text=True, errors="replace", timeout=90, check=True,
                env={**os.environ, "OMP_THREAD_LIMIT": "1"}).stdout
    except (subprocess.SubprocessError, OSError):
        return None
    words: list[str] = []
    for line in tsv.splitlines()[1:]:
        c = line.split("\t")
        try:
            if len(c) == 12 and float(c[10]) >= OCR_MIN_CONF:
                words += _OCR_WORD_RE.findall(c[11].lower())
        except ValueError:
            continue
    return words


def layer_lacks(layer: str, ocr_words: list[str]) -> bool:
    """True when OCR reads many words that are nowhere in the text layer."""
    layer = layer.lower()
    have = set(_OCR_WORD_RE.findall(layer))
    # Letters only, so a word the layer split or hyphenated still counts.
    run = re.sub(r"[^a-z]", "", layer)
    missing = [w for w in ocr_words if w not in have and w not in run]
    return (len(missing) >= OCR_MISSING_MIN
            and len(missing) >= OCR_MISSING_FRAC * len(ocr_words))


def _ocr_sample(pages: list[PageScore]) -> list[PageScore]:
    by_size = sorted(pages, key=lambda p: p.char_count)
    sample, rest = by_size[:OCR_SAMPLE_SPARSE], by_size[OCR_SAMPLE_SPARSE:]
    rest.sort(key=lambda p: p.page_num)
    n = min(OCR_SAMPLE_SPREAD, len(rest))
    return sample + [rest[(2 * i + 1) * len(rest) // (2 * n)] for i in range(n)]


def check_image_pages(items: list[tuple[Path, ExtractionResult]]) -> None:
    """Run the OCR check on several extractions at once, recording the outcome
    on each result (``ocr_check``, ``ocr_mismatch_pages``)."""
    lacking = [t for t in ("pdfimages", "pdftoppm", "tesseract") if not shutil.which(t)]
    if lacking:
        for _, r in items:
            r.ocr_check = {"status": "not run", "reason": f"not installed: {', '.join(lacking)}"}
        return

    def one(job):
        i, page = job
        words = _ocr_words(items[i][0], page.page_num)
        return i, page.page_num, None if words is None else layer_lacks(page.text, words)

    seen: dict[int, dict[int, bool | None]] = {}
    with ThreadPoolExecutor(max(1, min(8, (os.cpu_count() or 2) - 1))) as pool:
        # A page already flagged needs no check; marker's output is itself OCR.
        found = list(pool.map(
            lambda it: [] if it[1].extractor == "marker" else _image_pages(it[0]), items))
        todo = {}
        for i, (_, r) in enumerate(items):
            flagged = set(r.visual_read_pages)
            todo[i] = [p for p in r.pages if p.page_num in set(found[i]) - flagged]
            seen[i] = {}
        for i, n, bad in pool.map(one, [(i, p) for i in todo for p in _ocr_sample(todo[i])]):
            seen[i][n] = bad
        more = [(i, p) for i in todo if any(seen[i].values())
                for p in [p for p in todo[i] if p.page_num not in seen[i]][:OCR_MAX_PAGES]]
        for i, n, bad in pool.map(one, more):
            seen[i][n] = bad

    for i, (_, r) in enumerate(items):
        r.ocr_mismatch_pages = sorted(n for n, bad in seen[i].items() if bad)
        r.ocr_check = {
            "status": "run",
            "image_pages": len(todo[i]),
            "checked": sum(b is not None for b in seen[i].values()),
            "failed": sum(b is None for b in seen[i].values()),
        }


# Ordered extraction pipeline
EXTRACTORS = [
    ("pdftotext", _extract_pdftotext),
    ("pypdf", _extract_pypdf),
    ("PyMuPDF", _extract_pymupdf),
    ("pdfplumber", _extract_pdfplumber),
    ("marker", _extract_marker),
]


def list_extractors() -> list[tuple[str, bool]]:
    """Return list of (name, available) for all extractors."""
    availability = []
    for name, _ in EXTRACTORS:
        if name == "pdftotext":
            available = shutil.which("pdftotext") is not None
        elif name == "pypdf":
            try:
                import pypdf  # noqa: F401
                available = True
            except ImportError:
                available = False
        elif name == "PyMuPDF":
            try:
                import fitz  # noqa: F401
                available = True
            except ImportError:
                available = False
        elif name == "pdfplumber":
            try:
                import pdfplumber  # noqa: F401
                available = True
            except ImportError:
                available = False
        elif name == "marker":
            available = shutil.which("marker_single") is not None
        else:
            available = False
        availability.append((name, available))
    return availability


def extract_pdf(
    pdf_path: Path, verbose: bool = True
) -> tuple[ExtractionResult | None, bool]:
    """Try extractors in priority order.

    Returns (best_result_or_None, is_image_pdf).
    """
    image_pdf = _is_image_pdf(pdf_path)

    if image_pdf:
        page_count = _pdf_page_count(pdf_path)
        timeout = _marker_timeout(page_count)
        if verbose:
            print(
                f"  Image-based PDF detected ({page_count} pages) "
                f"— skipping text extractors, starting OCR "
                f"(timeout {timeout}s)"
            )
        # Only try marker for image-based PDFs
        page_texts = _extract_marker(pdf_path, verbose=verbose)
        if page_texts is None:
            if verbose:
                print("  marker unavailable or failed — needs visual read")
            return None, True
        pages = [_score_page(i + 1, text) for i, text in enumerate(page_texts)]
        result = ExtractionResult(extractor="marker", pages=pages)
        if verbose:
            _print_result_summary(result)
        return result, True

    best: ExtractionResult | None = None

    for name, func in EXTRACTORS:
        if verbose:
            # marker streams progress to stderr; start it on its own line.
            end = "\n" if name == "marker" else " "
            print(f"  Trying {name}...", end=end, flush=True)

        reordered: list[int] = []
        if name == "marker":
            page_texts = func(pdf_path, verbose=verbose)
        elif name == "pdftotext":
            page_texts, reordered = _pdftotext_ordered(pdf_path)
        else:
            page_texts = func(pdf_path)

        if page_texts is None:
            if verbose:
                print("not available" if name != "marker" else "skipped/failed")
            continue

        pages = [_score_page(i + 1, text) for i, text in enumerate(page_texts)]
        result = ExtractionResult(extractor=name, pages=pages,
                                  reordered_pages=reordered)

        if verbose:
            _print_result_summary(result)

        if result.is_good:
            return result, False

        if result.is_marginal and (best is None or result.score > best.score):
            best = result

    return best, False


def _print_result_summary(result: ExtractionResult) -> None:
    """Print a one-line quality summary for an extraction result."""
    n_text = len(result.text_pages)
    n_good = len(result.good_pages)
    n_sparse = len(result.sparse_pages)
    n_poor = len(result.poor_pages)
    status = "good" if result.is_good else ("marginal" if result.is_marginal else "poor")
    parts = [f"{result.avg_wpl:.1f} avg words/line"]
    parts.append(f"{len(result.pages)} pages ({n_text} text, {n_sparse} sparse)")
    if n_text:
        parts.append(f"{n_good}/{n_text} good")
    if n_poor:
        parts.append(f"{n_poor} poor")
    print(f"{', '.join(parts)} — {status}")


def _write_meta(pdf_path: Path, result: ExtractionResult, image_pdf: bool,
                page_markers: bool) -> None:
    """Sidecar JSON with per-page quality info for the orchestrator."""
    meta = {
        "extractor": result.extractor,
        "total_pages": len(result.pages),
        "text_pages": len(result.text_pages),
        "sparse_pages": len(result.sparse_pages),
        "avg_words_per_line": round(result.avg_wpl, 1),
        "quality": "good" if result.is_good else "marginal",
        "image_pdf": image_pdf,
        "page_markers": page_markers,
        "visual_read_pages": result.visual_read_pages,
        "visual_read_ranges": result.visual_read_ranges(),
        "reordered_pages": result.reordered_pages,
        "ocr_mismatch_pages": result.ocr_mismatch_pages,
        "ocr_check": result.ocr_check,
    }
    pdf_path.with_suffix(".extraction.json").write_text(
        json.dumps(meta, indent=2) + "\n", encoding="utf-8")


def process_pdf(pdf_path: Path, verbose: bool = True,
                page_markers: bool = True, ocr_check: bool = True) -> bool:
    """Extract text from a PDF. Returns True if usable text was produced."""
    got = _extract_and_write(pdf_path, verbose, page_markers)
    if got is None:
        return False
    if ocr_check:
        _check_and_record([(pdf_path, *got)], verbose, page_markers)
    return True


def _check_and_record(done: list[tuple[Path, ExtractionResult, bool]],
                      verbose: bool, page_markers: bool) -> None:
    """OCR check over finished extractions, then rewrite their sidecars."""
    check_image_pages([(p, r) for p, r, _ in done])
    for pdf_path, result, image_pdf in done:
        _write_meta(pdf_path, result, image_pdf, page_markers)
    if not verbose or not done:
        return
    first = done[0][1].ocr_check
    if first["status"] != "run":
        print(f"\nOCR check not run ({first.get('reason', '')}): a scanned page whose "
              "text layer is incomplete will not be flagged.")
        return
    print(f"\nOCR check: {sum(r.ocr_check['checked'] for _, r, _ in done)} image pages "
          f"checked in {len(done)} PDFs")
    for pdf_path, r, _ in done:
        if r.ocr_mismatch_pages:
            print(f"  {pdf_path.name}: text layer incomplete on "
                  f"{len(r.ocr_mismatch_pages)} pages. "
                  f"Visual read needed for pages: {r.visual_read_ranges()}")
        if r.ocr_check["failed"]:
            print(f"  {pdf_path.name}: OCR failed on {r.ocr_check['failed']} pages (not checked)")


def _extract_and_write(pdf_path: Path, verbose: bool, page_markers: bool
                       ) -> tuple[ExtractionResult, bool] | None:
    """Write the .txt and a first sidecar. None if nothing usable came out."""
    txt_path = pdf_path.with_suffix(".txt")

    if verbose:
        print(f"\n{pdf_path.name}:")

    result, image_pdf = extract_pdf(pdf_path, verbose=verbose)

    if result is None:
        if verbose:
            print(f"  All extractors failed — needs visual read")
        return None

    txt_path.write_text(
        result.marked_text if page_markers else result.full_text,
        encoding="utf-8",
    )

    if verbose:
        label = "good" if result.is_good else "marginal (best available)"
        print(f"  Winner: {result.extractor} — {result.avg_wpl:.1f} avg words/line — {label}")

        vr = result.visual_read_ranges()
        if vr:
            print(f"  Visual read needed for pages: {vr}")

        if result.reordered_pages and reading_order is not None:
            print(f"  Read in stored order (layout analysis shattered them): "
                  f"pages {reading_order.page_ranges(result.reordered_pages)}")

        print(f"  Wrote {txt_path.name}")

    # Written now, before the OCR check, so a run cut short still leaves it.
    _write_meta(pdf_path, result, image_pdf, page_markers)

    return result, image_pdf


def main():
    parser = argparse.ArgumentParser(
        description="Extract text from PDFs using the best available method."
    )
    parser.add_argument("pdfs", nargs="*", type=Path, help="PDF files to extract")
    parser.add_argument(
        "--list-extractors",
        action="store_true",
        help="Show available extractors and exit",
    )
    parser.add_argument(
        "--quiet", "-q", action="store_true", help="Suppress progress output"
    )
    parser.add_argument(
        "--no-page-markers",
        action="store_true",
        help="Write the .txt without the [[page N]] line that opens each page",
    )
    parser.add_argument(
        "--no-ocr-check",
        action="store_true",
        help="Skip the OCR comparison that flags incomplete text layers",
    )
    args = parser.parse_args()

    if args.list_extractors:
        print("Available PDF text extractors (in priority order):")
        for name, available in list_extractors():
            status = "available" if available else "not installed"
            print(f"  {name}: {status}")
        sys.exit(0)

    if not args.pdfs:
        parser.error("No PDF files specified")

    verbose = not args.quiet
    any_failed = False
    done = []

    for pdf_path in args.pdfs:
        if not pdf_path.exists():
            print(f"Error: {pdf_path} not found", file=sys.stderr)
            any_failed = True
            continue
        if not pdf_path.suffix.lower() == ".pdf":
            print(f"Warning: {pdf_path} does not have .pdf extension", file=sys.stderr)

        got = _extract_and_write(pdf_path, verbose, not args.no_page_markers)
        if got is None:
            any_failed = True
        else:
            done.append((pdf_path, *got))

    if done and not args.no_ocr_check:
        _check_and_record(done, verbose, not args.no_page_markers)

    sys.exit(1 if any_failed else 0)


if __name__ == "__main__":
    main()

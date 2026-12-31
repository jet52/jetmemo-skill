#!/usr/bin/env python3
"""Check a memo's record and brief quotations against the pages they cite.

For every quotation in the memo that is tied to a record cite (``R45:12:¶15``)
or a brief cite (``At. Br. 14, ¶ 33``), this asks one question a script can
answer: do these words appear on that page? It also checks that every record
cite names an item that exists and a page that item has.

It does NOT judge whether a quotation is fair, complete, or supports the point
it is cited for. A true quotation with its first four words cut off passes.
Quotations of cases and statutes are counted and skipped; ndlaw checks those.

Source text comes from ``<item>.txt`` beside each PDF when it has the
``[[page N]]`` markers extract_text.py writes; otherwise from pdftotext, kept in
memory (nothing is written to the case folder).

Usage:
    check_quotes.py MEMO.md --case-dir DIR [--json] [--all] [--min-words 3]

Verdicts
    ok           on the cited page (or running onto the next or previous one)
    loose        not on the page cited nearest, but on one cited elsewhere in the
                 paragraph: a misplaced or wrong pinpoint, or the script tied the
                 quotation to the wrong cite
    near         almost the same words on the cited page: a misquotation or OCR
    wrong-page   in the cited document, on another page
    wrong-item   in a different record item or brief
    not-found    nowhere in the record or briefs searched
    unreadable   the cited page has little or no text; look at the page image
    authority?   no match, but a case, rule, or statute is named beside it, so it
                 is probably that text (listed last; not counted as a problem)
    no-such-item, no-such-page   the cite itself fails

Exit status: 0 no problems, 1 problems found, 2 could not run.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

__version__ = "0.1.0"

MARKER = re.compile(r"^\[\[page (\d+)\]\]\s*$", re.M)
LINK = re.compile(r"\[([^\[\]]*)\]\((?:[^()\s]|\([^()]*\))*\)")
RANGE = r"\d+(?:\s*[–—-]\s*\d+)?"
# R12:27:6–29:19 is transcript page 27 line 6 through page 29 line 19.
LINES = r"(?P<p1>\d+):\d+(?:\s*[–—-]\s*(?:(?P<p2>\d+):)?\d+)?(?![\d:])"
RECORD = re.compile(
    rf"(?<![\w.])R\.?\s?(?P<item>\d+)(?::(?:{LINES}|(?P<pages>{RANGE}(?:,\s?:?{RANGE}(?!\s?[A-Z]))*)))?"
    rf"(?::?\s?¶{{1,2}}\s?(?P<paras>{RANGE}(?:,\s?{RANGE})*))?(?![\w])")
BRIEF = re.compile(
    r"(?P<side>At|Ae|Apt|Ape|Appellants?|Appellees?)\.?(?:['’]s?)?\s(?P<reply>Reply\s)?Br\.?"
    rf"(?:\s\([^)]*\))?(?:\sat)?\s(?P<pages>{RANGE}(?:,\s?{RANGE}(?!\s?¶))*)?", re.I)
# "At. Br. 22, ¶ 49; 25, ¶ 54" -- a second page of the same brief
BRIEF_MORE = re.compile(rf"\s*(?:,\s*¶¶?\s?{RANGE}(?:,\s?{RANGE})*)?\s*;\s(?P<pages>{RANGE})(?=,\s¶)")
AUTHORITY = re.compile(
    r"\b\d{4} ND (?:App )?\d+|\b\d+ (?:N\.W\.|U\.S\.|S\. ?Ct\.|F\.|P\.|A\.|S\.[EW]\.|So\.|N\.E\.|Cal\.|N\.Y\.)"
    r"|N\.D\.(?:C\.C|R\.|A\.C|\s?Const)|U\.S\.C\.|C\.F\.R\.|Fed\. R\.|\d{4}-Ohio-|\bId\.|\*[^*]{3,80}\*,? (?:at |¶)")
QUOTE = re.compile(r"\"([^\"\n]+)\"|“([^”\n]+)”")
STOP_SECTIONS = ("CITATION VERIFICATION", "MEMO AUDIT", "CONCLUSION")
BLANK_PAGE_CHARS = 40
NEAR = 0.8                       # share of letters matching for a "near" verdict


@dataclass
class Doc:
    key: str                       # "R45", "At. Br.", "Ae. Br."
    path: str
    pages: dict[int, str] = field(default_factory=dict)      # raw text
    flat: dict[int, str] = field(default_factory=dict)       # letters and digits only
    bare: dict[int, str] = field(default_factory=dict)       # flat, less stray line numbers
    offset: int = 0                # PDF page = printed page + offset (briefs)
    marked: bool = False


@dataclass
class Finding:
    verdict: str
    paragraph: str
    quote: str
    cite: str
    note: str = ""


# ---------------------------------------------------------------- text

def flatten(s: str) -> str:
    """Letters and digits only, lower case. Survives hyphenation, line breaks,
    curly quotes, and bracketed letters ("[t]he")."""
    s = (s.replace("ﬁ", "fi").replace("ﬂ", "fl"))
    return re.sub(r"[^a-z0-9]", "", s.lower())


def clean_page(text: str) -> str:
    """Drop transcript line numbers and page-number lines, which fall inside
    quotations that run from one line or page to the next."""
    lines = text.splitlines()
    lead = [m.group(1) for ln in lines if (m := re.match(r"\s*(\d{1,2})(?:\s|$)", ln))]
    if len(set(lead)) >= 12 and lead.count("1") <= 3:
        lines = [re.sub(r"^\s*\d{1,2}(?=\s|$)", "", ln) for ln in lines]
    return "\n".join(ln for ln in lines if not re.fullmatch(r"\s*(?:Page\s*)?-?\s?\d{1,3}\s?-?(?:\sof\s\d+)?\s*", ln))


def fragments(quote: str) -> list[str]:
    """A quotation split where the writer cut or changed it."""
    parts = re.split(r"\.\s?\.\s?\.(?:\s?\.)?|…|\[[^\]]{3,}\]|\[\s?\]", quote)
    return [p.strip() for p in parts if len(p.split()) >= 2] or [quote]


def read_pages(pdf: Path) -> tuple[dict[int, str], bool]:
    txt = pdf.with_suffix(".txt")
    if txt.exists():
        body = txt.read_text(errors="replace")
        bits = MARKER.split(body)
        if len(bits) > 1:
            return {int(n): t for n, t in zip(bits[1::2], bits[2::2])}, True
    try:
        out = subprocess.run(["pdftotext", "-layout", str(pdf), "-"],
                             capture_output=True, timeout=180).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        return {}, False
    pages = out.split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    return dict(enumerate(pages, 1)), False


def printed_offset(pages: dict[int, str]) -> int:
    """How far the PDF page runs ahead of the number printed on the page."""
    votes: Counter[int] = Counter()
    for n, t in pages.items():
        lines = [x.strip() for x in t.splitlines() if x.strip()]
        for ln in set(lines[:2] + lines[-3:]):
            m = re.fullmatch(r"(?:Page\s)?-?\s?(\d{1,3})\s?-?(?:\sof\s\d+)?", ln)
            if m:
                votes[n - int(m.group(1))] += 1
    if not votes:
        return 0
    off, count = votes.most_common(1)[0]
    return off if count >= max(3, len(pages) // 4) else 0


def load(case_dir: Path, named: dict[str, str] | None = None) -> list[Doc]:
    """Record items (R<n> - *.pdf) and briefs anywhere under the case folder.
    ``named`` gives files whose names do not say what they are: {"At. Br.": "x.pdf"}."""
    skip = re.compile(r"\.(?:old|partial)-|/\.(?!jetprep)|_pdfs/")
    jobs: list[tuple[str, Path]] = []
    seen: set[tuple[str, str]] = set()
    for key, file in (named or {}).items():
        jobs.append((key, case_dir / file))
        seen.add((key, Path(file).name))
    taken = {Path(f).name for f in (named or {}).values()}
    for pdf in sorted(case_dir.rglob("*.pdf")):
        if skip.search(str(pdf.relative_to(case_dir))):
            continue
        name = pdf.name
        if name in taken:
            continue
        m = re.match(r"R(\d+) - ", name)
        if m:
            key = f"R{m.group(1)}"
        elif re.search(r"Reply[-_ ]?Br", name):
            key = "At. Reply Br."
        elif re.search(r"(?:Apt|Appellant'?s?)[-_ ]Br", name):
            key = "At. Br."
        elif re.search(r"(?:Ape|Appellee'?s?)[-_ ](?:Cross[-_ ]Apt[-_ ])?Br", name):
            key = "Ae. Br."
        else:
            continue
        if (key, name) in seen:          # the same brief again in ndsc-docket/
            continue
        seen.add((key, name))
        jobs.append((key, pdf))

    def one(job: tuple[str, Path]) -> Doc:
        key, pdf = job
        pages, marked = read_pages(pdf)
        plain = {n: clean_page(t) for n, t in pages.items()}
        d = Doc(key, str(pdf), plain, {n: flatten(t) for n, t in plain.items()}, marked=marked,
                bare={n: flatten(re.sub(r"(?<![\w.,$])\d{1,2}(?![\w.,%])", " ", t)) for n, t in plain.items()})
        if not key.startswith("R"):
            d.offset = printed_offset(pages)
        return d

    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(one, jobs))


# ---------------------------------------------------------------- memo

def numbers(spec: str | None) -> list[int]:
    out: list[int] = []
    for part in re.split(r",\s?", spec or ""):
        m = re.match(r":?(\d+)(?:\s*[–—-]\s*(\d+))?", part)
        if not m:
            continue
        a = int(m.group(1))
        b = int(m.group(2) or a)
        if b < a:                                  # "103–07"
            s = m.group(1)
            b = int(s[: len(s) - len(m.group(2))] + m.group(2))
        out += range(a, min(b, a + 2000) + 1)
    return out


@dataclass
class Cite:
    start: int
    end: int
    kind: str                      # record, brief, authority
    key: str = ""
    pages: tuple[int, ...] = ()
    text: str = ""


def cites_in(s: str) -> list[Cite]:
    def pages_of(m: re.Match) -> tuple[int, ...]:
        if m["p1"]:
            return tuple(numbers(f"{m['p1']}-{m['p2']}" if m["p2"] else m["p1"]))
        return tuple(numbers(m["pages"]))

    out = [Cite(m.start(), m.end(), "record", f"R{m['item']}", pages_of(m), m.group())
           for m in RECORD.finditer(s)]
    for m in BRIEF.finditer(s):
        side = "At." if m["side"].lower().startswith(("at", "apt", "appellant")) else "Ae."
        key = f"{side} {'Reply ' if m['reply'] else ''}Br."
        pages, end = numbers(m["pages"]), m.end()
        while more := BRIEF_MORE.match(s, end):
            pages += numbers(more["pages"])
            end = more.end()
        out.append(Cite(m.start(), end, "brief", key, tuple(pages), s[m.start():end].strip()))
    out += [Cite(m.start(), m.end(), "authority", text=m.group()) for m in AUTHORITY.finditer(s)]
    return sorted(out, key=lambda c: c.start)


def paragraphs(memo: str) -> list[tuple[str, str]]:
    """(label, text) for each line of the memo body, links reduced to their text."""
    out, label = [], "head"
    for line in memo.splitlines():
        if line.startswith("#"):
            if any(h in line.upper() for h in STOP_SECTIONS[:2]):
                break
            continue
        m = re.match(r"\s*\[?¶\s?(\d+)\]?", line)
        if m:
            label = f"¶{m.group(1)}"
            line = line[m.end():]
        if line.strip():
            out.append((label, LINK.sub(r"\1", line).replace("**", "")))
    return out


SENTENCE_END = re.compile(r"(?:[a-z]{3}|\d|[)\]\"”])[.?!][\"”’)]*\s+(?=[A-Z\"“*\[(])|[a-z]{3}[.?!][\"”]\s")


def near_authority(text: str, start: int, end: int) -> bool:
    """Is a case, statute, or rule named in this sentence or either neighbour?"""
    cut = [0] + [m.end() for m in SENTENCE_END.finditer(text)] + [len(text)]
    i = max(k for k, x in enumerate(cut) if x <= start)
    j = min((k for k, x in enumerate(cut) if x >= end), default=len(cut) - 1)
    span = text[cut[max(0, i - 1)]: cut[min(len(cut) - 1, j + 1)]]
    return bool(AUTHORITY.search(span) or re.search(r"§|\bRules? \d|\bstatut|\*[A-Z][^*]+\*", span))


def attribute(text: str, start: int, end: int, cites: list[Cite]) -> list[Cite]:
    """The cite (or string of cites in one parenthetical) a quotation belongs to.

    First choice is the next cite after it in the same sentence, or a cite
    sentence right behind it. Failing that, the last cite before it in its own
    sentence; then the next cite; then the previous one."""
    after = [c for c in cites if c.start >= end]
    before = [c for c in cites if c.end <= start]
    cut = [m.end() for m in SENTENCE_END.finditer(text)]
    s0 = max((x for x in cut if x <= start), default=0)
    s1 = min((x for x in cut if x > end - 1), default=len(text))
    pick = None
    if after and (after[0].start < s1 or after[0].start - s1 < 60 and "authority" == after[0].kind):
        pick = after[0]
    elif before and before[-1].start >= s0:
        pick = before[-1]
    elif after:
        pick = after[0]
    elif before:
        pick = before[-1]
    if pick is None:
        return []
    group = [pick]
    if pick in after:
        for c in after[1:]:
            if re.fullmatch(r"[\s;,.¶\d–—-]*(?:see also|and|see)?\s*", text[group[-1].end:c.start], re.I):
                group.append(c)
            else:
                break
    return group


# ---------------------------------------------------------------- matching

def spread(doc: Doc, pages: tuple[int, ...]) -> list[int]:
    return [p + doc.offset for p in pages]


def on_pages(doc: Doc, frag: str, pages: list[int]) -> bool:
    """On the cited pages, or running across the edge onto a neighbour."""
    if not frag:
        return False
    if any(frag in doc.flat.get(p, "") for p in pages):
        return True
    # A line number the layout left mid-sentence. The quotation keeps its own
    # numbers, so a changed figure still fails.
    if any(frag in doc.bare.get(p, "") for p in pages):
        return True
    keep = len(frag) - 1        # too little of the neighbour to hold the whole quotation
    if keep < 1:
        return False
    for p in pages:
        here = doc.flat.get(p, "")
        for here_ in {here, re.sub(r"\d{1,3}$", "", here)}:                 # printed page number
            if frag in here_ + re.sub(r"^\d{1,3}", "", doc.flat.get(p + 1, ""))[:keep]:
                return True
        if frag in re.sub(r"\d{1,3}$", "", doc.flat.get(p - 1, ""))[-keep:] + re.sub(r"^\d{1,3}", "", here):
            return True
    return False


def nearest(frag: str, doc: Doc, pages: list[int]) -> tuple[float, str]:
    """Best near match for the fragment on these pages: (ratio, source text)."""
    best, text = 0.0, ""
    for p in pages:
        hay = doc.flat.get(p, "")
        if not hay:
            continue
        block = SequenceMatcher(None, hay, frag, autojunk=False).find_longest_match(0, len(hay), 0, len(frag))
        if block.size < 6:
            continue
        a = max(0, block.a - block.b)
        window = hay[a: a + len(frag)]
        ratio = SequenceMatcher(None, window, frag, autojunk=False).ratio()
        if ratio > best:
            best, text = ratio, f"p. {p}: {raw_near(doc.pages[p], window)}"
    return best, text


def raw_near(page: str, window: str) -> str:
    """The page's own words around a flattened window."""
    idx = [i for i, ch in enumerate(page) if flatten(ch)]
    pos = "".join(flatten(page[i]) for i in idx).find(window)
    if pos < 0:
        return ""
    return " ".join(page[idx[pos]: idx[min(pos + len(window), len(idx)) - 1] + 1].split())


def judge(quote: str, cites: list[Cite], group: list[Cite], docs: list[Doc]) -> tuple[str, str, str]:
    frags = [f for f in (flatten(x) for x in fragments(quote)) if f]
    by = lambda c: [d for d in docs if d.key == c.key]                       # noqa: E731

    def hit(c: Cite) -> bool:
        for d in by(c):
            pages = spread(d, c.pages) if c.pages else list(d.flat)
            if all(on_pages(d, f, pages) for f in frags):
                return True
        return False

    group = [c for c in group if c.kind != "authority"]
    first = group[0]
    for c in group:
        if hit(c):
            return "ok", c.text, ""
    for c in cites:
        if c not in group and c.kind != "authority" and hit(c):
            return "loose", c.text, f"nearest cite is {first.text}"
    own = by(first)
    if not own:
        return "not-found", first.text, f"{first.key} is not in the case folder"
    best, near_text, near_cite = 0.0, "", first
    for c in group:
        for d in by(c):
            pages = spread(d, c.pages) if c.pages else list(d.flat)
            missing = [f for f in frags if not on_pages(d, f, pages)]
            got = [nearest(f, d, pages) for f in missing]
            if got and min(got)[0] > best:          # every missing piece must be close
                (best, near_text), near_cite = min(got), c
    if best >= NEAR:
        return "near", near_cite.text, near_text
    for d in own:
        where = [n for n in d.flat if all(on_pages(d, f, [n]) for f in frags)]
        if where:
            return "wrong-page", first.text, "found on p. " + ", ".join(str(n - d.offset) for n in where[:4])
    if all(len(d.flat.get(p, "")) < BLANK_PAGE_CHARS for d in own for p in spread(d, first.pages)) and first.pages:
        return "unreadable", first.text, "cited page has almost no text"
    if sum(map(len, frags)) >= 18:
        other = sorted({d.key + f":{n - d.offset}" for d in docs if d not in own for n, t in d.flat.items()
                        if all(f in t for f in frags)})
        if other:
            return "wrong-item", first.text, "found in " + ", ".join(other[:5])
    return "not-found", first.text, near_text and f"closest ({best:.0%}) {near_text}"


def check(memo: str, docs: list[Doc], min_words: int = 3) -> tuple[list[Finding], dict]:
    found: list[Finding] = []
    stats: Counter[str] = Counter()
    have = {}
    for d in docs:
        have[d.key] = max(have.get(d.key, 0), max(d.pages, default=0))
    for label, text in paragraphs(memo):
        cites = cites_in(text)
        for c in cites:
            if c.kind != "record":
                continue
            stats["record cites"] += 1
            if c.key not in have:
                found.append(Finding("no-such-item", label, "", c.text, "not in the case folder"))
            elif c.pages and max(c.pages) > have[c.key]:
                found.append(Finding("no-such-page", label, "", c.text, f"{c.key} has {have[c.key]} pages"))
        for m in QUOTE.finditer(text):
            quote = (m.group(1) or m.group(2)).strip()
            if len(quote.split()) < min_words:
                stats["short quotes skipped"] += 1
                continue
            inside = [c for c in cites if c.end <= m.start() or c.start >= m.end()]
            group = attribute(text, m.start(), m.end(), inside)
            if not group:
                stats["uncited quotes skipped"] += 1
                continue
            if group[0].kind == "authority":
                stats["authority quotes skipped"] += 1
                continue
            verdict, cite, note = judge(quote, inside, group, docs)
            if verdict not in ("ok", "loose") and near_authority(text, m.start(), m.end()):
                # Rule or case text beside a record cite, most likely. Counted, and
                # listed last, but not counted as a problem.
                stats["probably authority, skipped"] += 1
                found.append(Finding("authority?", label, quote, cite, f"{verdict}: {note}"))
                continue
            stats["quotes checked"] += 1
            stats[verdict] += 1
            found.append(Finding(verdict, label, quote, cite, note))
    return found, dict(stats)


PROBLEMS = ("no-such-item", "no-such-page", "not-found", "wrong-item", "wrong-page", "near", "unreadable", "loose")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check memo quotations against the pages they cite.")
    ap.add_argument("memo", type=Path)
    ap.add_argument("--case-dir", type=Path, help="folder with the briefs and record (default: the memo's)")
    ap.add_argument("--min-words", type=int, default=3, help="ignore shorter quotations (default 3)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--all", action="store_true", help="list quotations that passed, too")
    a = ap.parse_args(argv)
    case_dir = a.case_dir or a.memo.parent
    if not a.memo.is_file() or not case_dir.is_dir():
        print("check_quotes: memo or case folder not found", file=sys.stderr)
        return 2
    docs = load(case_dir)
    if not docs:
        print(f"check_quotes: no record items or briefs under {case_dir}", file=sys.stderr)
        return 2
    found, stats = check(a.memo.read_text(errors="replace"), docs, a.min_words)
    bad = [f for f in found if f.verdict in PROBLEMS]
    shown = bad + [f for f in found if f.verdict == "authority?"]
    if a.json:
        print(json.dumps({"version": __version__, "stats": stats,
                          "findings": [asdict(f) for f in (found if a.all else shown)]}, indent=1, ensure_ascii=False))
    else:
        for f in sorted(found if a.all else shown, key=lambda f: (PROBLEMS + ("authority?", "ok")).index(f.verdict)):
            print(f"{f.verdict:<12} {f.paragraph:<5} {f.cite}")
            if f.quote:
                print(f"    memo:   {f.quote[:200]}")
            if f.note:
                print(f"    source: {f.note[:260]}")
        print("\n" + " | ".join(f"{k}: {v}" for k, v in stats.items()))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

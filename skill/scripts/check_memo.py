#!/usr/bin/env python3
"""Check a finished memo for unfinished work, malformed cites, misquotation, and length.

Four things a script can see:
  unfinished   the memo tells its reader that something was not checked, or
               carries a [verify] or [review] mark, in its body
  malformed    a record cite whose ¶ is followed by something other than a
               number ("R45:2:¶all")
  long         the body would print at more than about 18 pages, and the memo
               has no "> **Length.**" line giving the reason
  quotations   check_quotes.py: are the quoted words on the page cited?

It does not judge whether a quotation is fair or a statement is right.

Usage:
    check_memo.py MEMO.md [--case-dir DIR]

Exit status: 0 no problems, 1 problems found, 2 could not run.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import check_quotes as cq

UNFINISHED = re.compile(
    r"\[(?:verify|review)\b[^\]]*\]|[^.\n]*\bnot (?:been )?(?:independently )?(?:(?:checked|opened)\b(?! by| at)|"
    r"(?:read|reviewed|examined|confirmed|verified) (?:for|in) this memo)[^.\n]*", re.I)
# Limits the memo is required to state, and things that cannot be read.
STATED = re.compile(r"not (?:in|among) the (?:materials|record|case folder)|not provided|Supreme Court docket was not checked|"
                    r"scanned pages were not checked", re.I)
MALFORMED = re.compile(r"(?<![\w.])R\d+(?::[\d,–-]+)?:¶{1,2}(?!\s?[\d¶])[^\s\]);,]*")

WORDS_PER_PAGE = 330                # measured on memos in the Court's template, tables and headings included
MOST_PAGES = 18


def pages(memo: str) -> tuple[int, int]:
    """Words in the body (links as their text), and about how many pages they print at."""
    body = cq.LINK.sub(r"\1", re.split(r"(?m)^## CITATION VERIFICATION", memo)[0])
    n = sum(any(ch.isalnum() for ch in w) for w in body.split())
    return n, round(n / WORDS_PER_PAGE)


def unfinished(memo: str) -> list[tuple[str, str]]:
    return [(label, " ".join(m.group(0).split())[:160]) for label, text in cq.paragraphs(memo)
            for m in UNFINISHED.finditer(text) if not STATED.search(m.group(0))]


def malformed(memo: str) -> list[tuple[str, str]]:
    return [(label, m.group(0)) for label, text in cq.paragraphs(memo) for m in MALFORMED.finditer(text)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check a memo for unfinished work, malformed cites, and misquotation.")
    ap.add_argument("memo", type=Path)
    ap.add_argument("--case-dir", type=Path, help="folder with the briefs and record (default: the memo's)")
    a = ap.parse_args(argv)
    if not a.memo.is_file():
        print("check_memo: memo not found", file=sys.stderr)
        return 2
    memo = a.memo.read_text(errors="replace")
    bad = [("unfinished", *x) for x in unfinished(memo)] + [("malformed", *x) for x in malformed(memo)]
    words, about = pages(memo)
    if about > MOST_PAGES and not re.search(r"(?m)^> \*\*Length\.\*\*", memo):
        bad.append(("long", "", f"{words} words, about {about} pages; the most is {MOST_PAGES}, about {MOST_PAGES * WORDS_PER_PAGE} words"))
    for what, label, text in bad:
        print(f"{what:<12} {label:<5} {text}")
    code = cq.main([str(a.memo), *(["--case-dir", str(a.case_dir)] if a.case_dir else [])])
    print(f"body: {words} words, about {about} pages")
    return code if code == 2 else int(bool(bad) or code == 1)


if __name__ == "__main__":
    sys.exit(main())

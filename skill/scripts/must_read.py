#!/usr/bin/env python3
"""List the record items that must be read, by rule rather than by judgment.

A reader working from the briefs reads what the briefs point to. This names the
rest: every ruling, every sworn statement, every motion paper, and whatever
both sides, or the order and a side, cite. It goes by file names
(``R<n> - <Name>.pdf``, as record-fetch and splitmarks write them) and by the
record cites in the briefs and the order. It opens no judgment about weight.

Usage:
    must_read.py --case-dir DIR --order R40 [--order R42] [--transcript R50 ...]
                 [--doc "At. Br.=opening.pdf"] [--json]

``--doc`` names a brief whose file name does not say what it is; the keys are
"At. Br.", "Ae. Br.", and "At. Reply Br.".

Exit status: 0 listed, 2 could not run (for one, a record not split by item).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import check_quotes as cq

BRIEFS = {"At. Br.": "appellant", "At. Reply Br.": "appellant", "Ae. Br.": "appellee"}

RULING = re.compile(r"(?:(?:Amended|Second|Final|Default|Partial) )*(?:Order|Judgment|Findings|Opinion|Decision|Decree|Ruling|"
                    r"Memorandum (?:Decision|Opinion|and Order))\b", re.I)
SWORN = re.compile(r"(?:\w+ )?(?:Declaration|Affidavit)\b", re.I)
ARGUED = re.compile(r"(?:Amended |Second )*(?:Complaint|Petition|Application|Answer|Counterclaim|Motion|Brief|Memorandum|Response|"
                    r"Reply|Objection|Opposition|Proposed (?:Findings|Jury)|Requested (?:Findings|Jury)|Closing|Post.?Trial|"
                    r"Offer of Proof)\b", re.I)
ROUTINE = re.compile(r"\bservice\b|\bserved\b|mailing|for transcript|order transcript|schedul|assignment|extension|continuance|"
                     r"expedited|military|identification|costs|duplicate|appearance|withdraw|"
                     r"substitution of (?:counsel|attorney)", re.I)
OTHER = re.compile(r"Proposed (?!Findings|Jury)|Notice|Transcript|Exhibit", re.I)
CITED = re.compile(r"(?<![\w.])\(?R\.?:?\s?(\d{1,4})(?=[:;,.) ])|Doc\. (?:ID ?# ?|Nos?\. )(\d{1,4})")
SWORN_MAX = 110_000                 # characters; beyond this, only the ones someone cites
ARGUED_MAX = 330_000


def kind(name: str) -> str:
    if ROUTINE.search(name) or OTHER.match(name):
        return ""
    return "ruling" if RULING.match(name) else "sworn" if SWORN.match(name) else "argued" if ARGUED.match(name) else ""


def citing(docs: list[cq.Doc], orders: list[str]) -> dict[str, Counter]:
    """Record item -> who cites it (appellant, appellee, order), and how often."""
    out: dict[str, Counter] = defaultdict(Counter)
    for d in docs:
        who = BRIEFS.get(d.key) or ("order" if d.key in orders else None)
        for text in d.pages.values() if who else ():
            for m in CITED.finditer(text):
                out[f"R{m.group(1) or m.group(2)}"][who] += 1
    return out


def must_read(docs: list[cq.Doc], orders: list[str], transcripts: list[str]) -> dict[str, list[dict]]:
    uses = citing(docs, orders)
    items: dict[str, dict] = {}
    for d in docs:
        m = re.match(r"R\d+ - (.*)\.pdf$", Path(d.path).name)
        if m and d.key not in orders and d.key not in transcripts:
            items[d.path] = {"item": d.key, "file": d.path, "pages": max(d.pages, default=0), "kind": kind(m.group(1)),
                             "size": sum(map(len, d.pages.values())), "cited_by": sorted(uses.get(d.key, {}))}
    out: dict[str, list[dict]] = {k: [] for k in ("rulings", "sworn", "motion papers", "cited by more than one", "your call")}
    for what, group, most in (("sworn", "sworn", SWORN_MAX), ("argued", "motion papers", ARGUED_MAX)):
        mine = [i for i in items.values() if i["kind"] == what]
        fits = sum(i["size"] for i in mine) <= most
        for i in mine:
            out[group if fits or i["cited_by"] else "your call"].append(i)
    out["rulings"] = [i for i in items.values() if i["kind"] == "ruling"]
    out["cited by more than one"] = [i for i in items.values() if not i["kind"] and len(i["cited_by"]) > 1]
    for g in out.values():
        g.sort(key=lambda i: (int(i["item"][1:]), i["file"]))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="List the record items that must be read.")
    ap.add_argument("--case-dir", type=Path, default=Path("."))
    ap.add_argument("--order", action="append", default=[], help="record item under review, e.g. R40 (repeatable)")
    ap.add_argument("--transcript", action="append", default=[], help="transcript item, read by its own agent (repeatable)")
    ap.add_argument("--doc", action="append", default=[], metavar="KEY=FILE")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    named = dict(x.split("=", 1) for x in a.doc if "=" in x)
    if set(named) - set(BRIEFS) or len(named) < len(a.doc):
        print(f"must_read: --doc takes KEY=FILE, with KEY one of {', '.join(BRIEFS)}", file=sys.stderr)
        return 2
    gone = [f for f in named.values() if not (a.case_dir / f).is_file()]
    if gone or not a.case_dir.is_dir():
        print(f"must_read: not found: {', '.join(gone) or a.case_dir}", file=sys.stderr)
        return 2
    docs = cq.load(a.case_dir, named)
    have = {d.key for d in docs}
    if not any(k.startswith("R") for k in have):
        print("must_read: no files named 'R<n> - <Name>.pdf'. Split the record by item first, or make the list by hand "
              "from the record index.", file=sys.stderr)
        return 2
    missing = [x for x in a.order + a.transcript if x not in have]
    if missing:
        print(f"must_read: not in the case folder: {', '.join(missing)}", file=sys.stderr)
        return 2
    got = must_read(docs, a.order, a.transcript)
    top = max(int(k[1:]) for k in have if k.startswith("R"))
    absent = sorted(((k, sorted(c)) for k, c in citing(docs, a.order).items() if k not in have and 0 < int(k[1:]) <= top),
                    key=lambda x: int(x[0][1:]))
    unseen = [k for k in ("At. Br.", "Ae. Br.") if k not in have]
    blank = [d.key for d in docs if d.key.startswith("R") and not any(t.strip() for t in d.pages.values())]
    if a.json:
        print(json.dumps({"groups": got, "cited_but_absent": [{"item": k, "cited_by": c} for k, c in absent],
                          "briefs_not_recognized": unseen, "no_text": blank}, indent=1, ensure_ascii=False))
        return 0
    for name, group in got.items():
        if group:
            print(f"\n{name.upper()} ({len(group)})")
        for i in group:
            by = f"  [cited by {', '.join(i['cited_by'])}]" if i["cited_by"] else ""
            print(f"  {i['pages']:>3} pp  {i['file']}{by}")
    if got["your call"]:
        print("\nToo long to require in full, and no brief or order cites these. Read what an issue turns on.")
    if absent:
        print("\nCited but not in the folder, so say so in the memo: " + "; ".join(f"{k} ({', '.join(c)})" for k, c in absent))
    if unseen:
        print(f"\nNo file recognized as {' or '.join(unseen)}: name it with --doc, or what both sides cite cannot be found.")
    if blank:
        print(f"\nNo text, so view the pages: {', '.join(blank)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

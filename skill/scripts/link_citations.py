#!/usr/bin/env python3
"""Post-process memo markdown to hyperlink citations using URLs from citations.json.

Usage:
    python3 link_citations.py memo.md citations.json [memo_citations.json]

Modifies memo.md in place, wrapping bare citation text with markdown links
using the URLs from citations.json. Already-linked text (inside markdown
link syntax) is left untouched.

The optional third argument is a jetcite scan of the memo itself (never of a
brief), taken before any authority link was inserted. When given, each "Id."
the scan resolved is linked at its own offset; the ones that could not be
linked safely are listed on stderr for the author to check.
"""

import json
import re
import sys
from pathlib import Path


def _build_cite_map(citations: list[dict]) -> dict[str, str]:
    """Build a map from cite_text -> url, keeping only entries with URLs.

    Dash variants (en dash, em dash) in cite_text are normalized to hyphens
    so that citations extracted from PDFs (which often use en dashes) match
    memo text written with plain hyphens.

    Trailing sentence punctuation is trimmed. Several jetcite patterns consume
    one boundary character after the citation, so cite_text arrives as
    "N.D.C.C. § 28-27-01." or "N.D.C.C. §§ 11-11-39,"; linking that verbatim
    pulls the comma or full stop inside the anchor text, which then renders as
    part of the hyperlink in the .docx. The punctuation is left in the
    document, just outside the link.
    """
    seen: dict[str, str] = {}
    for entry in citations:
        text = _normalize_dashes(entry.get("cite_text", "").strip())
        text = text.rstrip(",;.:")
        # text_link_url: the reader's link (official, or ndlaw.org under
        # JETCITE_PREFER=ndlaw) that holds for EVERY appearance of this text;
        # "url" is the fetchable source, and the fallback for older entries
        url = entry.get("text_link_url") or entry.get("url")
        if not text or not url:
            continue
        # A bare provision number ("11-11-43") is what jetcite returns for a
        # member of an enumerated list. Substituting it document-wide would
        # match dates, docket numbers, and page spans, so it is excluded here
        # and linked only in list position by _link_list_members.
        if _BARE_NUMBER_ONLY_RE.match(text):
            continue
        # "Id." / "Ibid." name no authority of their own: the URL jetcite
        # resolved belongs to one occurrence's antecedent, so a text -> URL
        # map cannot link them. (Trimmed to "id", the key also matched inside
        # "said", "did", "valid".)
        if _CONTEXT_DEPENDENT_RE.match(text):
            continue
        if text not in seen:
            seen[text] = url
    # An opinion cited again at another paragraph, or with none: link the cite
    # itself. The longer texts are substituted first, so this takes only what
    # they leave.
    for entry in citations:
        base = entry.get("normalized") or ""
        if not _NEUTRAL_CITE_RE.match(base) or base in seen or entry.get("splice_suspect"):
            continue
        to_ndlaw = "//ndlaw.org/" in (entry.get("text_link_url") or "")
        url = (entry.get("ndlaw_url") if to_ndlaw else None) or entry.get("url")
        if url:
            seen[base] = url
    return seen


# Short forms whose target depends on what precedes them in the document.
_CONTEXT_DEPENDENT_RE = re.compile(r"^[*_]*(?:id|ibid)\b", re.IGNORECASE)

# A citation that is nothing but a provision number, with no authority marker.
_BARE_NUMBER_ONLY_RE = re.compile(r"^[\d.]+(?:-[\d.]+)+$")


def _normalize_dashes(text: str) -> str:
    """Replace en dashes and em dashes with hyphens."""
    return text.replace("\u2013", "-").replace("\u2014", "-")


def _escape_for_regex(text: str) -> str:
    """Escape regex special characters in citation text.

    Appends a negative lookahead for word characters when the citation
    ends in an alphanumeric, so that "Rule 5" does not match inside
    "Rule 52" and "N.D.R.Juv.P. 5" does not match inside "N.D.R.Juv.P. 52".
    A hyphen matches an en or em dash as well.
    """
    # Citation text is held with plain hyphens; the memo may have any dash.
    pattern = re.escape(text).replace(r"\-", "[-\u2013\u2014]")
    if text and text[0].isalnum():
        pattern = r"(?<![A-Za-z0-9])" + pattern
    if text.startswith("\u00a7"):          # not the second sign of a list's "\u00a7\u00a7"
        pattern = "(?<!\u00a7)" + pattern
    if text and text[-1].isalnum():
        pattern += r"(?![A-Za-z0-9])"
    return pattern


# ---------------------------------------------------------------------------
# Short-form alias detection
# ---------------------------------------------------------------------------
# A bench memo will typically cite an authority in full once (e.g.,
# "N.D.R.Juv.P. 9" or "N.D.C.C. \u00a7 27-19.1-01(3)") and then refer to it
# repeatedly in short form ("Rule 9(a)(3)", "\u00a7 27-19.1-01(5)", "Section
# 27-19.1-01"). jetcite typically returns only the full form, so the
# short-form references are not in `citations.json`.
#
# To preserve the relationship, we derive short-form aliases from the
# full-form citations: every linked "N.D.R.{set}.P. {N}" registers
# "Rule {N}" as an alias; every linked "N.D.C.C. \u00a7 {section}" registers
# "\u00a7 {section}" and "Section {section}". If two different rule sets share
# the same rule number with different URLs, the short-form is ambiguous
# and is skipped (the writer must spell out the rule set).

_RULE_FULLFORM_RE = re.compile(
    r"^N\.D\.R\.(?:[A-Za-z]+\.?)+P?\.?\s+(\d+(?:\.\d+)?)\b"
)
_STATUTE_FULLFORM_RE = re.compile(
    r"^N\.D\.C\.C\.\s+\u00a7\s+([\d.\-]+?)(?:\([^)]+\))*$"
)


def _add_shortform_aliases(cite_map: dict[str, str]) -> dict[str, str]:
    """Register Rule N / \u00a7 N.N / Section N.N aliases for unambiguous full-form cites.

    Returns the enriched cite_map. Aliases are added only when the short
    form would not be ambiguous across the citations seen.
    """
    rule_aliases: dict[str, set[str]] = {}
    section_aliases: dict[str, set[str]] = {}

    for text, url in cite_map.items():
        rm = _RULE_FULLFORM_RE.match(text)
        if rm:
            rule_aliases.setdefault(f"Rule {rm.group(1)}", set()).add(url)
            continue
        sm = _STATUTE_FULLFORM_RE.match(text)
        if sm:
            section = sm.group(1).rstrip(".,")
            section_aliases.setdefault(f"\u00a7 {section}", set()).add(url)
            section_aliases.setdefault(f"Section {section}", set()).add(url)

    enriched = dict(cite_map)
    for alias, urls in {**rule_aliases, **section_aliases}.items():
        if len(urls) == 1 and alias not in enriched:
            enriched[alias] = next(iter(urls))
    return enriched


# ---------------------------------------------------------------------------
# Enumerated-list members
# ---------------------------------------------------------------------------
# jetcite expands "N.D.C.C. §§ 11-11-39, 11-11-43, and 28-34-01" into three
# citations, but scan_text deduplicates by normalized form, so if the memo
# also writes one of those sections another way ("section 28-34-01") the
# entry that reaches citations.json may carry that other spelling instead of
# the bare number as it appears in the list.
#
# A bare provision number is far too generic to substitute document-wide — it
# would match dates, record items, and page spans. It is safe only in list
# position, immediately after the separator of an enumeration, which is
# exactly where the unlinked members sit. The alias is therefore matched with
# its preceding separator and the separator is re-emitted.

_NUMBER_IN_CITE_RE = re.compile(
    r"^(?:N\.D\.[ACR.]*\.?\s*)?(?:§{1,2}|ch(?:s|apters?)?\.|[Ss]ec(?:tions?|s)?\.?)?\s*"
    r"([\d.]+(?:-[\d.]+)+)$"
)


def _list_member_aliases(citations: list[dict]) -> dict[str, str]:
    """Map bare provision number -> url, for numbers unambiguous in the source.

    Built from the raw citation list rather than the substitution map, because
    the map deliberately drops bare-number entries — and those are exactly the
    list members this pass exists to link.
    """
    by_number: dict[str, set[str]] = {}
    for entry in citations:
        text = _normalize_dashes(entry.get("cite_text", "").strip()).rstrip(",;.:")
        url = entry.get("text_link_url") or entry.get("url")
        if not text or not url:
            continue
        m = _NUMBER_IN_CITE_RE.match(text)
        if m:
            by_number.setdefault(m.group(1), set()).add(url)
    return {num: next(iter(urls)) for num, urls in by_number.items() if len(urls) == 1}


def _link_list_members(markdown: str, citations: list[dict]) -> str:
    """Link bare provision numbers that sit in enumeration position."""
    aliases = _list_member_aliases(citations)
    if not aliases:
        return markdown
    for number in sorted(aliases, key=len, reverse=True):
        url = aliases[number]
        pattern = (
            r"(,\s+|,\s+and\s+|\s+and\s+|;\s+)"
            + re.escape(number)
            + r"(?![\w.-])"
        )

        def _replace(m, _url=url, _num=number):
            if _inside_markdown_link(markdown, m.start()):
                return m.group(0)
            return f"{m.group(1)}[{_num}]({_url})"

        markdown = re.sub(pattern, _replace, markdown)
    return markdown


def _inside_markdown_link(markdown: str, start: int) -> bool:
    """True when ``start`` falls inside the text or URL of a markdown link."""
    prefix = markdown[:start]
    if prefix.rfind("[") > prefix.rfind("]"):
        return True
    last_paren_open = prefix.rfind("](")
    if last_paren_open != -1 and ")" not in prefix[last_paren_open + 2:]:
        return True
    return False


# ---------------------------------------------------------------------------
# Id. citations (position-based)
# ---------------------------------------------------------------------------
# "Id." names no authority of its own, so it cannot go through the text -> URL
# map. jetcite resolves each occurrence to its antecedent and reports the
# character offset; this pass links exactly those occurrences. It must run on
# the same text jetcite scanned (the memo before any authority links are
# inserted), and it takes entries from a scan of the memo only -- an "Id."
# found in a brief says nothing about any "Id." in the memo.

# Medium-neutral cite ("2024 ND 180", "2005 ND App 8", "2019 WY 84").
_NEUTRAL_CITE_RE = re.compile(r"^\d{4} [A-Z]{2,5}(?: App)? \d+$")

_ID_TOKEN_RE = re.compile(r"^([*_]?)(ibid|id)\.([*_]?)", re.IGNORECASE)

# Cites jetcite does not parse. One of these between the resolved antecedent
# and the Id. means the Id. points at a brief or the record (which the ND
# supplement forbids for briefs), not at the authority jetcite found.
_UNPARSED_CITE_RE = re.compile(
    r"\b(?:At|Ae|Pet|Resp|Amicus)\.\s+(?:Reply\s+|Supp\.\s+)?Br\."
    r"|(?<![\w/])R\d{1,4}(?::|\b)"
    r"|\bTr\.\s"
)


def link_id_cites(markdown: str, memo_entries: list[dict]) -> tuple[str, list[str]]:
    """Link each resolved Id. at its own offset. Returns (markdown, skipped notes)."""
    ordered = sorted((e for e in memo_entries if isinstance(e.get("position"), int)),
                     key=lambda e: e["position"])
    edits: list[tuple[int, int, str]] = []
    skipped: list[str] = []
    prev_end = 0
    chain_blocked = False
    for e in ordered:
        text, pos = e.get("cite_text", ""), e["position"]
        end = pos + len(text)
        m = _ID_TOKEN_RE.match(text) if e.get("cite_type") == "pin_cite" else None
        if m:
            where = f"offset {pos} ({text!r})"
            if markdown[pos:end] != text:
                skipped.append(f"{where}: offset does not match the memo text")
            elif e.get("unparsed_antecedent"):
                skipped.append(f"{where}: follows a {e['unparsed_antecedent']} "
                               "cite, not an authority")
            elif not e.get("url") or not e.get("parent_normalized") or e.get("pin_warning"):
                skipped.append(f"{where}: unresolved antecedent")
            elif chain_blocked or _UNPARSED_CITE_RE.search(markdown[prev_end:pos]):
                # An Id. chained off a blocked Id. shares its real antecedent.
                chain_blocked = True
                skipped.append(f"{where}: follows a brief or record cite, "
                               f"not {e['parent_normalized']}")
            elif e.get("pin_paragraph") and not e.get("pinpoint_inherited") \
                    and not _NEUTRAL_CITE_RE.match(e["parent_normalized"]):
                skipped.append(f"{where}: paragraph pin but antecedent "
                               f"{e['parent_normalized']} is not a "
                               f"paragraph-numbered opinion")
            elif not _inside_markdown_link(markdown, pos):
                # Emphasis markers stay outside the link: memo_to_docx
                # renders a link inside italics, not italics inside a link.
                tok = m.group(0)
                core = tok[len(m.group(1)):len(tok) - len(m.group(3))]
                # this occurrence's own link, pinpoint included
                link = e.get("link_url") or e["url"]
                edits.append((pos, pos + len(tok),
                              f"{m.group(1)}[{core}]({link}){m.group(3)}"))
        else:
            chain_blocked = False
        prev_end = max(prev_end, end)
    for start, stop, repl in sorted(edits, reverse=True):
        markdown = markdown[:start] + repl + markdown[stop:]
    return markdown, skipped


def link_citations(markdown: str, citations: list[dict]) -> str:
    """Replace bare citation text in markdown with [cite_text](url) links.

    Skips text that is already inside a markdown link. Short-form aliases
    ("Rule N", "§ N.N.N", "Section N.N.N") are derived from full-form
    citations so that subsequent short references in the memo are linked
    to the same URL.
    """
    cite_map = _add_shortform_aliases(_build_cite_map(citations))
    if not cite_map:
        return markdown
    # Applied first, while the enumeration is still intact: linking the head
    # of the list inserts markup between the members and would hide them.
    markdown = _link_list_members(markdown, citations)

    # Sort longest first to avoid partial matches
    sorted_cites = sorted(cite_map.keys(), key=len, reverse=True)

    for cite_text in sorted_cites:
        url = cite_map[cite_text]
        pattern = _escape_for_regex(cite_text)

        # Match cite_text only when NOT already inside a markdown link.
        # Negative lookbehind: not preceded by ]( (url part of link) or
        # preceded by [ (link text opening). We use a callback to check
        # the surrounding context more carefully.
        def _replace(m, _url=url):
            start = m.start()
            # Check if this match is inside an existing markdown link.
            # Look backward for an unmatched [ that would indicate we're
            # inside [link text](url).
            prefix = markdown[:start]

            # Inside link text: [...HERE...](url)
            last_open = prefix.rfind("[")
            last_close = prefix.rfind("]")
            if last_open > last_close:
                return m.group(0)  # inside link text, skip

            # Inside link URL: [text](HERE)
            last_paren_open = prefix.rfind("](")
            if last_paren_open != -1:
                # Check if there's a closing ) after the ](
                between = prefix[last_paren_open + 2:]
                if ")" not in between:
                    return m.group(0)  # inside URL, skip

            return f"[{m.group(0)}]({_url})"

        markdown = re.sub(pattern, _replace, markdown)

    return markdown


def main():
    if len(sys.argv) not in (3, 4):
        print(f"Usage: {sys.argv[0]} <memo.md> <citations.json> "
              f"[memo_citations.json]", file=sys.stderr)
        sys.exit(1)

    memo_path = Path(sys.argv[1])
    cite_path = Path(sys.argv[2])

    if not memo_path.exists():
        print(f"Error: memo file not found: {memo_path}", file=sys.stderr)
        sys.exit(1)
    if not cite_path.exists():
        print(f"Error: citations file not found: {cite_path}", file=sys.stderr)
        sys.exit(1)

    markdown = memo_path.read_text(encoding="utf-8")
    citations = json.loads(cite_path.read_text(encoding="utf-8"))

    # Id. cites first: their offsets refer to the text as scanned, so they
    # must be placed before the map pass inserts any markup.
    result = markdown
    id_skipped: list[str] = []
    if len(sys.argv) == 4:
        memo_cite_path = Path(sys.argv[3])
        if not memo_cite_path.exists():
            print(f"Error: memo citations file not found: {memo_cite_path}",
                  file=sys.stderr)
            sys.exit(1)
        memo_entries = json.loads(memo_cite_path.read_text(encoding="utf-8"))
        result, id_skipped = link_id_cites(result, memo_entries)

    result = link_citations(result, citations)

    memo_path.write_text(result, encoding="utf-8")

    # Count how many links were inserted
    original_links = len(re.findall(r"\[[^\]]+\]\([^)]+\)", markdown))
    new_links = len(re.findall(r"\[[^\]]+\]\([^)]+\)", result))
    added = new_links - original_links
    print(f"Linked {added} citation(s) in {memo_path.name}")
    if id_skipped:
        print(f"{len(id_skipped)} Id. cite(s) left unlinked:", file=sys.stderr)
        for note in id_skipped:
            print(f"  {note}", file=sys.stderr)


if __name__ == "__main__":
    main()

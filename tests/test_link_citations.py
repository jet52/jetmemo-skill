"""Regression tests for skill/scripts/link_citations.py.

Run: python3 -m pytest tests/  (or python3 tests/test_link_citations.py)
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill" / "scripts"))

from link_citations import link_citations, link_id_cites  # noqa: E402

URL = "https://example.test/a"


def _id(text, memo, parent="2024 ND 1", **extra):
    """A memo-scan pin entry for the first occurrence of `text` in `memo`."""
    return {"cite_text": text, "cite_type": "pin_cite", "url": URL,
            "parent_normalized": parent, "position": memo.index(text), **extra}


def _full(text, memo, normalized=None):
    return {"cite_text": text, "cite_type": "case", "url": URL,
            "normalized": normalized or text, "position": memo.index(text)}


def test_id_from_brief_never_links_inside_words():
    memo = "The court said it did not avoid a valid mid-ruling point."
    cites = [{"cite_text": "id.", "url": URL}, {"cite_text": "Id.", "url": URL},
             {"cite_text": "*Id.* ¶ 4", "url": URL}]
    assert link_citations(memo, cites) == memo


def test_map_pattern_needs_leading_boundary():
    memo = "Subrule 5 differs from Rule 5 here."
    out = link_citations(memo, [{"cite_text": "Rule 5", "url": URL}])
    assert out == f"Subrule 5 differs from [Rule 5]({URL}) here."


def test_id_linked_at_its_offset_only():
    memo = "A, 2024 ND 1, ¶ 3. *Id.* ¶ 4. B, 2024 ND 2, ¶ 5. *Id.*"
    first = _id("*Id.* ¶ 4", memo, pin_paragraph="4")
    out, skipped = link_id_cites(memo, [_full("2024 ND 1", memo), first])
    assert skipped == []
    assert out == (f"A, 2024 ND 1, ¶ 3. *[Id.]({URL})* ¶ 4. "
                   "B, 2024 ND 2, ¶ 5. *Id.*")


def test_id_after_brief_cite_is_skipped_with_its_chain():
    memo = "A, 2024 ND 1, ¶ 3. At. Br. 18, ¶ 28. *Id.* ¶ 29. *Id.* ¶ 30."
    e1 = _id("*Id.* ¶ 29", memo, pin_paragraph="29")
    e2 = _id("*Id.* ¶ 30", memo, pin_paragraph="30")
    out, skipped = link_id_cites(memo, [_full("2024 ND 1", memo), e1, e2])
    assert out == memo and len(skipped) == 2


def test_paragraph_pin_needs_paragraph_numbered_parent():
    memo = "N.D.R.Crim.P. 30. *Id.* ¶ 16."
    e = _id("*Id.* ¶ 16", memo, parent="N.D.R.Crim.P. 30", pin_paragraph="16")
    out, skipped = link_id_cites(memo, [e])
    assert out == memo and len(skipped) == 1


def test_stale_offset_is_skipped():
    memo = "A, 2024 ND 1, ¶ 3. Id."
    e = _id("Id.", memo)
    e["position"] += 2
    out, skipped = link_id_cites(memo, [e])
    assert out == memo and len(skipped) == 1


def test_id_pass_then_map_pass_compose():
    memo = "A, 2024 ND 1, ¶ 3. Id. ¶ 4."
    full = _full("2024 ND 1", memo)
    out, _ = link_id_cites(memo, [full, _id("Id. ¶ 4", memo, pin_paragraph="4")])
    out = link_citations(out, [full])
    assert out == f"A, [2024 ND 1]({URL}), ¶ 3. [Id.]({URL}) ¶ 4."



def test_dashes_in_the_memo_match_and_are_kept():
    cites = [{"cite_text": "2099 ND 7, \u00b6\u00b6 5\u20139", "normalized": "2099 ND 7", "url": URL}]
    assert link_citations("See 2099 ND 7, \u00b6\u00b6 5\u20139.", cites) == f"See [2099 ND 7, \u00b6\u00b6 5\u20139]({URL})."


def test_second_cite_to_an_opinion_at_another_paragraph_is_linked():
    cites = [{"cite_text": "2099 ND 7, \u00b6 5", "normalized": "2099 ND 7", "url": URL}]
    out = link_citations("A, 2099 ND 7, \u00b6 5. Later 2099 ND 7, \u00b6 12; but 2099 ND 71 is another case.", cites)
    assert out == f"A, [2099 ND 7, \u00b6 5]({URL}). Later [2099 ND 7]({URL}), \u00b6 12; but 2099 ND 71 is another case."


def test_a_suspect_number_is_not_spread_through_the_memo():
    cites = [{"cite_text": "2099 ND 7\n1", "normalized": "2099 ND 7", "url": URL, "splice_suspect": True}]
    assert link_citations("See 2099 ND 7, \u00b6 12.", cites) == "See 2099 ND 7, \u00b6 12."


def test_a_section_alias_does_not_split_a_double_section_sign():
    cites = [{"cite_text": "N.D.C.C. \u00a7 99-06-01", "normalized": "N.D.C.C. \u00a7 99-06-01", "url": URL}]
    out = link_citations("See N.D.C.C. \u00a7\u00a7 99-06-01 and 99-03-25; \u00a7 99-06-01.", cites)
    assert "\u00a7[\u00a7" not in out and f"[\u00a7 99-06-01]({URL})" in out

if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)


def test_id_with_unparsed_antecedent_skipped_with_accurate_reason():
    memo = "Appellant disagrees (At. Br. 4, ¶ 9). Id. at 5."
    e = _id("Id.", memo, parent=None, unparsed_antecedent="brief")
    e["url"] = None
    out, skipped = link_id_cites(memo, [e])
    assert out == memo
    assert len(skipped) == 1 and "brief cite" in skipped[0]


def test_verify_citations_notes_id_after_brief_cite():
    from verify_citations import scan_citations
    text = ("Smith v. Jones, 2024 ND 1, ¶ 4, 1 N.W.3d 1. "
            "Appellant disagrees (Appellant Br. at 4). Id. at 5.")
    entries = scan_citations(text)
    pin = next(e for e in entries
               if e["cite_type"] == "pin_cite" and e["cite_text"].startswith("Id."))
    assert pin["unparsed_antecedent"] == "brief"
    assert "pin_note" in pin and "pin_warning" not in pin


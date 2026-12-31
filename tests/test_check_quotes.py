"""Quotation checker: planted errors must be caught, true quotations must pass.

All text here is invented.

Run: python3 -m pytest tests/  (or python3 tests/test_check_quotes.py)
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skill" / "scripts"))

from check_quotes import Doc, check, cites_in, clean_page, flatten, numbers, printed_offset  # noqa: E402


def _doc(key, *pages, offset=0):
    p = dict(enumerate(pages, 1))
    return Doc(key, key, p, {n: flatten(t) for n, t in p.items()}, offset=offset)


R4 = _doc(
    "R4",
    "The gate was painted blue in the spring of that year. The fence ran east to the creek",
    "and then turned north along the old road. The witness said the tractor was never moved.",
    "Nothing else was decided at the hearing on the quarry permit application, and the matter was continued to June.",
)
R9 = _doc("R9", "The buyer agreed to repair the culvert before the first frost of the season. The parties signed it in May.")
BR = _doc("At. Br.", "cover", "table", "The permit was void from the day it issued.",
          "The board had no power to waive its own rule.", offset=2)
DOCS = [R4, R9, BR]


def verdict(memo, docs=DOCS):
    found, _ = check(memo, docs)
    return [f.verdict for f in found]


def test_true_quotation_passes():
    assert verdict('[¶1] The gate "was painted blue in the spring" (R4:1:¶2).') == ["ok"]


def test_link_syntax_is_read_through():
    link = "[R4:1:¶2](https://record.example/Case/00-0000-CV-00000/4#page=1)"
    assert verdict(f'[¶1] The gate "was painted blue in the spring" ({link}).') == ["ok"]


def test_quotation_running_onto_next_page():
    assert verdict('[¶1] The fence "ran east to the creek and then turned north" (R4:1).') == ["ok"]


def test_alterations_and_ellipses():
    assert verdict('[¶1] "[T]he fence ran east . . . to the creek" (R4:1).') == ["ok"]
    assert verdict('[¶1] "The gate was painted . . . in the spring" (R4:1).') == ["ok"]


def test_wrong_page():
    f, _ = check('[¶1] It said "the tractor was never moved" (R4:3).', DOCS)
    assert f[0].verdict == "wrong-page" and "p. 2" in f[0].note


def test_right_page_cited_only_elsewhere_in_the_paragraph_is_reported():
    f, _ = check('[¶1] It said "the tractor was never moved" (R4:3). The road ran north. (R4:2).', DOCS)
    assert f[0].verdict == "loose" and "R4:3" in f[0].note


def test_wrong_item():
    f, _ = check('[¶1] The buyer "agreed to repair the culvert before the first frost" (R4:3).', DOCS)
    assert f[0].verdict == "wrong-item" and "R9:1" in f[0].note


def test_changed_word_is_near_and_shows_source():
    f, _ = check('[¶1] The gate "was painted green in the spring of that year" (R4:1).', DOCS)
    assert f[0].verdict == "near" and "blue" in f[0].note


def test_invented_quotation():
    assert verdict('[¶1] The court found "a deliberate scheme to mislead investors" (R4:2).') == ["not-found"]


def test_missing_item_and_page():
    assert verdict("[¶1] See (R77:1) and (R4:12).") == ["no-such-item", "no-such-page"]


def test_brief_uses_printed_page():
    assert verdict('[¶1] They say the board "had no power to waive its own rule" (At. Br. 2, ¶ 4).') == ["ok"]
    f, _ = check('[¶1] They say it "was void from the day it issued" (At. Br. 2, ¶ 4).', DOCS)
    assert f[0].verdict == "wrong-page" and "p. 1" in f[0].note


def test_case_quotations_are_left_to_ndlaw():
    f, stats = check('[¶1] The rule "is never applied to excuse" it. *Doe v. Roe*, 2099 ND 1, ¶ 8. (R4:1).', DOCS)
    assert f == [] and stats["authority quotes skipped"] == 1


def test_short_form_case_cite_inside_bold_lead():
    f, stats = check('[¶1] **Analysis.** *Doe*, ¶ 8, saw "hardly any daylight" there. Staff agreed (R4:1).', DOCS)
    assert f == [] and stats["authority quotes skipped"] == 1


def test_either_cite_in_one_parenthetical_will_do():
    assert verdict('[¶1] It "was painted blue in the spring" (At. Br. 1, ¶ 3; R4:1).') == ["ok"]


def test_appendix_is_not_checked():
    assert verdict('[¶1] Text.\n\n## CITATION VERIFICATION\n\n"no such words anywhere at all" (R4:1)') == []


def test_transcript_line_numbers_are_dropped():
    page = "\n".join(f"{n}   {w}" for n, w in enumerate(
        ["Q  And then", "what did you", "do next", "A  I closed the", "gate and I", "walked back to", "the barn to",
         "look for the", "missing", "tools", "Q  Did you", "find them", "A  No."], 1)) + "\n   17\n"
    assert "iclosedthegateandiwalkedback" in flatten(clean_page(page))


def test_numbered_paragraph_text_keeps_its_numbers():
    assert "12 acres" in clean_page("The lot is\n12 acres in size\nmore or less")


def test_rule_text_beside_a_record_cite_is_not_a_problem():
    f, stats = check('[¶1] Rule 99 bars use "for any purpose other than notice" (R4:1).', DOCS)
    assert [y.verdict for y in f] == ["authority?"] and stats["probably authority, skipped"] == 1


def test_page_ranges():
    assert numbers("90–91") == [90, 91]
    assert numbers("103–07") == [103, 104, 105, 106, 107]
    assert numbers("4, 6–7") == [4, 6, 7]


def test_second_page_of_the_same_brief():
    c = [x for x in cites_in("(Ae. Br. 12, ¶ 30; 15, ¶ 40)") if x.kind == "brief"]
    assert c[0].pages == (12, 15)


def test_transcript_page_and_line_cites():
    pages = lambda s: [c.pages for c in cites_in(s) if c.kind == "record"]  # noqa: E731
    assert pages("R12:27:6–29:19") == [(27, 28, 29)]
    assert pages("R12:18:5–11.") == [(18,)]
    assert pages("(R4:2:¶3; R9:1)") == [(2,), (1,)]
    assert pages("(R13:9, :20, :24)") == [(9, 20, 24)]


def test_printed_offset():
    pages = {n: f"text of the brief here\n{n - 3}\n" for n in range(4, 14)}
    assert printed_offset(pages) == 3


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)

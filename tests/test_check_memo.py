"""Unfinished work and malformed cites. Invented text."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill" / "scripts"))
import check_memo as C  # noqa: E402


def test_work_the_memo_says_was_not_done():
    bad = ["The declaration was not checked for this memo.", "The date is unclear [verify].", "The order was not reviewed for this memo."]
    good = ["The exhibits are not in the materials provided and were not checked.", "The gate was not opened by the buyer.",
            "The Supreme Court docket was not checked (offline/tool unavailable).", "He had not read the lease.",
            "Scanned pages were not checked for missing text."]
    assert all(C.unfinished(f"[¶1] {x}") for x in bad) and not any(C.unfinished(f"[¶1] {x}") for x in good)
    assert C.unfinished("[¶1] Fine.\n\n## CITATION VERIFICATION\n\n- 1 N.W.9d 1 [verify]") == []


def test_a_paragraph_sign_needs_a_number():
    bad = ["R45:2:¶all", "R45:2:¶trial colloquy", "R45:¶V1"]
    good = ["R45:2:¶3", "R45:2:¶¶3–4", "R45:2–5:¶¶3–12", "R45:2", "R45:¶ 3"]
    assert [C.malformed(f"[¶1] See ([{x}](https://x.example/45#page=2)).") != [] for x in bad] == [True] * 3
    assert not any(C.malformed(f"[¶1] See ({x}).") for x in good)
    assert C.malformed("[¶7] Text (R45:2:¶all).") == [("¶7", "R45:2:¶all")]


def test_exit_status(tmp_path):
    (tmp_path / "R1 - Order.pdf").write_bytes(b"%PDF-1.4\n")
    (tmp_path / "R1 - Order.txt").write_text("[[page 1]]\nThe gate must stay open at all times.\n")
    m = tmp_path / "memo.md"
    m.write_text('[¶1] The court held "the gate must stay open" (R1:1:¶2).\n')
    assert C.main([str(m)]) == 0
    m.write_text('[¶1] The court held "the gate must stay open" (R1:1:¶all).\n')
    assert C.main([str(m)]) == 1
    m.write_text('[¶1] The court held "the gate shall be locked nightly" (R1:1).\n')
    assert C.main([str(m)]) == 1
    assert C.main([str(tmp_path / "none.md")]) == 2


def test_a_long_memo_needs_a_reason(tmp_path, capsys):
    (tmp_path / "R1 - Order.pdf").write_bytes(b"%PDF-1.4\n")
    (tmp_path / "R1 - Order.txt").write_text("[[page 1]]\nText of the order.\n")
    m = tmp_path / "memo.md"
    body = "[¶1] " + "word " * 7000
    m.write_text(body)
    assert C.main([str(m)]) == 1 and "long" in capsys.readouterr().out
    m.write_text(body + "\n\n> **Length.** Five issues.\n")
    assert C.main([str(m)]) == 0
    m.write_text("[¶1] Short.\n\n## CITATION VERIFICATION\n\n" + "word " * 7000)
    assert C.main([str(m)]) == 0
    assert C.pages("[a b](https://x.example/very/long) c")[0] == 3

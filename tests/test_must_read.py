"""What must be read, from file names and cites. Invented case."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill" / "scripts"))
import must_read as M  # noqa: E402


def put(d: Path, name: str, *pages: str) -> None:
    (d / f"{name}.pdf").write_bytes(b"%PDF-1.4\n")
    (d / f"{name}.txt").write_text("".join(f"[[page {i}]]\n{t}\n" for i, t in enumerate(pages, 1)))


def case(d: Path) -> Path:
    put(d, "Appellant Brief", "The gate was shut (R7:1). The ledger is wrong (R9:1).")
    put(d, "Appellee Brief", "The gate stood open (R7:1).")
    put(d, "R1 - Complaint Complaint", "Count one.")
    put(d, "R2 - Declaration Declaration of A Buyer", "I saw the gate.")
    put(d, "R3 - Affidavit Affidavit of Service by Mail", "Mailed.")
    put(d, "R4 - Order Order Denying Motion for Summary Judgment", "Denied.")
    put(d, "R5 - Order Scheduling Order", "Dates.")
    put(d, "R6 - Proposed Findings Proposed Findings of Fact", "Proposed.")
    put(d, "R7 - Exhibit - Exhibit 1 - Photo of Gate", "")
    put(d, "R9 - Exhibit - Exhibit 2 - Ledger", "Sums.")
    put(d, "R20 - Order Findings and Order for Judgment", "Found. See R9.")
    put(d, "R30 - Transcript Trial", "Q. A.")
    return d


def listed(d: Path) -> dict[str, list[str]]:
    got = M.must_read(M.cq.load(d), ["R20"], ["R30"])
    return {k: [i["item"] for i in v] for k, v in got.items()}


def test_items_are_listed_by_rule(tmp_path):
    assert listed(case(tmp_path)) == {"rulings": ["R4"], "sworn": ["R2"], "motion papers": ["R1", "R6"],
                                      "cited by more than one": ["R7", "R9"], "your call": []}


def test_long_uncited_statements_are_left_to_judgment(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "SWORN_MAX", 5)
    got = listed(case(tmp_path))
    assert got["sworn"] == [] and got["your call"] == ["R2"]


def test_command_reports_blank_items_and_unknown_orders(tmp_path, capsys):
    d = str(case(tmp_path))
    assert M.main(["--case-dir", d, "--order", "R20", "--transcript", "R30"]) == 0
    assert "view the pages: R7" in capsys.readouterr().out
    assert M.main(["--case-dir", d, "--order", "R99"]) == 2


def test_an_unsplit_record_is_refused(tmp_path, capsys):
    put(tmp_path, "record", "All of it.")
    assert M.main(["--case-dir", str(tmp_path)]) == 2 and "Split the record" in capsys.readouterr().err


def test_a_brief_can_be_named(tmp_path, capsys):
    d = case(tmp_path)
    (d / "Appellee Brief.pdf").rename(d / "b2.pdf")
    (d / "Appellee Brief.txt").rename(d / "b2.txt")
    M.main(["--case-dir", str(d)])
    assert "No file recognized as Ae. Br." in capsys.readouterr().out
    M.main(["--case-dir", str(d), "--doc", "Ae. Br.=b2.pdf"])
    assert "not recognized" not in capsys.readouterr().out.replace("No file recognized", "not recognized")


def test_items_cited_but_absent_are_named(tmp_path, capsys):
    d = case(tmp_path)
    put(d, "Appellee Brief", "The video shows it (R12:1). See R900:2.")
    M.main(["--case-dir", str(d), "--order", "R20"])
    out = capsys.readouterr().out
    assert "R12 (appellee)" in out and "R900" not in out

import pytest

from spendlens.analyze import analyze, load
from spendlens.tracker import load_tracker, parse_tracker, save_tracker, to_csv

SAMPLE = "docs/sample_spend.csv"


def test_opportunities_add_up_to_savings_total():
    a = analyze(load(SAMPLE))
    assert sum(r["latest_value"] for r in a.tracker) == pytest.approx(a.savings_total, abs=1)


def test_user_edits_survive_a_rerun(tmp_path):
    path = str(tmp_path / "t.csv")
    first = analyze(load(SAMPLE)).tracker
    first[0].update(status="Realised", owner="Asha", realised_value=1234.5, notes="=not a formula")
    save_tracker(path, first)
    again = analyze(load(SAMPLE), saved_tracker=load_tracker(path))
    row = next(r for r in again.tracker if r["id"] == first[0]["id"])
    assert (row["status"], row["owner"], row["realised_value"], row["notes"]) == \
        ("Realised", "Asha", 1234.5, "=not a formula")
    assert again.tracker_summary.realised == pytest.approx(1234.5)
    assert len(again.tracker) == len(first)


def test_vanished_finding_is_kept_and_flagged():
    old = parse_tracker("id,status,identified_value,owner\nPRC-gone,wip,500,Ravi\n")
    a = analyze(load(SAMPLE), saved_tracker=old)
    row = next(r for r in a.tracker if r["id"] == "PRC-gone")
    assert (row["still_found"], row["latest_value"], row["status"]) == ("no", 0.0, "In progress")


def test_formula_text_is_guarded():
    assert "'=HYPERLINK" in to_csv([{"id": "X", "notes": "=HYPERLINK(1)"}])


@pytest.mark.parametrize("text", [
    "supplier,amount\na,1\n", "id,status\nA,Maybe\n", "id,status\nA,Realised\nA,Realised\n",
    "id,status,realised_value\nA,Realised,lots\n"])
def test_bad_tracker_is_refused(text):
    with pytest.raises(ValueError):
        parse_tracker(text)

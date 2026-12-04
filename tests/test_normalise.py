import csv

import pytest

from spendlens.normalise import currency_code, unit

pytest.importorskip("duckdb")
from spendlens.pipeline import run  # noqa: E402


def go(tmp_path, text, rates="USD,,80\nEUR,,90\nEUR,2026-06-01,100\n"):
    (tmp_path / "in.csv").write_text(text, encoding="utf-8")
    fx = tmp_path / "rates"
    fx.mkdir(exist_ok=True)
    (fx / "r.csv").write_text("currency,valid_from,rate_to_base\n" + rates)
    s = run([str(tmp_path / "in.csv")], None, str(tmp_path / "out"), rates=str(fx),
            corrections=str(tmp_path / "none"))
    return s, list(csv.DictReader(open(tmp_path / "out" / "clean_lines.csv", encoding="utf-8")))


HEAD = "Supplier,Amount,Currency,Date,Qty,UoM,Item\n"


def test_conversion_dated_rates_and_units(tmp_path):
    s, rows = go(tmp_path, HEAD + 'A,100,usd,2026-01-05,1,MT,Steel\nB,"1.000,50",EUR,2026-01-05,500,GM,Steel\n'
                 "C,10,€,2026-07-01,2,DOZ,Pen\nD,$5,,2026-01-05,3,Nos,Pen\nE,700,,2026-01-05,1,KGS,Steel\n")
    assert [float(r["amount"]) for r in rows] == [8000, 90045, 1000, 400, 700]
    assert [(r["uom"], float(r["quantity"])) for r in rows] == [("KG", 1000), ("KG", 0.5), ("EA", 24), ("EA", 3), ("KG", 1)]
    assert s["assumed_base"] == 1


def test_missing_rate_stops(tmp_path):
    with pytest.raises(ValueError, match="GBP"):
        go(tmp_path, HEAD + "A,100,GBP,2026-01-05,1,EA,x\n")
    assert (tmp_path / "out" / "fx_rates_needed.csv").exists()


def test_local_currency_column_is_not_converted_and_conflict_rejected(tmp_path):
    s, rows = go(tmp_path, "Supplier,Amount in Local Currency,Currency\nA,500,USD\n")
    assert float(rows[0]["amount"]) == 500
    s, rows = go(tmp_path, HEAD + "A,USD 5,EUR,2026-01-05,1,EA,x\nB,5,USD,2026-01-05,1,EA,x\n")
    assert len(rows) == 1


def test_codes():
    assert currency_code("rs.") == "INR" and unit("Pcs.") == ("EA", 1)

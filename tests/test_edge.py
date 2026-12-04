import csv

import pytest

from spendlens.numbers import to_float

pytest.importorskip("duckdb")
from spendlens.pipeline import run  # noqa: E402

HEAD = "Supplier,Amount,Currency,Date\n"


def go(tmp_path, text, fix="", name="out", encoding="utf-8"):
    (tmp_path / "in.csv").write_bytes(text.encode(encoding))
    (tmp_path / "rates").mkdir(exist_ok=True)
    (tmp_path / "rates" / "r.csv").write_text("currency,rate_to_base\nUSD,80\nEUR,90\nSGD,60\nJPY,0.5\n")
    (tmp_path / "fix").mkdir(exist_ok=True)
    if fix:
        (tmp_path / "fix" / "f.csv").write_text(fix)
    s = run([str(tmp_path / "in.csv")], None, str(tmp_path / name),
            rates=str(tmp_path / "rates"), corrections=str(tmp_path / "fix"))
    return s, list(csv.DictReader(open(tmp_path / name / "clean_lines.csv", encoding="utf-8")))


def amounts(rows):
    return [float(r["amount"]) for r in rows]


def test_lone_ambiguous_number_stops_then_follows_the_setting(tmp_path):
    body = HEAD + "A,1.234,EUR,2026-01-05\n"
    with pytest.raises(ValueError, match="number format"):
        go(tmp_path, body)
    assert amounts(go(tmp_path, body, "file,number_format\nin.csv,european\n", "o2")[1]) == [111060]
    assert amounts(go(tmp_path, body, "file,number_format\nin.csv,standard\n", "o3")[1]) == [111.06]


def test_evidence_decides_per_currency(tmp_path):
    body = HEAD + ('A,1.234,EUR,\nB,"10,50",EUR,\nC,"1,234",USD,\nD,"1,234.50",USD,\n'
                   'E,"1,23,456",INR,\nF,1.234.567,INR,\n')
    assert amounts(go(tmp_path, body)[1]) == [111060, 945, 98720, 98760, 123456, 1234567]


def test_conflicting_evidence_stops(tmp_path):
    with pytest.raises(ValueError, match="number format"):
        go(tmp_path, HEAD + 'A,"1,234",EUR,\nB,"10,50",EUR,\n')


def test_dates_dollar_yen_and_names(tmp_path):
    body = HEAD + ("A,$10,,03/25/2026\nB,10,Indian Rupee,03/05/2026\nC,¥100,,\nD,¥100,JPY,\n"
                   "E,$10,EUR,\n")
    s, rows = go(tmp_path, body, "file,dollar_currency\nin.csv,SGD\n")
    assert [r["date"] for r in rows][:2] == ["2026-03-25", "2026-03-05"]
    assert amounts(rows) == [600, 10, 50]


def test_user_date_order_and_supplier_merge(tmp_path):
    body = HEAD + "Infotek Solutions,10,,03/05/2026\nInfotek Solutions India,10,,\n"
    fix = "file,date_order,supplier,may_be_same_as,merge\nin.csv,mdy,,,\n,,Infotek Solutions India,Infotek Solutions,yes\n"
    s, rows = go(tmp_path, body, fix)
    assert rows[0]["date"] == "2026-03-05" and s["suppliers"] == 1


@pytest.mark.parametrize("encoding", ["utf-16", "cp1252"])
def test_erp_encodings(tmp_path, encoding):
    assert amounts(go(tmp_path, HEAD + "Café,10,,\n", encoding=encoding)[1]) == [10]


def test_core_loader_decimal_comma():
    assert to_float("1.234,50") == 1234.5 and to_float("1,234") == 1234


def test_small_and_long_decimals_and_setting_never_breaks_clear_values(tmp_path):
    body = HEAD + 'A,0.125,USD,\nB,"12,3456",EUR,\nC,1234.5000,EUR,\nD,1.234,EUR,\n'
    rows = go(tmp_path, body, "file,number_format\nin.csv,european\n")[1]
    assert amounts(rows) == [10, 1111.1, 111105, 111060]


def test_rate_with_decimal_comma(tmp_path):
    from spendlens.normalise import load_rates
    (tmp_path / "r.csv").write_text('currency,rate_to_base\nEUR,"91,50"\n')
    assert load_rates(str(tmp_path))[0][2] == 91.5
    (tmp_path / "r.csv").write_text('currency,rate_to_base\nEUR,"83,125"\n')
    with pytest.raises(ValueError):
        load_rates(str(tmp_path))

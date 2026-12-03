import csv

from spendlens.analyze import analyze
from spendlens.automap import build_sql
from spendlens.cube import apply_corrections, load_corrections, write_outputs


def rows():
    return [{"supplier": "Acme Pvt Ltd", "amount": 100.0, "category": "", "business_unit": "North",
             "date": "2026-01-05"},
            {"supplier": "ACME Private Limited", "amount": 50.0, "category": "", "business_unit": "South",
             "date": "2026-02-05"}]


def test_automap_finds_sap_codes():
    sql, found = build_sql(["NAME1", "DMBTR", "WERKS", "KOSTL"])
    assert {"supplier", "amount", "plant", "cost_centre"} <= set(found)


def test_corrections_and_cube(tmp_path):
    (tmp_path / "c.csv").write_text("supplier,correct_category\nAcme,Packaging\n")
    data = rows()
    assert apply_corrections(data, load_corrections(str(tmp_path))) == 2
    write_outputs(data, analyze(data), str(tmp_path))
    cube = list(csv.DictReader(open(tmp_path / "spend_cube.csv", encoding="utf-8-sig")))
    assert sum(float(r["spend"]) for r in cube) == 150
    assert {r["category"] for r in cube} == {"Packaging"}
    assert {r["business_unit"] for r in cube} == {"North", "South"}

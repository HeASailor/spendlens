import csv

import pytest

from spendlens.names import normalize_name

pytest.importorskip("duckdb")
from spendlens.pipeline import run  # noqa: E402

HEAD = "Vendor Name,Invoice Number,Invoice Date,PO Number,Material,Qty,Net Amount\n"


def go(tmp_path, body, name="out", head=HEAD):
    f = tmp_path / "in.csv"
    f.write_text(head + body, encoding="utf-8")
    out = tmp_path / name
    s = run([str(f)], None, str(out), corrections=str(tmp_path / "fix"))
    return s, out


def read(out, name):
    with open(out / name, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def test_total_rows_titles_and_amount_formats(tmp_path):
    s, _ = go(tmp_path, 'Total Energies,1,05-03-26,P1,Oil,1,"₹ 1,23,000.00"\n'
                        "Acme,2,25/03/2026,P2,Box,1,Rs. 500\nAcme,3,03/25/2026,NA,Box,1,(100)\n"
                        "Acme,4,2026-03-01,P3,Box,1,200-\nGrand Total,,,,,,999999\n",
              head="Client export\n\n" + HEAD)
    assert s["good_amount"] == 123000 + 500 - 300
    assert abs(s["clean_amount"] - s["good_amount"]) < 0.01
    lines = read(_, "clean_lines.csv")
    assert [r["date"] for r in lines] == ["2026-03-05", "2026-03-25", "2026-03-25", "2026-03-01"]
    assert lines[2]["po_number"] == ""


def test_po_links_duplicates_and_confirmation(tmp_path):
    body = ("Beta,B1,10-03-2026,PO1,Valve,5,2000\nBeta,B1,10-03-2026,PO2,Valve,5,2000\n"
            "Zeta,Z1,10-03-2026,PO6,Cable,1,5000\nZeta,Z-1,10-03-2026,PO6,Cable,1,5000\n"
            'Gamma,G1,10-03-2026,"PO3, PO4",Pipe,1,3000\n')
    s, out = go(tmp_path, body)
    assert s["dup_groups"] == 1 and s["rep_groups"] == 1 and s["good_amount"] == 17000
    links = [r for r in read(out, "invoice_po_link.csv") if r["supplier_standard"] == "Gamma"]
    assert [r["po_number"] for r in links] == ["PO3", "PO4"]
    assert all(r["amount_for_this_po"] == "" for r in links)
    group = read(out, "possible_duplicates.csv")[0]["group_id"]
    (tmp_path / "fix").mkdir()
    (tmp_path / "fix" / "d.csv").write_text(f"group_id,remove_extra\n{group},yes\n")
    s2, _ = go(tmp_path, body, "out2")
    assert s2["good_amount"] == 12000 and s2["dup_groups"] == 0


def test_file_without_headers_stops(tmp_path):
    with pytest.raises(ValueError):
        go(tmp_path, "a,b\n", head="x,y\n")


def test_ms_prefix():
    assert normalize_name("M/s Tata Steel Ltd.") == normalize_name("Tata Steel")
    assert normalize_name("MS Industries") != normalize_name("Industries")

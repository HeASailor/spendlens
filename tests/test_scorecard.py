import pytest

from spendlens.analyze import analyze
from spendlens.scorecard import load_ratings


def _rows():
    rows = []
    for sup, price, po in (("Alpha Ltd", 10, "PO1"), ("Beta Ltd", 11, "")):
        rows += [{"supplier": sup, "item": "Box", "quantity": "10", "unit_price": str(price),
                  "amount": price * 10.0, "po_number": po} for _ in range(3)]
    return rows


def test_scores_use_only_available_measures():
    good, poor = sorted(analyze(_rows()).scorecard, key=lambda s: s.supplier)
    assert (good.po_pct, good.premium_pct, good.score, good.measures) == (100, 0, 100, 2)
    assert poor.premium_pct == pytest.approx(10)
    assert poor.score == pytest.approx(25)      # PO 0 and price 50, equal weights
    assert poor.contract_pct is None and poor.band == "Act"


def test_ratings_and_unmatched(tmp_path):
    f = tmp_path / "r.csv"
    f.write_text("supplier,delivery,quality\nAlpha Limited,80,\nNobody,50,50\n")
    a = analyze(_rows(), ratings=load_ratings(str(f)))
    alpha = next(s for s in a.scorecard if s.supplier.startswith("Alpha"))
    assert (alpha.delivery, alpha.quality, alpha.measures) == (80, None, 3)
    assert a.ratings_unmatched == ["Nobody"]


def test_rating_out_of_range(tmp_path):
    f = tmp_path / "r.csv"
    f.write_text("supplier,delivery\nA,120\n")
    with pytest.raises(ValueError):
        load_ratings(str(f))

"""Supplier scorecard: one comparable row per merged supplier.

A measure the data cannot support is left blank and left out of that supplier's score,
never counted as zero. `measures` says how many the score rests on.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass

from .names import name_similarity, normalize_name
from .numbers import to_float

WEIGHTS = {"po": 30.0, "price": 30.0, "contract": 25.0, "delivery": 7.5, "quality": 7.5}
PRICE_PENALTY = 5.0          # points lost per 1% paid above the best price (20% above = 0)
GOOD, WATCH = 75.0, 50.0


@dataclass
class Score:
    supplier: str
    spend: float = 0.0
    invoices: int = 0
    po_pct: float | None = None          # share of spend with a PO
    premium_pct: float | None = None     # paid above best price, on compared items only
    contract_pct: float | None = None    # share of spend under a live contract
    delivery: float | None = None        # 0-100, from the ratings file
    quality: float | None = None
    score: float | None = None
    measures: int = 0

    @property
    def band(self) -> str:
        if self.score is None:
            return "No data"
        return "Good" if self.score >= GOOD else "Watch" if self.score >= WATCH else "Act"


def load_ratings(path: str) -> list[dict]:
    """CSV with supplier and delivery and/or quality, each 0-100."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        cols = {c.strip().lower() for c in (reader.fieldnames or [])}
        if "supplier" not in cols or not cols & {"delivery", "quality"}:
            raise ValueError("ratings file needs a supplier column and delivery and/or quality")
        out = []
        for raw in reader:
            r = {k.strip().lower(): (v or "").strip() for k, v in raw.items() if k}
            if not any(r.values()):
                continue
            where = f"ratings file line {reader.line_num}"
            if not r["supplier"]:
                raise ValueError(f"{where}: supplier is empty")
            row = {"supplier": r["supplier"]}
            for col in ("delivery", "quality"):
                text = r.get(col, "").rstrip("%")
                if not text:
                    row[col] = None
                    continue
                try:
                    value = to_float(text)
                except ValueError:
                    raise ValueError(f"{where}: {col} is not a number") from None
                if not 0 <= value <= 100:
                    raise ValueError(f"{where}: {col} must be between 0 and 100")
                row[col] = value
            out.append(row)
    return out


def _match_ratings(ratings, canon_of, threshold):
    exact = {}
    for raw, canonical in canon_of.items():
        exact.setdefault(normalize_name(raw), canonical)
    found, unmatched = {}, []
    for r in ratings:
        key = normalize_name(r["supplier"])
        canonical = exact.get(key)
        if canonical is None and key:
            score, best = max(((name_similarity(key, k), k) for k in exact), default=(0.0, ""))
            canonical = exact[best] if score >= threshold else None
        if canonical is None:
            unmatched.append(r["supplier"])
        else:
            found[canonical] = r
    return found, unmatched


def scorecard(rows, canon_of, price_items, coverage=None, ratings=None,
              threshold: float = 0.88) -> tuple[list[Score], list[str]]:
    """Returns (scores, biggest spend first; supplier names in the ratings file that matched nobody)."""
    has_po = any("po_number" in r for r in rows)
    scores: dict[str, Score] = {}
    with_po = defaultdict(float)
    for r in rows:
        name = canon_of[r["supplier"]]
        s = scores.setdefault(name, Score(name))
        s.spend += r["amount"]
        s.invoices += 1
        if r.get("po_number"):
            with_po[name] += r["amount"]

    paid, best = defaultdict(float), defaultdict(float)
    for item in price_items:
        for sup, price, qty, _ in item.suppliers:
            paid[sup] += price * qty
            best[sup] += item.best_price * qty

    rated, unmatched = _match_ratings(ratings or [], canon_of, threshold)
    covered = {c.supplier: c.covered / c.total * 100 for c in coverage.suppliers} if coverage else {}

    for name, s in scores.items():
        if has_po:
            s.po_pct = with_po[name] / s.spend * 100
        if best.get(name):
            s.premium_pct = max(0.0, (paid[name] / best[name] - 1) * 100)
        s.contract_pct = covered.get(name)
        if name in rated:
            s.delivery, s.quality = rated[name]["delivery"], rated[name]["quality"]
        points = {"po": s.po_pct,
                  "price": None if s.premium_pct is None
                  else max(0.0, 100 - s.premium_pct * PRICE_PENALTY),
                  "contract": s.contract_pct, "delivery": s.delivery, "quality": s.quality}
        have = {k: v for k, v in points.items() if v is not None}
        s.measures = len(have)
        if have:
            s.score = sum(WEIGHTS[k] * v for k, v in have.items()) / sum(WEIGHTS[k] for k in have)
    return sorted(scores.values(), key=lambda s: (-s.spend, s.supplier)), unmatched

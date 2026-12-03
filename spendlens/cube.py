"""Pivot-ready spend cube, and category corrections that are remembered between runs."""
from __future__ import annotations

import csv
import glob
import os
from collections import defaultdict

from .names import normalize_name

DIMENSIONS = ["business_unit", "plant", "cost_centre"]


def _key(name: str) -> str:
    return normalize_name(name) or name.strip().lower()


def load_corrections(folder: str) -> dict[str, str]:
    """supplier key -> category, from every CSV in `folder`. Later files (by name) win."""
    found = {}
    for path in sorted(glob.glob(os.path.join(folder, "*.csv"))):
        with open(path, newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                supplier = (r.get("supplier") or "").strip()
                category = (r.get("correct_category") or "").strip()
                if supplier and category:
                    found[_key(supplier)] = category
    return found


def apply_corrections(rows: list[dict], corrections: dict[str, str]) -> int:
    n = 0
    for r in rows:
        c = corrections.get(_key(r["supplier"]))
        if c:
            r["category"] = c
            n += 1
    return n


def write_outputs(rows: list[dict], a, out: str) -> None:
    """spend_cube.csv and category_review.csv. Call after analyze(), which fills categories."""
    canon = {n: c for c, names, _ in a.duplicate_clusters for n in names}

    def name(s):
        return canon.get(s) or " ".join(normalize_name(s).split()).title() or s

    dims = [d for d in DIMENSIONS if any(r.get(d) for r in rows)]
    cube = defaultdict(lambda: [0.0, 0])
    sup = defaultdict(lambda: defaultdict(float))
    for r in rows:
        s = name(r["supplier"])
        cat = r.get("category") or "Uncategorised"
        k = (cat, s, *[r.get(d, "") for d in dims], r.get("date", "")[:7])
        cube[k][0] += r["amount"]
        cube[k][1] += 1
        sup[s][(cat, r.get("category_source", ""))] += r["amount"]
    with open(os.path.join(out, "spend_cube.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["category", "supplier", *dims, "month", "spend", "summarised_rows"])
        for k, (spend, n) in sorted(cube.items(), key=lambda kv: -kv[1][0]):
            w.writerow([*k, round(spend, 2), n])
    with open(os.path.join(out, "category_review.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["supplier", "current_category", "source", "spend", "correct_category"])
        for s, cats in sorted(sup.items(), key=lambda kv: -sum(kv[1].values())):
            (cat, src), _ = max(cats.items(), key=lambda kv: kv[1])
            w.writerow([s, cat, src, round(sum(cats.values()), 2), ""])

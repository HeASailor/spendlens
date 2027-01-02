"""Savings tracker: turn findings into opportunities and follow them to realised value.

The tracker is a plain CSV the user edits (status, owner, due, realised value, notes).
Each run merges fresh findings into it without losing those edits. Realised value is what
the user enters: SpendLens cannot verify that a saving happened.
"""

from __future__ import annotations

import csv
import hashlib
import io
import os
import shutil
from dataclasses import dataclass

from .numbers import to_float

COLUMNS = ["id", "lever", "opportunity", "identified_value", "latest_value", "status",
           "owner", "due", "realised_value", "notes", "still_found"]
STATUSES = ("Identified", "In progress", "Realised", "Dropped")
_ALIASES = {"": "Identified", "identified": "Identified", "open": "Identified",
            "in progress": "In progress", "wip": "In progress", "realised": "Realised",
            "realized": "Realised", "dropped": "Dropped", "rejected": "Dropped"}
_NUMBERS = ("identified_value", "latest_value", "realised_value")
_USER_TEXT = ("opportunity", "owner", "due", "notes")


@dataclass
class Summary:
    identified: float = 0.0      # first-seen value of everything not dropped
    in_progress: float = 0.0
    realised: float = 0.0        # as entered by the user
    counts: dict = None
    gone: int = 0                # rows the latest data no longer shows


def _id(prefix: str, key: str) -> str:
    return f"{prefix}-{hashlib.md5(key.strip().lower().encode()).hexdigest()[:8]}"


def opportunities(a) -> list[dict]:
    """One row per thing someone can own. The values add up to a.savings_total."""
    rate = {name: r for name, _, r in a.savings_levers}
    out = []

    def add(oid, lever, text, value):
        if value > 0:
            out.append({"id": oid, "lever": lever, "opportunity": text, "latest_value": round(value, 2)})

    for i in a.price_items:
        add(_id("PRC", i.item), "Price harmonisation",
            f"{i.item}: move towards {i.best_supplier}'s price",
            i.gap_value * rate.get("Price harmonisation", 0))
    for canonical, variants, spend in a.duplicate_clusters:
        add(_id("DUP", canonical), "Duplicate supplier merge",
            f"{canonical}: merge {len(variants)} supplier records",
            spend * rate.get("Duplicate supplier merge", 0))
    add("TAIL", "Tail spend consolidation", f"Consolidate {a.tail_suppliers} tail suppliers",
        a.tail_spend * rate.get("Tail spend consolidation", 0))
    add("NOPO", "Maverick spend onto PO/contract", "Move spend with no PO onto PO or contract",
        a.maverick_spend * rate.get("Maverick spend onto PO/contract", 0))
    return out


def load_tracker(path: str) -> list[dict]:
    """Read a saved tracker. Returns [] when there is none yet."""
    if not os.path.exists(path):
        return []
    with open(path, "rb") as f:
        raw = f.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")          # Excel's plain "CSV" on Windows
    return parse_tracker(text)


def parse_tracker(text: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    names = [c.strip().lower() for c in (reader.fieldnames or [])]
    if "id" not in names or "status" not in names:
        raise ValueError("tracker file needs 'id' and 'status' columns; is this the right file?")
    rows, seen = [], set()
    for raw in reader:
        r = {k.strip().lower(): (v or "").strip() for k, v in raw.items() if k}
        if not any(r.values()):
            continue
        where = f"tracker line {reader.line_num}"
        if not r["id"]:
            raise ValueError(f"{where}: id is empty")
        if r["id"] in seen:
            raise ValueError(f"{where}: id {r['id']} appears twice")
        seen.add(r["id"])
        status = _ALIASES.get(r["status"].lower())
        if status is None:
            raise ValueError(f"{where}: status must be one of {', '.join(STATUSES)}")
        r["status"] = status
        for col in _NUMBERS:
            try:
                r[col] = to_float(r[col]) if r.get(col) else 0.0
            except ValueError:
                raise ValueError(f"{where}: {col} is not a number") from None
        for col in _USER_TEXT:
            r[col] = _unguard(r.get(col, ""))
        rows.append(r)
    return rows


def merge(current: list[dict], saved: list[dict]) -> list[dict]:
    """Saved rows keep the user's fields and first-seen value; new findings are appended."""
    fresh = {r["id"]: r for r in current}
    out = []
    for old in saved:
        row = dict(old)
        new = fresh.pop(old["id"], None)
        row["latest_value"] = new["latest_value"] if new else 0.0
        row["still_found"] = "yes" if new else "no"
        if new:
            row["lever"], row["opportunity"] = new["lever"], new["opportunity"]
        out.append(row)
    for new in fresh.values():
        out.append({**new, "identified_value": new["latest_value"], "status": "Identified",
                    "owner": "", "due": "", "realised_value": 0.0, "notes": "", "still_found": "yes"})
    return sorted(out, key=lambda r: -r["identified_value"])


def summarise(rows: list[dict]) -> Summary:
    s = Summary(counts={k: 0 for k in STATUSES})
    for r in rows:
        s.counts[r["status"]] += 1
        s.gone += r.get("still_found") == "no"
        if r["status"] == "Dropped":
            continue
        s.identified += r["identified_value"]
        s.realised += r["realised_value"]
        if r["status"] == "In progress":
            s.in_progress += r["identified_value"]
    return s


def _guard(value):
    """Stop a spreadsheet from running text such as a supplier name as a formula."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _unguard(value: str) -> str:
    return value[1:] if value[:1] == "'" and value[1:2] in ("=", "+", "-", "@") else value


def to_csv(rows: list[dict]) -> str:
    extra = [k for k in dict.fromkeys(k for r in rows for k in r) if k not in COLUMNS]
    buf = io.StringIO()
    w = csv.DictWriter(buf, COLUMNS + extra, lineterminator="\n", restval="")
    w.writeheader()
    for r in rows:
        w.writerow({k: (round(v, 2) if k in _NUMBERS else _guard(v)) for k, v in r.items()})
    return buf.getvalue()


def save_tracker(path: str, rows: list[dict]) -> None:
    """Write the tracker, keeping the previous version as <file>.bak."""
    if os.path.exists(path):
        shutil.copyfile(path, path + ".bak")
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        f.write(to_csv(rows))

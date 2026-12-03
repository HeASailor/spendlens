"""Find the real header row (title rows above it are common) and convert Excel sheets."""
from __future__ import annotations

import csv
import datetime
import itertools

from .automap import detect

SCAN = 30


def is_header(cells) -> bool:
    found = detect([str(c) for c in cells if c not in (None, "")])
    return "supplier" in found and "amount" in found


def csv_header(path: str):
    """(lines to skip, delimiter) of the header row, or None if no header is found."""
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
        head = list(itertools.islice(f, SCAN))
    for n, line in enumerate(head):
        for d in (",", ";", "\t", "|"):
            if is_header(next(csv.reader([line], delimiter=d), [])):
                return n, d
    return None


def excel_to_csv(path: str, folder: str, notes: list) -> list[str]:
    """Every sheet with a recognisable header becomes one CSV. Skipped sheets are noted."""
    import os
    from pathlib import Path

    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    made = []
    for n, ws in enumerate(wb.worksheets):
        rows = ws.iter_rows(values_only=True)
        head, skipped, seen = None, 0, False
        for r in itertools.islice(rows, SCAN):
            seen = seen or any(v not in (None, "") for v in r)
            if is_header(r):
                head = r
                break
            skipped += 1
        name = f"{Path(path).name} [{ws.title}]"
        if head is None:
            if seen:
                notes.append(f"SKIPPED {name}: no row with supplier and amount headers")
            continue
        if skipped:
            notes.append(f"{name}: ignored {skipped} line(s) above the header")
        out = os.path.join(folder, f"{Path(path).stem}_{n}.csv")
        with open(out, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow([h if h is not None else f"blank{i}" for i, h in enumerate(head)])
            for r in rows:
                if any(v not in (None, "") for v in r):
                    w.writerow([v.strftime("%Y-%m-%d") if isinstance(v, datetime.date) else v for v in r])
        made.append(out)
    return made

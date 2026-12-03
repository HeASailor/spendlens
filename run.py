"""Put client CSV or Excel files in the `raw` folder, then run this (or double-click run.bat)."""
import datetime
import glob
import os
import sys
import webbrowser
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
sys.path.insert(0, HERE)


def excel_to_csv(path, folder):
    """Every non-empty sheet becomes one CSV."""
    import openpyxl
    import csv
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    made = []
    for n, ws in enumerate(wb.worksheets):
        rows = ws.iter_rows(values_only=True)
        head = next(rows, None)
        if not head or not any(head):
            continue
        out = os.path.join(folder, f"{Path(path).stem}_{n}.csv")
        with open(out, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow([h if h is not None else f"blank{i}" for i, h in enumerate(head)])
            for r in rows:
                w.writerow([v.strftime("%Y-%m-%d") if isinstance(v, datetime.date) else v for v in r])
        made.append(out)
    return made


def main():
    from spendlens.pipeline import run
    for folder in ("raw", "corrections", "contracts"):
        os.makedirs(folder, exist_ok=True)
    out = os.path.join("output", datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
    conv = os.path.join(out, "converted")
    files = glob.glob(os.path.join("raw", "*.csv"))
    books = [p for p in glob.glob(os.path.join("raw", "*.xlsx")) if not Path(p).name.startswith("~$")]
    if books:
        os.makedirs(conv, exist_ok=True)
        for b in books:
            files += excel_to_csv(b, conv)
    if not files:
        print("Put the client's CSV or Excel files in the 'raw' folder and run again.")
        return
    print(f"Processing {len(files)} file(s)...")
    contracts = sorted(glob.glob(os.path.join("contracts", "*.csv")))
    s = run(files, None, out, contracts=contracts[0] if contracts else None)
    print(s["summary"])
    print(f"\nActions: {s['actions']}\nOutput folder: {os.path.abspath(out)}")
    webbrowser.open(Path(out, "report.html").resolve().as_uri())


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"\nStopped: {e}")
        sys.exit(1)

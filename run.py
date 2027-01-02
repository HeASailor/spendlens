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


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # old Windows consoles cannot print every symbol
    from spendlens.pipeline import run
    from spendlens.prep import excel_to_csv
    notes = []
    for folder in ("raw", "corrections", "contracts", "rates", "ratings"):
        os.makedirs(folder, exist_ok=True)
    out = os.path.join("output", datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
    conv = os.path.join(out, "converted")
    found = sorted(p for p in glob.glob(os.path.join("raw", "*"))
                   if os.path.isfile(p) and not Path(p).name.startswith(("~$", ".")))
    files = [p for p in found if p.lower().endswith(".csv")]
    books = [p for p in found if p.lower().endswith((".xlsx", ".xlsm"))]
    for p in found:
        if p not in files and p not in books:
            notes.append(f"SKIPPED {Path(p).name}: only CSV and XLSX files are read")
    if books:
        os.makedirs(conv, exist_ok=True)
        for b in books:
            files += excel_to_csv(b, conv, notes)
    if not files:
        print("Put the client's CSV or Excel files in the 'raw' folder and run again.")
        return
    print(f"Processing {len(files)} file(s)...")
    contracts = sorted(glob.glob(os.path.join("contracts", "*.csv")))
    ratings = sorted(glob.glob(os.path.join("ratings", "*.csv")))
    s = run(files, None, out, contracts=contracts[0] if contracts else None, notes=notes,
            tracker="savings_tracker.csv", ratings=ratings[0] if ratings else None)
    print(s["summary"])
    print(f"\nActions: {s['actions']}\nOutput folder: {os.path.abspath(out)}")
    webbrowser.open(Path(out, "report.html").resolve().as_uri())


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"\nStopped: {e}")
        sys.exit(1)

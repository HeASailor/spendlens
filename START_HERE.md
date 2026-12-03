# SpendLens: client data to actions

1. Install Python 3.9+ once (tick "Add to PATH" on Windows).
2. Put the client's CSV or Excel files in the `raw` folder.
3. Double-click `run.bat` (Windows) or `run.command` (Mac). First run needs internet to install two packages.

Results open in the browser and are saved under `output/`:
- report.html and findings.xlsx
- action_list.csv (fill in owner and due date)
- data_quality.txt (check columns used and total spend before sharing)
- spend_cube.csv (open in Excel and pivot by category, supplier, business unit, plant, month)
- category_review.csv (see below)
- rejected_rows.csv, possible_duplicates.csv, clean_spend.csv

One header row per file or sheet. All amounts in one currency. Text dates must be day-first or YYYY-MM-DD.
For very large data use CSV, not Excel.

## Fix categories once
Fill `correct_category` in category_review.csv, save it into the `corrections` folder and run again. Every later run applies it.
Use a separate copy of the tool per client so corrections do not mix.

## Contract coverage (optional)
Put one contract list CSV in the `contracts` folder (format in README.md).

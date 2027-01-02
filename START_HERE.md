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

Title rows above the header are skipped. All amounts must be in one currency.
Dates are read day-first unless only month-first is possible; ambiguous ones are counted in data_quality.txt.
Credits are netted against the same supplier and item, then the same supplier.

## Currencies and units
Everything is converted to INR. Put a CSV in the `rates` folder:

    currency,valid_from,rate_to_base
    USD,,83.00
    EUR,2026-04-01,91.50

`rate_to_base` is INR for 1 unit. `valid_from` is optional; the latest rate on or before the invoice date is used.
The numbers above only show the format, use the client's approved rates. If a rate is missing the run stops and
writes fx_rates_needed.csv. SAP local-currency amount columns are taken as already in INR.
A plain $ is read as USD unless a currency column says otherwise. Units such as MT, KGS, GM, NOS and DOZ are
standardised (TON is read as metric tonne). Original amount, currency, rate, quantity and unit stay in clean_lines.csv.

## When the tool is not sure
- `number_format_needed.csv`: fill `number_format` with european (1.234,50) or standard (1,234.50).
- Wrong dates or dollar: save a CSV in `corrections` with columns `file,date_order,dollar_currency`
  (date_order dmy or mdy; dollar_currency USD, SGD, AUD, CAD, HKD or NZD). Use the file name shown in clean_lines.csv.
- Same supplier under two names: put yes in `merge` in possible_supplier_matches.csv.

Save these files into `corrections` and run again.

## Standard data set
- clean_lines.csv: every valid line with original and standard supplier, invoice, PO, source file and record
- invoice_po_link.csv: one row per invoice line and PO. Amounts are not split when one cell holds several POs
- supplier_mapping.csv and possible_supplier_matches.csv (suggestions, not merged)

## Confirm duplicates
Nothing is removed automatically. In possible_duplicates.csv or possible_repeated_totals.csv, put yes in
`remove_extra`, save the file into `corrections` and run again.
For very large data use CSV, not Excel.

## Fix categories once
Fill `correct_category` in category_review.csv, save it into the `corrections` folder and run again. Every later run applies it.
Use a separate copy of the tool per client so corrections do not mix.

## Savings tracker
The first run creates `savings_tracker.csv` next to run.bat. Open it, set `status` (Identified, In progress,
Realised, Dropped), `owner`, `due` and `realised_value`, save as CSV and run again. Your entries are kept and the
previous version is saved as savings_tracker.csv.bak. Close the file before running.
`still_found = no` means the latest data no longer shows that finding. Check why before calling it realised.

## Supplier scorecard
Every run scores suppliers (report.html and findings.xlsx). To include delivery and quality, put a CSV in the
`ratings` folder with columns `supplier,delivery,quality` (0 to 100).

## Contract coverage (optional)
Put one contract list CSV in the `contracts` folder (format in README.md).
